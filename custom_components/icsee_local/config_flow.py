"""Adding a camera, and changing one, on the integration's page.

"Add device" asks for the camera's address, user and password. The camera is asleep then, and a
sleeping camera answers nothing, so what follows is a wait: the dialog asks for the camera to be
woken (walk in front of it, or open its live video in the iCSee app), and its port is tried once a
second for up to WAKE_WAIT seconds. When it opens:

    1. one login;
    2. the camera says its serial number, which tells it apart from now on, its model and firmware;
    3. its entry is made, with a first picture and its battery if it gave them.

Home Assistant then asks for the device's name and area, as it does for every new device.

"Reconfigure", in an entry's menu, takes the same three values for a camera that is set up: its new
address, a new password, or the address of the camera that replaced it. It goes through the same
steps. The entry, its device and its entities stay. When a camera that is set up refuses its login,
Home Assistant shows the same form by itself.

"Configure", in the same menu, has one option: whether the camera can be woken from Home Assistant,
which needs a rule in the router as well (heartbeat.py). It is off unless it is turned on.

A wrong login a few times in a row locks a camera's account, so a login is sent once: one that was
refused is not sent to that address again for half an hour, whatever is typed, and after three
refused ones nothing is sent there until the half hour is over.
"""

from __future__ import annotations

import asyncio

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import BooleanSelector, TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.setup import async_setup_component
from homeassistant.util.network import is_host_valid

from . import heartbeat, watcher
from .const import (
    CONF_HOST,
    CONF_MAKER,
    CONF_PASSWORD,
    CONF_SERIAL,
    CONF_USER,
    DEFAULT_USER,
    DOMAIN,
    OPTION_WAKE,
    camera_key,
)
from .dvrip import LoginRefused, ProtocolError

WAKE_WAIT = 300.0        # seconds the dialog waits for the camera to wake
CLOSING_WAIT = 60.0      # seconds a page has to ask for the result, before the camera is watched as before
GUIDE = "https://github.com/hardwaytech/icsee-local#waking-a-camera-from-home-assistant"

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off"))
_TEXT = TextSelector(TextSelectorConfig(autocomplete="off"))


class _Problem(Exception):
    """Why the camera could not be set up: an error of translations/en.json, the field it belongs
    to, and what the message names."""

    def __init__(self, error: str, field: str = "base", **placeholders: str) -> None:
        super().__init__(error)
        self.error, self.field, self.placeholders = error, field, placeholders


async def _async_hub(hass: HomeAssistant):
    """The running integration. It is started here when no camera was ever set up."""
    if DOMAIN not in hass.data:
        await async_setup_component(hass, DOMAIN, {})
    return hass.data.get(DOMAIN)


class IcseeLocalFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._hub = None
        self._entry: ConfigEntry | None = None         # the one that is changed; None: a new camera
        self._shown: dict[str, str] = {}               # what the form shows again after a problem
        self._typed: dict[str, str] = {}
        self._problem: _Problem | None = None
        self._waiting: asyncio.Task | None = None
        self._met: watcher.Met | None = None
        self._paused: watcher.Watch | None = None      # the entry's watch, while the dialog has its camera
        self._closing: asyncio.TimerHandle | None = None

    @staticmethod
    @callback
    def async_get_options_flow(_entry: ConfigEntry) -> OptionsFlow:
        return IcseeLocalOptions()

    @callback
    def async_remove(self) -> None:
        """The dialog was closed, or it is done."""
        self._give_back()

    @callback
    def _give_back(self) -> None:
        """The entry's watch goes on with the login it has."""
        self._keep()
        watch, self._paused = self._paused, None
        if watch:
            watch.resume()

    @callback
    def _keep(self) -> None:
        if self._closing:
            self._closing.cancel()
            self._closing = None

    # ------------------------------------------------------------ the form

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        return await self._async_form("user", user_input)

    async def async_step_reconfigure(self, user_input: dict | None = None) -> ConfigFlowResult:
        self._entry = self._get_reauth_entry() if self.source == SOURCE_REAUTH else self._get_reconfigure_entry()
        return await self._async_form("reconfigure", user_input)

    async def async_step_reauth(self, _entry_data) -> ConfigFlowResult:
        """The camera refused the login of its entry."""
        return await self.async_step_reconfigure()

    async def _async_form(self, step: str, user_input: dict | None) -> ConfigFlowResult:
        self._hub = await _async_hub(self.hass)
        if self._hub is None:
            return self.async_abort(reason="not_running")
        entry = self._entry
        if user_input is not None:
            password = user_input.get(CONF_PASSWORD) or (entry.data[CONF_PASSWORD] if entry else "")   # empty: as it is
            self._shown, self._problem = dict(user_input), None
            self._typed = {CONF_HOST: str(user_input[CONF_HOST]).strip(), CONF_USER: str(user_input[CONF_USER]).strip(),
                           CONF_PASSWORD: password}
            try:
                self._check()
            except _Problem as problem:
                self._problem = problem
            else:
                return await self.async_step_wake()
        problem = self._problem              # kept: the page asks for the form a second time after the wait
        # The password of an entry is never shown. One typed a moment ago is there again, so that
        # submitting the form once more does not send an empty one.
        shown = self._shown or ({name: entry.data[name] for name in (CONF_HOST, CONF_USER)} if entry else {})
        schema = vol.Schema({
            vol.Required(CONF_HOST): _TEXT,
            vol.Required(CONF_USER, default=DEFAULT_USER): _TEXT,
            vol.Optional(CONF_PASSWORD): _PASSWORD,
        })
        return self.async_show_form(
            step_id=step, errors={problem.field: problem.error} if problem else {},
            description_placeholders={"name": entry.title if entry else "", **(problem.placeholders if problem else {})},
            data_schema=self.add_suggested_values_to_schema(schema, shown))

    def _check(self) -> None:
        """What can be said without the camera. Raises _Problem."""
        host, user, password = (self._typed[name] for name in (CONF_HOST, CONF_USER, CONF_PASSWORD))
        if not is_host_valid(host):
            raise _Problem("invalid_host", CONF_HOST)
        if not user:
            raise _Problem("user_needed", CONF_USER)
        if other := self._hub.entry_with(CONF_HOST, host, other_than=self._entry):
            raise _Problem("already_configured", CONF_HOST, other=other.title)
        if wait := self._hub.refusal(host, user, password):
            raise _Problem(wait[0], CONF_PASSWORD if wait[0] == "already_refused" else "base", minutes=str(wait[1]))

    # ------------------------------------------------------------ the wait

    async def async_step_wake(self, _user_input: dict | None = None) -> ConfigFlowResult:
        if self._waiting is None:
            self._waiting = self.hass.async_create_background_task(self._async_meet(), "icsee_local add a camera")
        if not self._waiting.done():
            return self.async_show_progress(
                step_id="wake", progress_action="wake", progress_task=self._waiting,
                description_placeholders={"host": self._typed[CONF_HOST], "minutes": str(round(WAKE_WAIT / 60))})
        waited, self._waiting = self._waiting, None
        try:
            self._met = waited.result()
        except _Problem as problem:
            self._problem = problem
            return self.async_show_progress_done(next_step_id="reconfigure" if self._entry else "user")
        return self.async_show_progress_done(next_step_id="done")

    async def _async_meet(self) -> watcher.Met:
        """Wait for the camera, and log in to it once. Raises _Problem."""
        self._paused = self._hub.watches.get(camera_key(self._entry)) if self._entry else None
        if self._paused:
            await self._paused.pause()                 # one login, not two, when the camera wakes
        try:
            met = await self._async_first_visit()
        except BaseException:
            self._give_back()
            raise
        # The camera is awake now, and the watch still has the old login: it must not send it. It
        # stays paused until the entry is loaded anew, unless nobody comes back for the result.
        self._closing = self.hass.loop.call_later(CLOSING_WAIT, self._give_back)
        return met

    async def _async_first_visit(self) -> watcher.Met:
        host, user, password = (self._typed[name] for name in (CONF_HOST, CONF_USER, CONF_PASSWORD))
        try:
            met = await watcher.meet(host, user, password, WAKE_WAIT)
        except watcher.NeverWoke:
            raise _Problem("never_woke", host=host, minutes=str(round(WAKE_WAIT / 60))) from None
        except LoginRefused:
            self._hub.refused(host, user, password)
            raise _Problem("wrong_login", CONF_PASSWORD) from None
        except ProtocolError as error:
            raise _Problem("camera_failed", host=host, reason=str(error)) from None
        if other := self._hub.entry_with(CONF_SERIAL, met.about.serial, other_than=self._entry):
            raise _Problem("already_configured", CONF_HOST, other=other.title)
        return met

    async def async_step_done(self, _user_input: dict | None = None) -> ConfigFlowResult:
        about = self._met.about
        data = {**self._typed, CONF_SERIAL: about.serial}
        if self._entry and self._entry.data[CONF_SERIAL] == about.serial and CONF_MAKER in self._entry.data:
            data[CONF_MAKER] = self._entry.data[CONF_MAKER]
        await self.async_set_unique_id(about.serial)
        if self._entry is None:
            self._abort_if_unique_id_configured()
        self._hub.met[about.serial] = self._met
        self._keep()
        if self._entry:
            self._paused = None                        # it ends with the reload, which begins a new one
            self.hass.config_entries.async_update_entry(self._entry, unique_id=about.serial, data=data)
            self.hass.config_entries.async_schedule_reload(self._entry.entry_id)
            return self.async_abort(
                reason="reauth_successful" if self.source == SOURCE_REAUTH else "reconfigure_successful")
        return self.async_create_entry(title=f"Camera {about.model or 'iCSee'}", data=data)


class IcseeLocalOptions(OptionsFlow):
    async def async_step_init(self, user_input: dict | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        wake = self.config_entry.options.get(OPTION_WAKE, False)
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema({vol.Required(OPTION_WAKE, default=wake): BooleanSelector()}),
            description_placeholders={"name": self.config_entry.title, "port": str(heartbeat.PORT), "guide": GUIDE})

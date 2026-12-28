"""ICSee Local: solar and battery cameras of the iCSee app, over the local network.

A camera is added on the integration's page (Settings > Devices & services > ICSee Local, "Add
device") with its address, user and password: config_flow.py waits for it to wake, logs in once and
makes its entry. "Reconfigure" on a camera's entry changes the three. Each camera is one entry with
one device.

These cameras sleep almost always and answer nothing while they do. watcher.py tries the port of
each one twice a second, unless the camera says itself when it wakes (see below); a port that opens
means the camera woke, and a short visit then reads why, takes a picture and reads the battery. Its
video can be opened while it is awake, and is handed to Home Assistant's players by a small server on
localhost (rtsp.py).

A sleeping camera can be woken from Home Assistant if the user turns that on in the camera's options
and has the router send the camera's own connection here (heartbeat.py). Over it the camera also says
when it wakes and falls asleep. Nothing else needs it.

A camera's device has: Motion, Awake and Charging (binary_sensor.py), Battery, Last motion, Last
wake-up and IP (sensor.py), the picture of its last motion (image.py), its two video streams, Low and High
(camera.py), the switch Keep awake (switch.py), and, with that option, the button Wake up (button.py).
Its serial number, model and firmware are the device's own details, which Home Assistant shows as
"Device info". The device is named after the entry, and the other way round: renaming either renames
both.

Nothing of a camera is ever changed: no setting is written to it.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.typing import ConfigType

from . import heartbeat
from .const import (
    CONF_HOST,
    CONF_MAKER,
    CONF_PASSWORD,
    CONF_SERIAL,
    CONF_USER,
    DOMAIN,
    OPTION_WAKE,
    SIGNAL,
    SIGNAL_MOTION,
    camera_key,
)
from .dvrip import STREAMS
from .rtsp import Server
from .video import Viewer
from .watcher import REFUSED, Camera, Met, Watch, fingerprint

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.CAMERA, Platform.IMAGE, Platform.SENSOR,
             Platform.SWITCH]
MANUFACTURER = "XiongMai (iCSee)"

# A camera locks its account after a few wrong logins in a row. A login a camera refused while it was
# being added or reconfigured is not sent to it again for this long, and no more than this many
# refused logins are sent to one address in that time.
REFUSAL_WINDOW = 1800.0
MAX_REFUSALS = 3


class Hub:
    """What the entries share: the video server, the one the cameras that can be woken connect to, and
    the logins that were refused."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.server = Server(self._find_video)
        self.heartbeat = heartbeat.Server()
        self.watches: dict[str, Watch] = {}            # by the camera's key
        self.met: dict[str, Met] = {}                  # serial: what "Add device" just learned of a camera
        self._words: dict[str, str] = {}               # camera's key: the random word in its video's address
        self._refusals: dict[str, list[tuple[float, str]]] = {}   # address: when a login was refused, and which
        self._described: dict[str, tuple] = {}         # camera's key: what its device was last given

    # ------------------------------------------------------------ video

    def video_address(self, key: str, stream: str) -> str | None:
        """Where Home Assistant's players find a stream of the camera with this key."""
        return self.server.address(f"{self._words.setdefault(key, secrets.token_hex(24))}/{stream}")

    async def _find_video(self, path: str) -> Viewer | None:
        word, _, stream = path.partition("/")
        watch = next((self.watches.get(key) for key, known in self._words.items() if known == word), None)
        return await watch.video(stream) if watch and stream in STREAMS else None

    # ------------------------------------------------------------ waking a camera

    async def expect(self, entry: ConfigEntry, watch: Watch) -> None:
        """Be there for the connection of this camera, over which it can be woken."""
        line = heartbeat.Line(entry.data[CONF_SERIAL], entry.title, entry.data.get(CONF_MAKER))
        line.on_change = lambda: self.changed(entry)
        line.on_address = lambda address: self._maker_moved(entry, address)
        try:
            await self.heartbeat.add(line)
        except OSError as error:
            _LOGGER.error("Port %d, over which cameras are woken, could not be opened (%s). Camera %s cannot be woken "
                          "from Home Assistant. Everything else works", self.heartbeat.port, error, entry.title)
        watch.line = line

    @callback
    def _maker_moved(self, entry: ConfigEntry, address: str) -> None:
        """Kept over a restart: the camera only tells it while it is awake."""
        self.hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_MAKER: address})

    # ------------------------------------------------------------ what a watch says

    @callback
    def changed(self, entry: ConfigEntry) -> None:
        key = camera_key(entry)
        self.describe(entry)
        async_dispatcher_send(self.hass, SIGNAL.format(key))
        if (watch := self.watches.get(key)) and watch.problem == REFUSED:
            login = (watch.camera.host, watch.camera.user, watch.camera.password)
            if not self.refusal(*login):
                self.refused(*login)                   # so that typing the same one again does not send it
            entry.async_start_reauth(self.hass)        # Home Assistant asks for the login, once

    @callback
    def moved(self, entry: ConfigEntry) -> None:
        async_dispatcher_send(self.hass, SIGNAL_MOTION.format(camera_key(entry)))

    # ------------------------------------------------------------ a camera's device

    @callback
    def describe(self, entry: ConfigEntry) -> None:
        """The entry's device: named after the entry, with what the camera said about itself."""
        key = camera_key(entry)
        watch = self.watches.get(key)
        about = watch.about if watch else None
        described = (entry.title, entry.data[CONF_SERIAL], about)
        if self._described.get(key) == described:
            return
        details = {"name": entry.title, "manufacturer": MANUFACTURER, "serial_number": entry.data[CONF_SERIAL]}
        if about and about.model:
            details["model"] = about.model
        if about and about.firmware:
            details["sw_version"] = about.firmware
        registry = dr.async_get(self.hass)
        device = registry.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, key)}, **details)
        if device.name_by_user and device.name_by_user != entry.title:
            # The entry was renamed after the device had been given a name of its own, which would
            # hide the new one: the two stay one name.
            registry.async_update_device(device.id, name_by_user=None)
        self._described[key] = described

    @callback
    def forget(self, entry: ConfigEntry) -> None:
        self._described.pop(camera_key(entry), None)
        self._words.pop(camera_key(entry), None)

    @callback
    def device_renamed(self, event: Event) -> None:
        """A camera's device was given a name (on the page that closes "Add device", or on the
        device's own page): its entry takes it, so the list of cameras shows the same name."""
        if event.data.get("action") != "update" or "name_by_user" not in (event.data.get("changes") or {}):
            return
        device = dr.async_get(self.hass).async_get(event.data["device_id"])
        if device is None or not device.name_by_user:
            return
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if (DOMAIN, camera_key(entry)) in device.identifiers and entry.title != device.name_by_user:
                self.hass.config_entries.async_update_entry(entry, title=device.name_by_user)

    # ------------------------------------------------------------ adding and changing a camera

    def entry_with(self, field: str, value: str, other_than: ConfigEntry | None = None) -> ConfigEntry | None:
        return next((entry for entry in self.hass.config_entries.async_entries(DOMAIN)
                     if entry.data.get(field) == value
                     and (other_than is None or entry.entry_id != other_than.entry_id)), None)

    def refusal(self, host: str, user: str, password: str) -> tuple[str, int] | None:
        """Why this login must not be sent to this address now, as (reason, minutes to wait), or
        None when it may: `already_refused` (it was refused a short while ago) or
        `too_many_refusals`."""
        now, login = time.monotonic(), fingerprint(user, password)
        recent = [(when, which) for when, which in self._refusals.get(host, ()) if now - when < REFUSAL_WINDOW]
        self._refusals[host] = recent
        same = [when for when, which in recent if which == login]
        if not same and len(recent) < MAX_REFUSALS:
            return None
        since = same[-1] if same else recent[0][0]
        return ("already_refused" if same else "too_many_refusals",
                max(1, int((REFUSAL_WINDOW - (now - since)) // 60) + 1))

    def refused(self, host: str, user: str, password: str) -> None:
        """This login was refused just now."""
        self._refusals.setdefault(host, []).append((time.monotonic(), fingerprint(user, password)))


# ---------------------------------------------------------------- set up

async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    hub = Hub(hass)
    try:
        await hub.server.start()
    except OSError as error:
        _LOGGER.error("The video server on localhost could not be started: %s", error)
        return False
    hass.data[DOMAIN] = hub
    renamed = hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, hub.device_renamed)

    async def stop(_event) -> None:
        renamed()
        await asyncio.gather(*(watch.stop() for watch in hub.watches.values()))
        await hub.heartbeat.stop()
        await hub.server.stop()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hub: Hub = hass.data[DOMAIN]
    data = entry.data
    watch = Watch(Camera(entry.title, data[CONF_HOST], data[CONF_USER], data[CONF_PASSWORD], data[CONF_SERIAL]),
                  lambda: hub.changed(entry), lambda: hub.moved(entry))
    if met := hub.met.pop(data[CONF_SERIAL], None):      # it was added or reconfigured a moment ago
        watch.begin_with(met)
    hub.watches[camera_key(entry)] = watch
    if entry.options.get(OPTION_WAKE):
        await hub.expect(entry, watch)
    hub.describe(entry)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    watch.start()
    return True


async def _async_entry_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The entry was renamed: its device and the log follow. Or its option was changed."""
    hub: Hub = hass.data[DOMAIN]
    if watch := hub.watches.get(camera_key(entry)):
        watch.rename(entry.title)
        if (watch.line is not None) != bool(entry.options.get(OPTION_WAKE)):
            hass.config_entries.async_schedule_reload(entry.entry_id)
    hub.describe(entry)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hub: Hub = hass.data[DOMAIN]
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    watch = hub.watches.pop(camera_key(entry))
    await watch.stop()
    if watch.line:
        await hub.heartbeat.remove(watch.line)
    hub.forget(entry)
    return True

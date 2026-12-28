""""Add device" and "Reconfigure" on the integration's page, inside Home Assistant, with a stand-in
camera on localhost that is asleep until the test wakes it.

    uv run pytest tests/test_flow.py
"""

import asyncio

import pytest

from homeassistant.components.camera import async_get_image
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryDisabler, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr

from .conftest import DOMAIN, until
from .fake_camera import FIRMWARE, HOST, MODEL, OTHER_SERIAL, PASSWORD, SERIAL, USER

OTHER_HOST = "192.0.2.9"
WRONG = "made-up-wrong-one"


@pytest.fixture(autouse=True)
def _short_wait(monkeypatch):
    from custom_components.icsee_local import config_flow
    monkeypatch.setattr(config_flow, "WAKE_WAIT", 1.0)


@pytest.fixture(autouse=True)
async def _stop(hass, start):
    """Whatever a dialog started is stopped after the test."""
    yield
    for flow in hass.config_entries.flow.async_progress():
        hass.config_entries.flow.async_abort(flow["flow_id"])
    await asyncio.sleep(0.01)


def typed(host=HOST, user=USER, password=PASSWORD):
    return {"host": host, "user": user, "password": password}


async def form(hass, source=SOURCE_USER, entry=None):
    context = {"source": source, **({"entry_id": entry.entry_id} if entry else {})}
    result = await hass.config_entries.flow.async_init(DOMAIN, context=context)
    assert result["type"] is FlowResultType.FORM
    return result


async def submit(hass, result, **values):
    return await hass.config_entries.flow.async_configure(result["flow_id"], typed(**values))


def wait_of(hass, result):
    """The task that waits for the camera."""
    return hass.config_entries.flow._progress[result["flow_id"]].async_get_progress_task()


async def after_the_wait(hass, result):
    """What the page shows once the wait is over. It learns from an event that it is, and then asks."""
    assert result["type"] is FlowResultType.SHOW_PROGRESS, result
    assert result["progress_action"] == "wake"
    waiting = wait_of(hass, result)
    async with asyncio.timeout(4):
        while not waiting.done():
            await asyncio.sleep(0.01)
    await hass.async_block_till_done()
    return await hass.config_entries.flow.async_configure(result["flow_id"])


def suggested(result, name):
    return next((key.description or {}).get("suggested_value") for key in result["data_schema"].schema if key == name)


# ------------------------------------------------------------------ Add device

async def test_a_camera_is_added_once_it_woke_with_one_login(hass, camera):
    result = await submit(hass, await form(hass))
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["description_placeholders"]["host"] == HOST
    await asyncio.sleep(0.1)
    assert not hass.config_entries.async_entries(DOMAIN)          # it still sleeps

    await camera.wake()
    result = await after_the_wait(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry, = hass.config_entries.async_entries(DOMAIN)
    assert (entry.title, entry.unique_id) == (f"Camera {MODEL}", SERIAL)
    assert dict(entry.data) == {**typed(), "serial": SERIAL}
    await until(hass, lambda: entry.state is ConfigEntryState.LOADED)

    device, = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert (device.model, device.sw_version, device.serial_number) == (MODEL, FIRMWARE, SERIAL)
    # What the dialog learned is there at once: the camera may sleep for hours after it.
    assert hass.states.get("binary_sensor.camera_solar_test_charging").state == "on"
    assert hass.states.get("sensor.camera_solar_test_battery").state == "unknown"      # until a second wake-up
    assert hass.states.get("image.camera_solar_test_motion_picture").state == "unknown"      # nothing moved yet
    assert (await async_get_image(hass, "camera.camera_solar_test_low")).content.startswith(b"\xff\xd8")
    assert hass.states.get("binary_sensor.camera_solar_test_awake").state == "on"
    await asyncio.sleep(0.4)
    assert camera.logins == 1                                     # the entry does not log in once more
    await camera.sleep()
    await until(hass, lambda: hass.states.get("binary_sensor.camera_solar_test_awake").state == "off")
    await camera.wake()
    await until(hass, lambda: camera.logins == 2)                 # the next wake-up is its own


async def test_a_camera_that_never_wakes_leaves_the_form_with_the_reason_and_what_was_typed(hass, camera):
    result = await after_the_wait(hass, await submit(hass, await form(hass)))
    assert (result["type"], result["errors"]) == (FlowResultType.FORM, {"base": "never_woke"})
    assert [suggested(result, name) for name in ("host", "user", "password")] == [HOST, USER, PASSWORD]
    assert camera.logins == 0

    # The page may ask for the form once more: the reason is still there.
    again = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert again["errors"] == {"base": "never_woke"}

    result = await submit(hass, again)
    await camera.wake()
    assert (await after_the_wait(hass, result))["type"] is FlowResultType.CREATE_ENTRY


async def test_a_refused_login_is_sent_once_whatever_is_submitted(hass, camera):
    await camera.wake()
    result = await after_the_wait(hass, await submit(hass, await form(hass), password=WRONG))
    assert result["errors"] == {"password": "wrong_login"}
    assert camera.logins == 1

    result = await submit(hass, result, password=WRONG)
    assert result["errors"] == {"password": "already_refused"}
    assert int(result["description_placeholders"]["minutes"]) >= 29
    result = await submit(hass, await form(hass), password=WRONG)           # nor from another dialog
    assert result["errors"] == {"password": "already_refused"}
    assert camera.logins == 1

    result = await after_the_wait(hass, await submit(hass, result))         # the right one goes through
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_after_three_refused_logins_nothing_is_sent(hass, camera):
    await camera.wake()
    result = await form(hass)
    for number in range(3):
        result = await after_the_wait(hass, await submit(hass, result, password=f"{WRONG}-{number}"))
        assert result["errors"] == {"password": "wrong_login"}
    result = await submit(hass, result)
    assert result["errors"] == {"base": "too_many_refusals"}
    assert camera.logins == 3


@pytest.mark.parametrize(("values", "errors"), [
    ({"host": "not a host!"}, {"host": "invalid_host"}),
    ({"user": " "}, {"user": "user_needed"}),
])
async def test_what_cannot_be_right_is_said_at_once(hass, camera, values, errors):
    result = await submit(hass, await form(hass), **values)
    assert (result["type"], result["errors"]) == (FlowResultType.FORM, errors)


async def test_a_camera_is_added_only_once(hass, camera, add_entry):
    add_entry("Camera Barn", OTHER_HOST, disabled_by=ConfigEntryDisabler.USER)
    result = await submit(hass, await form(hass), host=OTHER_HOST)          # by its address, without asking it
    assert result["errors"] == {"host": "already_configured"}
    assert result["description_placeholders"]["other"] == "Camera Barn"

    await camera.wake()                                                     # by its serial number
    result = await after_the_wait(hass, await submit(hass, result))
    assert result["errors"] == {"host": "already_configured"}
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_a_camera_that_fails_otherwise_says_why(hass, make_camera):
    camera = await make_camera(login_code=101)
    await camera.wake()
    result = await after_the_wait(hass, await submit(hass, await form(hass)))
    assert result["errors"] == {"base": "camera_failed"}
    assert "101" in result["description_placeholders"]["reason"]


async def test_a_camera_without_a_password(hass, make_camera):
    camera = await make_camera(password="")
    await camera.wake()
    result = await form(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": HOST, "user": USER})
    assert (await after_the_wait(hass, result))["type"] is FlowResultType.CREATE_ENTRY


async def test_closing_the_dialog_ends_the_wait(hass, camera):
    result = await submit(hass, await form(hass))
    waiting = wait_of(hass, result)
    hass.config_entries.flow.async_abort(result["flow_id"])
    await asyncio.sleep(0.05)
    assert waiting.done()
    await camera.wake()
    await asyncio.sleep(0.1)
    assert camera.logins == 0


# ------------------------------------------------------------------ Reconfigure

async def test_reconfigure_keeps_the_password_when_none_is_typed_and_logs_in_once(hass, camera, add_entry, start):
    entry = add_entry()
    await start()
    result = await form(hass, SOURCE_RECONFIGURE, entry)
    assert (suggested(result, "host"), suggested(result, "password")) == (HOST, None)      # it is not shown
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": HOST, "user": USER})
    await camera.wake()
    result = await after_the_wait(hass, result)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reconfigure_successful")
    assert entry.data["password"] == PASSWORD
    await asyncio.sleep(0.4)
    assert entry.state is ConfigEntryState.LOADED
    assert camera.logins == 1


async def test_a_changed_password_is_taken_without_the_old_one_being_sent_again(hass, camera, add_entry, start):
    entry = add_entry(password="made-up-old-one")
    hub = await start()
    result = await submit(hass, await form(hass, SOURCE_RECONFIGURE, entry))
    waiting = wait_of(hass, result)
    await camera.wake()
    await until(hass, waiting.done)
    await asyncio.sleep(0.3)                                      # the page takes its time to ask
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reconfigure_successful")
    await asyncio.sleep(0.3)
    assert (camera.logins, camera.refused) == (1, 0)
    assert not hass.config_entries.flow.async_progress()          # nobody is asked for a login
    assert hub.watches[entry.entry_id].problem is None


async def test_a_reconfigure_left_after_the_wait_gives_the_camera_back(hass, camera, add_entry, start):
    entry = add_entry()
    hub = await start()
    result = await submit(hass, await form(hass, SOURCE_RECONFIGURE, entry))
    waiting = wait_of(hass, result)
    await camera.wake()
    await until(hass, waiting.done)
    hass.config_entries.flow.async_abort(result["flow_id"])
    await until(hass, lambda: hub.watches[entry.entry_id].awake)


async def test_changing_a_camera_is_nothing_home_assistant_warns_about(hass, camera, add_entry, start, caplog):
    entry = add_entry()
    await start()
    result = await submit(hass, await form(hass, SOURCE_RECONFIGURE, entry))
    await camera.wake()
    await after_the_wait(hass, result)
    await asyncio.sleep(0.1)
    assert "update listener" not in caplog.text


async def test_reconfigure_takes_a_replacement_and_keeps_the_device(hass, make_camera, add_entry, start):
    entry = add_entry()
    await start()
    before, = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    camera = await make_camera(serial=OTHER_SERIAL, model="SOLAR-NEW")
    result = await submit(hass, await form(hass, SOURCE_RECONFIGURE, entry))
    await camera.wake()
    await after_the_wait(hass, result)
    await until(hass, lambda: hass.states.get("binary_sensor.camera_porch_awake").state == "on")
    after, = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert (after.id, after.serial_number, after.model) == (before.id, OTHER_SERIAL, "SOLAR-NEW")
    assert (entry.unique_id, entry.data["serial"]) == (OTHER_SERIAL, OTHER_SERIAL)


async def test_a_reconfigure_that_fails_leaves_the_entry_and_its_watch_as_they_were(hass, camera, add_entry, start):
    entry = add_entry()
    hub = await start()
    result = await after_the_wait(hass, await submit(hass, await form(hass, SOURCE_RECONFIGURE, entry), password=WRONG))
    assert result["errors"] == {"base": "never_woke"}
    assert entry.data["password"] == PASSWORD
    await camera.wake()
    await until(hass, lambda: hub.watches[entry.entry_id].awake)


async def test_an_entry_whose_login_is_refused_asks_for_the_right_one(hass, camera, add_entry, start):
    entry = add_entry(password=WRONG)
    await start()
    await camera.wake()
    await until(hass, lambda: hass.config_entries.flow.async_progress())
    flow, = hass.config_entries.flow.async_progress()
    assert (flow["context"]["source"], flow["step_id"], camera.logins) == ("reauth", "reconfigure", 1)

    result = await submit(hass, flow, password=WRONG)                       # the same one is not sent again
    assert result["errors"] == {"password": "already_refused"}
    assert camera.logins == 1
    result = await after_the_wait(hass, await submit(hass, result))
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reauth_successful")
    assert entry.data["password"] == PASSWORD

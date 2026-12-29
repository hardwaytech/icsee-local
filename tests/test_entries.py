"""A camera's entry, device and entities inside Home Assistant, with a stand-in camera on localhost.

    uv run pytest tests/test_entries.py
"""

import asyncio
import logging

import pytest
from pytest_homeassistant.common import mock_restore_cache_with_extra_data

from homeassistant.components.camera import CameraEntityFeature, async_get_image, async_get_stream_source
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import State, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import until
from .fake_camera import HOST, OTHER_SERIAL, PASSWORD, SERIAL
from .protocol.test_video import Player

LOW, HIGH, PICTURE = "camera.camera_porch_low", "camera.camera_porch_high", "image.camera_porch_motion_picture"
MOTION, AWAKE = "binary_sensor.camera_porch_motion", "binary_sensor.camera_porch_awake"
CHARGING, BATTERY = "binary_sensor.camera_porch_charging", "sensor.camera_porch_battery"
LAST_MOTION, LAST_WAKE = "sensor.camera_porch_last_motion", "sensor.camera_porch_last_wake_up"
IP, KEEP_AWAKE = "sensor.camera_porch_ip", "switch.camera_porch_keep_awake"
ALL = {LOW, HIGH, PICTURE, MOTION, AWAKE, CHARGING, BATTERY, LAST_MOTION, LAST_WAKE, IP, KEEP_AWAKE}


@pytest.fixture
async def porch(hass, camera, add_entry, start):
    """"Camera Porch" is set up and asleep. Its entry, its watch and the stand-in."""
    entry = add_entry()
    hub = await start()
    camera.entry, camera.hub, camera.watch = entry, hub, hub.watches[entry.entry_id]
    return camera


def state(hass, entity_id):
    return hass.states.get(entity_id).state


async def switch(hass, on):
    await hass.services.async_call("switch", "turn_on" if on else "turn_off", {"entity_id": KEEP_AWAKE}, blocking=True)


# ------------------------------------------------------------------ what there is

async def test_a_camera_has_one_device_with_eleven_entities(hass, porch):
    assert porch.entry.state is ConfigEntryState.LOADED
    device, = dr.async_entries_for_config_entry(dr.async_get(hass), porch.entry.entry_id)
    assert (device.name, device.serial_number) == ("Camera Porch", SERIAL)
    entities = er.async_entries_for_device(er.async_get(hass), device.id)
    assert {entity.entity_id for entity in entities} == ALL
    assert "unavailable" not in {state(hass, entity_id) for entity_id in ALL}


async def test_a_camera_that_was_never_awake_knows_nothing_yet(hass, porch):
    assert (state(hass, MOTION), state(hass, AWAKE), state(hass, KEEP_AWAKE)) == ("off", "off", "off")
    assert {state(hass, e) for e in (BATTERY, CHARGING, LAST_MOTION, LAST_WAKE, PICTURE)} == {"unknown"}
    assert state(hass, IP) == HOST


# ------------------------------------------------------------------ a wake-up

async def test_a_wake_up_with_a_motion(hass, porch):
    await porch.wake()
    await until(hass, lambda: porch.watch.battery and porch.watch.last_motion)
    assert (state(hass, AWAKE), state(hass, MOTION), state(hass, CHARGING)) == ("on", "on", "on")
    assert "unknown" not in {state(hass, LAST_MOTION), state(hass, LAST_WAKE), state(hass, PICTURE)}

    await porch.sleep()
    await until(hass, lambda: state(hass, AWAKE) == "off")
    assert (state(hass, MOTION), state(hass, CHARGING)) == ("on", "on")         # for a minute; as last read


async def test_a_wake_up_without_an_alarm_is_no_motion_and_does_not_hide_the_next_one(hass, porch):
    turned_on = []

    @callback
    def changed(event):
        if event.data["entity_id"] == MOTION and event.data["new_state"].state == "on":
            turned_on.append(porch.logins)
    hass.bus.async_listen("state_changed", changed)
    porch.alarm = None
    await porch.wake()
    await until(hass, lambda: porch.logins and porch.held == 0)
    assert (state(hass, AWAKE), state(hass, MOTION)) == ("on", "off")
    assert state(hass, LAST_WAKE) != "unknown"
    assert {state(hass, e) for e in (LAST_MOTION, PICTURE)} == {"unknown"}
    assert (await async_get_image(hass, LOW)).content == porch.watch.picture.data
    await porch.sleep()
    await until(hass, lambda: state(hass, AWAKE) == "off")
    porch.alarm = "PIRAlarm"
    await porch.wake()
    await until(hass, lambda: state(hass, MOTION) == "on")
    assert turned_on == [2]


async def test_the_picture_is_there_when_motion_turns_on(hass, porch):
    """So an automation that starts with Motion can use the picture at once."""
    seen = []

    @callback
    def changed(event):
        if event.data["entity_id"] == MOTION and event.data["new_state"].state == "on":
            seen.append(state(hass, PICTURE))
    hass.bus.async_listen("state_changed", changed)
    await porch.wake()
    await until(hass, lambda: seen)
    assert seen[0] not in ("unknown", "unavailable")


async def test_a_camera_added_before_the_picture_was_renamed_keeps_its_entity(hass, camera, add_entry, start):
    entry, old = add_entry(), "image.camera_porch_picture"
    er.async_get(hass).async_get_or_create("image", entry.domain, f"{entry.entry_id}_picture", config_entry=entry,
                                           suggested_object_id="camera_porch_picture")
    await start()
    assert hass.states.get(old).name == "Camera Porch Motion picture"
    assert hass.states.get(PICTURE) is None


async def test_the_battery_is_shown_once_a_second_wake_up_confirms_it(hass, porch):
    shown = []
    for percent in (74, 73, 74, 51, 74, 15, 60, 60):
        porch.percent, logins = percent, porch.logins
        await porch.wake()
        await until(hass, lambda logins=logins: porch.logins == logins + 1 and porch.watch.battery and porch.held == 0)
        await porch.sleep()
        await until(hass, lambda: state(hass, AWAKE) == "off")
        shown.append(state(hass, BATTERY))
    assert shown == ["unknown", "73", "73", "73", "73", "73", "73", "60"]


async def test_motion_turns_off_by_itself(hass, porch, monkeypatch):
    from custom_components.icsee_local import binary_sensor
    monkeypatch.setattr(binary_sensor, "MOTION_LASTS", 0.2)
    await porch.wake()
    await until(hass, lambda: state(hass, MOTION) == "on")
    await until(hass, lambda: state(hass, MOTION) == "off")


async def test_what_was_read_is_kept_over_a_restart(hass, camera, add_entry, start):
    then = "2026-12-01T10:00:00+00:00"
    moment = {"native_value": {"__type": "<class 'datetime.datetime'>", "isoformat": then},
              "native_unit_of_measurement": None}
    mock_restore_cache_with_extra_data(hass, (
        (State(BATTERY, "71"), {"native_value": 71, "native_unit_of_measurement": "%"}),
        (State(LAST_MOTION, then), moment), (State(LAST_WAKE, then), moment), (State(CHARGING, "on"), {})))
    add_entry()
    await start()
    assert [state(hass, e) for e in (BATTERY, LAST_MOTION, LAST_WAKE, CHARGING)] == ["71", then, then, "on"]


async def test_another_camera_at_the_address_is_told_and_left_alone(hass, make_camera, add_entry, start):
    camera = await make_camera(serial=OTHER_SERIAL)
    add_entry()
    await start()
    await camera.wake()
    await until(hass, lambda: hass.states.get(AWAKE).attributes["problem"] == "other_camera")
    assert (state(hass, MOTION), state(hass, PICTURE)) == ("off", "unknown")
    assert not hass.config_entries.flow.async_progress()


# ------------------------------------------------------------------ keep awake

async def test_keep_awake_holds_the_camera_and_lets_it_go(hass, porch):
    await switch(hass, True)
    assert state(hass, KEEP_AWAKE) == "on"
    await porch.wake()
    await until(hass, lambda: porch.watch._hold)
    await asyncio.sleep(0.3)
    assert porch.held == 1
    await switch(hass, False)
    await until(hass, lambda: porch.held == 0)


async def test_keep_awake_turns_itself_off_after_the_limit(hass, porch, monkeypatch):
    from custom_components.icsee_local import watcher
    monkeypatch.setattr(watcher, "HOLD_LIMIT", 0.3)
    await switch(hass, True)
    await porch.wake()
    await until(hass, lambda: porch.watch._hold)
    await until(hass, lambda: state(hass, KEEP_AWAKE) == "off")
    await until(hass, lambda: porch.held == 0)              # the stand-in notices a moment later


# ------------------------------------------------------------------ video and pictures

async def test_there_is_a_stream_only_while_the_camera_is_awake(hass, porch):
    def features():
        return [hass.states.get(e).attributes["supported_features"] for e in (LOW, HIGH)]

    assert features() == [0, 0]
    assert await async_get_stream_source(hass, LOW) is None
    await porch.wake()
    await until(hass, lambda: features() == [CameraEntityFeature.STREAM] * 2)
    low, high = await async_get_stream_source(hass, LOW), await async_get_stream_source(hass, HIGH)
    assert low.startswith("rtsp://127.0.0.1:") and low.endswith("/low") and high.endswith("/high")
    await porch.sleep()
    await until(hass, lambda: features() == [0, 0])
    assert "unavailable" not in (state(hass, LOW), state(hass, HIGH))


async def test_a_player_gets_the_video_and_the_camera_is_let_go_after_it(hass, porch):
    await porch.wake()
    await until(hass, lambda: porch.watch.picture and porch.held == 0)
    player = await Player(await async_get_stream_source(hass, HIGH)).open()
    status, _, body = await player.ask("DESCRIBE")
    assert status == 200 and "H265/90000" in body
    await player.ask("SETUP", f"{player.address}/trackID=0", Transport="RTP/AVP/TCP;unicast;interleaved=0-1")
    await player.ask("PLAY")
    assert (await player.packet())[0] == 0
    assert porch.held == 1
    player.writer.close()
    await until(hass, lambda: porch.held == 0)


async def test_a_sleeping_camera_shows_its_last_picture(hass, porch):
    await porch.wake()
    await until(hass, lambda: porch.watch.picture)
    await porch.sleep()
    await until(hass, lambda: state(hass, AWAKE) == "off")
    assert (await async_get_image(hass, LOW)).content == porch.watch.picture.data


# ------------------------------------------------------------------ names, secrets, the end

async def test_the_entry_and_the_device_share_one_name(hass, porch):
    registry = dr.async_get(hass)
    device, = dr.async_entries_for_config_entry(registry, porch.entry.entry_id)
    registry.async_update_device(device.id, name_by_user="Camera Garden")
    await hass.async_block_till_done()
    assert (porch.entry.title, porch.watch.camera.name) == ("Camera Garden", "Camera Garden")

    hass.config_entries.async_update_entry(porch.entry, title="Camera Yard")
    await hass.async_block_till_done()
    device = registry.async_get(device.id)
    assert (device.name, device.name_by_user) == ("Camera Yard", None)


async def test_the_password_is_in_no_state_and_no_log_line(hass, porch, caplog):
    caplog.set_level(logging.DEBUG)
    await porch.wake()
    await until(hass, lambda: porch.watch.battery and porch.watch.picture)
    address = await async_get_stream_source(hass, LOW)
    assert PASSWORD not in "".join(str(each.as_dict()) for each in hass.states.async_all())
    assert PASSWORD not in caplog.text and PASSWORD not in address
    assert PASSWORD.encode() not in porch.raw


async def test_nothing_of_it_is_logged_as_an_error(hass, porch, caplog):
    await porch.wake()
    await until(hass, lambda: porch.watch.battery and porch.held == 0)
    await porch.sleep()
    await until(hass, lambda: state(hass, AWAKE) == "off")
    said = [(r.name, r.getMessage()) for r in caplog.records if r.levelno >= logging.WARNING]
    assert [each for each in said if "icsee" in "".join(each) and "not been tested by" not in each[1]] == []


async def test_a_removed_camera_is_left_alone(hass, porch):
    await switch(hass, True)
    await porch.wake()
    await until(hass, lambda: porch.watch._hold)
    await hass.config_entries.async_remove(porch.entry.entry_id)
    await until(hass, lambda: porch.held == 0)
    connections = porch.connections
    await asyncio.sleep(0.2)
    assert porch.connections == connections
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), porch.entry.entry_id)
    assert not porch.hub.watches


async def test_an_entry_can_be_loaded_again(hass, porch):
    assert await hass.config_entries.async_reload(porch.entry.entry_id)
    await hass.async_block_till_done()
    await porch.wake()
    await until(hass, lambda: state(hass, AWAKE) == "on")

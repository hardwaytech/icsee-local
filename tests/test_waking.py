"""Waking a camera from Home Assistant: the option, the button, and opening the video, with a stand-in
camera on localhost and one for its network chip.

    uv run pytest tests/test_waking.py
"""

import asyncio
import logging
import socket

import pytest

from homeassistant.components.camera import (
    CameraEntityFeature,
    CameraWebRTCProvider,
    async_get_image,
    async_get_stream_source,
    async_register_webrtc_provider,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .conftest import DOMAIN, until
from .fake_camera import SERIAL, FakeChip
from .test_entries import ALL, AWAKE, HIGH, LAST_MOTION, LOW, MOTION, PICTURE, state

WAKE_UP = "button.camera_porch_wake_up"
MAKER = "198.51.100.7"


async def press(hass):
    await hass.services.async_call("button", "press", {"entity_id": WAKE_UP}, blocking=True)


def features(hass):
    return [hass.states.get(e).attributes["supported_features"] for e in (LOW, HIGH)]


@pytest.fixture
async def porch(hass, make_camera, add_entry, start):
    """"Camera Porch" can be woken, is asleep, and its chip has not connected yet."""
    camera = await make_camera(alarm=None)
    entry = add_entry(options={"wake": True})
    hub = await start()
    camera.entry, camera.hub, camera.watch = entry, hub, hub.watches[entry.entry_id]
    camera.chip = FakeChip(camera)
    yield camera
    await camera.chip.close()


@pytest.fixture
async def connected(hass, porch):
    await porch.chip.connect(porch.hub.heartbeat.port)
    await until(hass, lambda: porch.watch.line.asleep)
    return porch


# ------------------------------------------------------------------ the option

async def test_without_the_option_there_is_no_button_and_no_port(hass, camera, add_entry, start):
    entry = add_entry()
    hub = await start()
    assert hass.states.get(WAKE_UP) is None
    assert hub.heartbeat._server is None and hub.watches[entry.entry_id].line is None


async def test_the_option_adds_the_button_and_takes_it_away_again(hass, camera, add_entry, start):
    entry = add_entry()
    hub = await start()
    for wake in (True, False):
        form = await hass.config_entries.options.async_init(entry.entry_id)
        assert form["type"] is FlowResultType.FORM and form["description_placeholders"]["guide"].startswith("https://")
        assert form["data_schema"]({}) == {"wake": not wake}                  # it shows what is set now
        await hass.config_entries.options.async_configure(form["flow_id"], {"wake": wake})
        await until(hass, lambda wake=wake: (WAKE_UP in er.async_get(hass).entities) == wake
                    and entry.state is ConfigEntryState.LOADED)
        assert (hub.heartbeat._server is not None) == wake
        assert {e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)} \
            == (ALL | {WAKE_UP} if wake else ALL)


async def test_a_port_that_is_taken_is_told_and_the_rest_works(hass, camera, add_entry, start, monkeypatch, caplog):
    from custom_components.icsee_local import heartbeat
    with socket.create_server(("0.0.0.0", 0)) as taken:
        monkeypatch.setattr(heartbeat, "PORT", taken.getsockname()[1])
        entry = add_entry(options={"wake": True})
        await start()
        assert entry.state is ConfigEntryState.LOADED and state(hass, WAKE_UP) == "unavailable"
        assert any("could not be opened" in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR)
        await camera.wake()
        await until(hass, lambda: state(hass, MOTION) == "on" and camera.held == 0)
        assert await hass.config_entries.async_unload(entry.entry_id)


# ------------------------------------------------------------------ the button

async def test_the_button_can_be_pressed_once_the_camera_has_connected(hass, porch):
    assert state(hass, WAKE_UP) == "unavailable"
    assert features(hass) == [0, 0]
    await porch.chip.connect(porch.hub.heartbeat.port)
    await until(hass, lambda: state(hass, WAKE_UP) == "unknown")
    porch.chip.writer.close()
    await until(hass, lambda: state(hass, WAKE_UP) == "unavailable")


async def test_the_button_wakes_the_camera_which_did_not_move(hass, connected):
    await press(hass)
    assert state(hass, AWAKE) == "on"
    await until(hass, lambda: connected.watch.picture and connected.held == 0)
    assert [state(hass, each) for each in (MOTION, LAST_MOTION, PICTURE)] == ["off", "unknown", "unknown"]
    assert (await async_get_image(hass, LOW)).content == connected.watch.picture.data
    assert (connected.chip.woken, connected.logins) == (1, 1)
    assert state(hass, WAKE_UP) != "unavailable"


async def test_the_picture_of_a_motion_stays_when_the_button_is_pressed(hass, connected):
    await connected.chip.wake()                                   # something moves in front of it
    await until(hass, lambda: state(hass, MOTION) == "on" and connected.held == 0)
    taken, picture = state(hass, PICTURE), connected.watch.picture
    assert taken != "unknown"
    await connected.chip.sleep()
    await until(hass, lambda: state(hass, AWAKE) == "off")
    await press(hass)
    await until(hass, lambda: connected.watch.picture is not picture and connected.held == 0)
    assert state(hass, PICTURE) == taken


async def test_a_press_that_does_not_wake_the_camera_says_so(hass, connected):
    connected.chip.deaf = True
    with pytest.raises(HomeAssistantError, match="did not wake up"):
        await press(hass)


async def test_a_camera_woken_after_a_reload_connects_anew(hass, connected):
    assert await hass.config_entries.async_reload(connected.entry.entry_id)
    await hass.async_block_till_done()
    watch = connected.hub.watches[connected.entry.entry_id]
    await connected.chip.connect(connected.hub.heartbeat.port)
    await until(hass, lambda: watch.line.asleep)
    await press(hass)
    assert connected.chip.woken == 1


# ------------------------------------------------------------------ the video

async def test_opening_the_video_wakes_the_camera(hass, connected):
    assert features(hass) == [CameraEntityFeature.STREAM] * 2
    assert (await async_get_stream_source(hass, LOW)).startswith("rtsp://127.0.0.1:")
    assert (connected.chip.woken, state(hass, AWAKE)) == (1, "on")
    assert state(hass, MOTION) == "off"


async def test_nothing_home_assistant_does_by_itself_wakes_the_camera(hass, connected):
    asked = []

    class Provider(CameraWebRTCProvider):
        domain = "made_up"

        def async_is_supported(self, stream_source):
            asked.append(stream_source)
            return True

        async def async_handle_async_webrtc_offer(self, camera, offer_sdp, session_id, send_message):
            pass

        async def async_on_webrtc_candidate(self, session_id, candidate):
            pass

        def async_close_session(self, session_id):
            pass

    remove = async_register_webrtc_provider(hass, Provider())
    await until(hass, lambda: len(asked) == 2)
    with pytest.raises(HomeAssistantError):                       # a still picture: there is none yet
        await async_get_image(hass, LOW)
    await asyncio.sleep(0.1)
    assert (connected.chip.woken, state(hass, AWAKE)) == (0, "off")
    remove()
    await hass.async_block_till_done()


async def test_a_camera_that_slept_again_is_woken_by_the_next_who_opens_the_video(hass, connected, monkeypatch):
    stopped = []

    class Stream:                                    # Home Assistant's own, which would need a real video
        available = True

        def set_update_callback(self, _callback):
            pass

        async def stop(self):
            stopped.append(self)

    monkeypatch.setattr("homeassistant.components.camera.entity.create_stream", lambda *_args, **_more: Stream())
    entity = hass.data["camera"].get_entity(LOW)
    for number in (1, 2):
        await until(hass, lambda: connected.watch.line.asleep)
        assert await entity.async_create_stream() is not None
        assert connected.chip.woken == number
        await until(hass, lambda: connected.held == 0 and connected.watch.line._key == connected.chip.keys[-1])
        await connected.chip.sleep()
        await until(hass, lambda: state(hass, AWAKE) == "off")
        assert len(stopped) == number and entity.stream is None and features(hass)[0] == CameraEntityFeature.STREAM


# ------------------------------------------------------------------ the maker's server

async def test_the_makers_server_is_kept_with_the_entry(hass, porch, monkeypatch):
    from custom_components.icsee_local import heartbeat
    monkeypatch.setattr(heartbeat, "usable", lambda address: address == MAKER)
    monkeypatch.setattr(heartbeat.Line, "_pass_on", lambda _line: None)
    porch.maker = MAKER
    await porch.wake()
    await until(hass, lambda: porch.entry.data.get("maker") == MAKER)
    await porch.sleep()
    assert porch.hub.watches[porch.entry.entry_id] is porch.watch         # nothing was reloaded for it
    assert await hass.config_entries.async_reload(porch.entry.entry_id)
    assert porch.hub.watches[porch.entry.entry_id].line._address == MAKER


async def test_no_serial_number_or_key_is_logged(hass, connected, caplog):
    caplog.set_level(logging.DEBUG)
    await press(hass)
    connected.chip.writer.close()
    await until(hass, lambda: state(hass, WAKE_UP) == "unavailable")
    ours = "".join(r.getMessage() for r in caplog.records if DOMAIN in r.name)
    assert "connected" in ours and SERIAL not in ours and "@xm" not in ours

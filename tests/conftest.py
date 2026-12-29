"""Home Assistant itself for the tests that need it (pytest-homeassistant), with this
repository's custom_components. The camera is a stand-in on localhost that sleeps and wakes.

    uv sync
    uv run pytest

The tests of tests/protocol need none of this: they run with Python alone.
"""

import asyncio

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.setup import async_setup_component

from .fake_camera import HOST, PASSWORD, SERIAL, USER, FakeCamera

DOMAIN = "icsee_local"

# The waits of the real thing, made short.
QUICK = {"PROBE_TIMEOUT": 0.2, "PROBE_EVERY": 0.02, "PROBE_SOON": 0.02, "WAKE_GAP": 0.15,
         "ALARM_WAIT": 0.7, "LINGER": 0.1, "FEED_LINGER": 0.1, "SAME_ALARM": 0.05}


async def until(hass, condition, seconds=5.0):
    """Wait until the condition holds, then until Home Assistant has nothing left to do."""
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.01)
    await hass.async_block_till_done()


@pytest.fixture(autouse=True)
def _real_sockets(socket_enabled):
    """Real sockets: the stand-in camera is reached over localhost."""
    yield


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def _short_waits(monkeypatch):
    from custom_components.icsee_local import watcher
    for name, value in QUICK.items():
        monkeypatch.setattr(watcher, name, value)


@pytest.fixture(autouse=True)
def _any_free_port(monkeypatch):
    """The port cameras are woken over is a free one here, and nothing is passed on to the internet."""
    from custom_components.icsee_local import heartbeat
    monkeypatch.setattr(heartbeat, "PORT", 0)
    monkeypatch.setattr(heartbeat, "GONE_AFTER", 0.2)
    monkeypatch.setattr(heartbeat, "WAKE_ANSWER", 0.2)
    monkeypatch.setattr(heartbeat, "usable", lambda _address: False)


@pytest.fixture
async def make_camera(monkeypatch):
    """A stand-in camera that sleeps: await make_camera(alarm=None, ...)."""
    from custom_components.icsee_local import dvrip
    made = []

    async def _make(**options):
        camera = await FakeCamera(**options).wake()      # once, so that it has a port
        monkeypatch.setattr(dvrip, "PORT", camera.port)
        await camera.sleep()
        made.append(camera)
        return camera

    yield _make
    for camera in made:
        await camera.sleep()


@pytest.fixture
async def camera(make_camera):
    return await make_camera()


@pytest.fixture
def add_entry(hass):
    """An entry as "Add device" leaves it, once its camera was given a name."""
    def _add(title="Camera Porch", host=HOST, serial=SERIAL, user=USER, password=PASSWORD, **more):
        entry = MockConfigEntry(domain=DOMAIN, title=title, unique_id=serial, version=1, data={
            "host": host, "serial": serial, "user": user, "password": password}, **more)
        entry.add_to_hass(hass)
        return entry
    return _add


@pytest.fixture
async def start(hass):
    """Set the integration up, with the entries there are."""
    async def _start():
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        return hass.data[DOMAIN]

    yield _start
    if hub := hass.data.get(DOMAIN):
        for watch in list(hub.watches.values()):
            await watch.stop()
        await hub.heartbeat.stop()
        await hub.server.stop()

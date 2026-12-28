"""Each camera's video: two entities on its device, "Low" and "High".

    Low    the camera's sub stream, the smaller one
    High   its main stream, full size

There is video only while the camera is awake. While it sleeps, both show the last picture, and say
that they have no stream (`supported_features`), so that Home Assistant's players show that picture
instead of an error.

When the camera can be woken from Home Assistant, which is an option (heartbeat.py), they say that
they have one while it sleeps too, and opening it wakes the camera: that takes 4 to 5 seconds, and the
video some more.

Someone who already looks when the camera wakes gets its pictures as they come, about two a second,
and the camera is kept awake for it. The video itself starts when the player is opened anew: a
player asks only once what a camera can do.

Looking at the video keeps the camera awake, and that uses its battery up: after a few minutes
(watcher.HOLD_LIMIT) the camera is let go.
"""

from __future__ import annotations

from contextvars import ContextVar

from aiohttp import web

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import OfCamera

STREAMS = {"low": "Low", "high": "High"}

# Set while Home Assistant asks for a stream's address only to find out which player fits it, as it does
# by itself at every start: no camera is woken for that.
_only_asking: ContextVar[bool] = ContextVar("icsee_local_only_asking", default=False)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub = hass.data[DOMAIN]
    async_add_entities([IcseeCamera(hub, entry, stream) for stream in STREAMS])


class IcseeCamera(OfCamera, Camera):
    _attr_brand = "iCSee"

    def __init__(self, hub, entry: ConfigEntry, stream: str) -> None:
        super().__init__()
        self.of(hub, entry, stream)
        self._hub, self._stream_name = hub, stream
        self._attr_name = STREAMS[stream]
        self.stream_options["rtsp_transport"] = "tcp"
        self._playable = self._watch.can_play
        self._features()

    def _features(self) -> bool:
        """Say whether there is video now. False: nothing changed."""
        features = CameraEntityFeature.STREAM if self._watch.can_open else CameraEntityFeature(0)
        if features == self._attr_supported_features:
            return False
        self._attr_supported_features = features
        return True

    @property
    def available(self) -> bool:
        return True                     # also while a stream that was open has ended: there is the picture

    @callback
    def _changed(self) -> None:
        before, self._playable = self._playable, self._watch.can_play
        over = before and not self._playable
        if over and self.stream is not None:           # the next one who opens it gets a new one
            stream, self.stream = self.stream, None
            self.hass.async_create_task(stream.stop())
        if self._features() or over:
            self.async_write_ha_state()

    async def async_refresh_providers(self, *, write_state: bool = True) -> None:
        asking = _only_asking.set(True)
        try:
            await super().async_refresh_providers(write_state=write_state)
        finally:
            _only_asking.reset(asking)

    async def stream_source(self) -> str | None:
        there = self._watch.can_open if _only_asking.get() else await self._watch.wake_for_video()
        return self._hub.video_address(self._key, self._stream_name) if there else None

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        return await self._watch.current_picture()

    async def handle_async_mjpeg_stream(self, request: web.Request) -> web.StreamResponse | None:
        with self._watch.looking():
            return await super().handle_async_mjpeg_stream(request)

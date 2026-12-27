"""Each camera's video: two entities on its device, "Low" and "High".

    Low    the camera's sub stream, the smaller one
    High   its main stream, full size

There is video only while the camera is awake. While it sleeps, both show the last picture, and say
that they have no stream (`supported_features`), so that Home Assistant's players show that picture
instead of an error.

Someone who already looks when the camera wakes gets its pictures as they come, about two a second,
and the camera is kept awake for it. The video itself starts when the player is opened anew: a
player asks only once what a camera can do.

Looking at the video keeps the camera awake, and that uses its battery up: after a few minutes
(watcher.HOLD_LIMIT) the camera is let go.
"""

from __future__ import annotations

from aiohttp import web

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import OfCamera

STREAMS = {"low": "Low", "high": "High"}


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
        self._features()

    def _features(self) -> bool:
        """Say whether there is video now. False: nothing changed."""
        features = CameraEntityFeature.STREAM if self._watch.can_play else CameraEntityFeature(0)
        if features == self._attr_supported_features:
            return False
        self._attr_supported_features = features
        return True

    @property
    def available(self) -> bool:
        return True                     # also while a stream that was open has ended: there is the picture

    @callback
    def _changed(self) -> None:
        if self._features():
            if not self._watch.can_play and self.stream is not None:
                stream, self.stream = self.stream, None
                self.hass.async_create_task(stream.stop())
            self.async_write_ha_state()

    async def stream_source(self) -> str | None:
        return self._hub.video_address(self._key, self._stream_name) if self._watch.can_play else None

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        return await self._watch.current_picture()

    async def handle_async_mjpeg_stream(self, request: web.Request) -> web.StreamResponse | None:
        with self._watch.looking():
            return await super().handle_async_mjpeg_stream(request)

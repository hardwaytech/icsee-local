"""The "Motion picture" image of a camera's device: the last picture the camera took at a motion.

One is taken at every wake-up that is a motion, right after the login and before anything else is
asked, and it is there when Motion turns on. Another is taken when the camera tells a motion itself.
The state is the time it was taken. A wake-up somebody asked for, a look at the video and the first
visit in the dialog do not change it: those pictures are shown by Low and High only (camera.py).

The picture is kept in memory: after a Home Assistant restart the entity is unknown until the next
motion. `image.snapshot` saves it to a file.
"""

from __future__ import annotations

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import OfCamera


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([MotionPicture(hass, hass.data[DOMAIN], entry)])


class MotionPicture(OfCamera, ImageEntity):
    _attr_name = "Motion picture"
    _attr_icon = "mdi:image"
    _attr_content_type = "image/jpeg"

    def __init__(self, hass: HomeAssistant, hub, entry: ConfigEntry) -> None:
        super().__init__(hass)
        self.of(hub, entry, "picture")                 # its name until 0.2.0: who has it keeps its entity
        self._show()

    def _show(self) -> bool:
        """Take over the time of the picture there is now. False: it is the same one."""
        taken = self._watch.motion_picture.taken if self._watch.motion_picture else None
        if taken == self._attr_image_last_updated:
            return False
        self._attr_image_last_updated = taken
        return True

    @callback
    def _changed(self) -> None:
        if self._show():
            self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        return self._watch.motion_picture.data if self._watch.motion_picture else None

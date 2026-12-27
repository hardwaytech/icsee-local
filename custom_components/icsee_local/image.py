"""The "Picture" image of a camera's device: the last picture the camera took for Home Assistant.

One is taken at every wake-up, right after the login and before anything else is asked, and it is
there when Motion turns on. Another is taken when the camera tells a motion. The state is the time
it was taken. `motion` is true for a picture taken at a motion, a wake-up included.

The picture is kept in memory: after a Home Assistant restart the entity is unknown until the camera
wakes again. `image.snapshot` saves it to a file.
"""

from __future__ import annotations

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import OfCamera


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([LastPicture(hass, hass.data[DOMAIN], entry)])


class LastPicture(OfCamera, ImageEntity):
    _attr_name = "Picture"
    _attr_icon = "mdi:image"
    _attr_content_type = "image/jpeg"

    def __init__(self, hass: HomeAssistant, hub, entry: ConfigEntry) -> None:
        super().__init__(hass)
        self.of(hub, entry, "picture")
        self._show()

    def _show(self) -> bool:
        """Take over the time of the picture there is now. False: it is the same one."""
        taken = self._watch.picture.taken if self._watch.picture else None
        if taken == self._attr_image_last_updated:
            return False
        self._attr_image_last_updated = taken
        return True

    @callback
    def _changed(self) -> None:
        if self._show():
            self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        return self._watch.picture.data if self._watch.picture else None

    @property
    def extra_state_attributes(self) -> dict:
        return {"motion": self._watch.picture.motion} if self._watch.picture else {}

"""What every entity of a camera has in common: its device, its unique id, and when it is updated."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, SIGNAL, camera_key


class OfCamera(Entity):
    """Always available: a camera that sleeps is a camera that works."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def of(self, hub, entry: ConfigEntry, what: str) -> None:
        self._key = camera_key(entry)
        self._watch = hub.watches[self._key]
        self._attr_unique_id = f"{self._key}_{what}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, self._key)})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL.format(self._key), self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

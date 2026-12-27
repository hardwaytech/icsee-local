"""The switch "Keep awake" of a camera's device.

It does not wake the camera: nothing on the local network is known to do that. While it is on, the
next time the camera wakes it is kept awake, so that there is time to look at its video. That uses
the battery up, so the switch turns itself off after the camera was kept awake for a few minutes
(watcher.HOLD_LIMIT). It is off after a restart.
"""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import OfCamera


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([KeepAwake(hass.data[DOMAIN], entry)])


class KeepAwake(OfCamera, SwitchEntity):
    _attr_name = "Keep awake"
    _attr_icon = "mdi:eye-lock-open"

    def __init__(self, hub, entry: ConfigEntry) -> None:
        self.of(hub, entry, "keep_awake")

    @property
    def is_on(self) -> bool:
        return self._watch.keep_awake

    async def async_turn_on(self, **_kwargs) -> None:
        self._watch.set_keep_awake(True)

    async def async_turn_off(self, **_kwargs) -> None:
        self._watch.set_keep_awake(False)

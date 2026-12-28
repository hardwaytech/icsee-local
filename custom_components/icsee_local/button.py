"""The button "Wake up" of a camera's device.

It is there only when "Wake the camera from Home Assistant" is on in the camera's options, and can be
pressed only while the camera's own connection comes to Home Assistant (heartbeat.py), which a rule in
the router has to see to. The camera is awake a few seconds after the press, takes a picture, and
goes back to sleep, unless "Keep awake" is on or its video is opened.
"""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import OfCamera


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    button = WakeUp(hass.data[DOMAIN], entry)
    if button.wanted:
        async_add_entities([button])
        return
    registry = er.async_get(hass)
    if left := registry.async_get_entity_id("button", DOMAIN, button.unique_id):      # the option was turned off
        registry.async_remove(left)


class WakeUp(OfCamera, ButtonEntity):
    _attr_name = "Wake up"
    _attr_icon = "mdi:alarm"

    def __init__(self, hub, entry: ConfigEntry) -> None:
        self.of(hub, entry, "wake_up")

    @property
    def wanted(self) -> bool:
        return self._watch.line is not None

    @property
    def available(self) -> bool:
        return self._watch.can_wake

    async def async_press(self) -> None:
        if not await self._watch.wake():
            raise HomeAssistantError(f"{self._watch.camera.name} did not wake up. Try again in a minute")

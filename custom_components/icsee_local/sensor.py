"""Four sensors on each camera's device.

Battery        in percent, as the camera reported it when it was awake and knew it. A new number is
               shown once a second wake-up confirms it (Steady in watcher.py)
Last motion    when the camera last told a motion
Last wake-up   when it last woke, whatever woke it
IP             the address it was set up with

A camera can only be read while it is awake, which can be hours away, so the first three keep their
value over a restart of Home Assistant.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorEntityDescription, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import OfCamera
from .watcher import Watch


@dataclass(frozen=True, kw_only=True)
class Description(SensorEntityDescription):
    value: Callable[[Watch], int | str | datetime | None]


SENSORS = (
    Description(key="battery", name="Battery", device_class=SensorDeviceClass.BATTERY,
                native_unit_of_measurement=PERCENTAGE, state_class=SensorStateClass.MEASUREMENT,
                entity_category=EntityCategory.DIAGNOSTIC,
                value=lambda watch: watch.percent),
    Description(key="last_motion", name="Last motion", device_class=SensorDeviceClass.TIMESTAMP,
                value=lambda watch: watch.last_motion),
    Description(key="last_wake", name="Last wake-up", device_class=SensorDeviceClass.TIMESTAMP,
                entity_category=EntityCategory.DIAGNOSTIC, value=lambda watch: watch.last_wake),
    Description(key="ip", name="IP", icon="mdi:ip-network", entity_category=EntityCategory.DIAGNOSTIC,
                value=lambda watch: watch.camera.host),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([CameraSensor(hass.data[DOMAIN], entry, description) for description in SENSORS])


class CameraSensor(OfCamera, RestoreSensor):
    entity_description: Description

    def __init__(self, hub, entry: ConfigEntry, description: Description) -> None:
        self.of(hub, entry, description.key)
        self.entity_description = description
        self._before: int | str | datetime | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if last := await self.async_get_last_sensor_data():
            self._before = last.native_value

    @property
    def native_value(self) -> int | str | datetime | None:
        value = self.entity_description.value(self._watch)
        return self._before if value is None else value

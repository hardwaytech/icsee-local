"""Three binary sensors on each camera's device.

Motion     on when the camera wakes, since it is its motion sensor that wakes it, or tells a motion
           while it is awake, and for MOTION_LASTS seconds after the last one: the camera never says
           that a motion ended.
Awake      on while the camera is awake, whatever woke it. `problem` says why the camera is not
           logged in to, when it is not.
Charging   on while the sun charges the battery, as the camera last reported it.
"""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN, MOTION_LASTS, SIGNAL_MOTION
from .entity import OfCamera


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub = hass.data[DOMAIN]
    async_add_entities([Motion(hub, entry), Awake(hub, entry), Charging(hub, entry)])


class Motion(OfCamera, BinarySensorEntity):
    _attr_name = "Motion"
    _attr_device_class = BinarySensorDeviceClass.MOTION

    def __init__(self, hub, entry: ConfigEntry) -> None:
        self.of(hub, entry, "motion")
        self._attr_is_on = False
        self._timer = None                # turns it off

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_MOTION.format(self._key), self._moved))
        self.async_on_remove(self._cancel)

    @callback
    def _cancel(self) -> None:
        if self._timer is not None:
            self._timer()
            self._timer = None

    @callback
    def _moved(self) -> None:
        self._cancel()
        self._timer = async_call_later(self.hass, MOTION_LASTS, self._over)
        self._attr_is_on = True
        self.async_write_ha_state()

    @callback
    def _over(self, _now) -> None:
        self._timer = None
        self._attr_is_on = False
        self.async_write_ha_state()

    @callback
    def _changed(self) -> None:
        """Only a motion changes it."""


class Awake(OfCamera, BinarySensorEntity):
    _attr_name = "Awake"
    _attr_icon = "mdi:sleep-off"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub, entry: ConfigEntry) -> None:
        self.of(hub, entry, "awake")

    @property
    def is_on(self) -> bool:
        return self._watch.awake

    @property
    def extra_state_attributes(self) -> dict:
        return {"problem": self._watch.problem}


class Charging(OfCamera, BinarySensorEntity, RestoreEntity):
    _attr_name = "Charging"
    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub, entry: ConfigEntry) -> None:
        self.of(hub, entry, "charging")
        self._before: bool | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) and last.state in ("on", "off"):
            self._before = last.state == STATE_ON

    @property
    def is_on(self) -> bool | None:
        return self._watch.battery.charging if self._watch.battery else self._before

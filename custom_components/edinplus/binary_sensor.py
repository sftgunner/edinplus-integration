"""Binary sensor platform for the eDIN+ HomeAssistant integration."""
from __future__ import annotations

from typing import Any

import logging
from .const import DOMAIN
from . import npu_device_id

from homeassistant.helpers.entity import DeviceInfo
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

LOGGER = logging.getLogger(__name__)

# This function is called as part of the __init__.async_setup_entry (via the
# hass.config_entries.async_forward_entry_setup call)
async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add binary sensors for passed config_entry in HA."""
    # The hub is loaded from the associated hass.data entry that was created in the
    # __init__.async_setup_entry function
    npu = hass.data[DOMAIN][config_entry.entry_id]

    # Add all entities to HA; they are low-level channel objects from
    # ``edinplus.py`` but we don't depend on their concrete class here.
    async_add_entities(
        EdinPlusBinarySensor(binary_sensor) for binary_sensor in npu.binary_sensors
    )

class EdinPlusBinarySensor(BinarySensorEntity):
    """Representation of an eDIN+ Binary Sensor."""

    def __init__(self, binary_sensor) -> None:
        """Initialise an eDIN+ Binary Sensor."""
        self._binary_sensor = binary_sensor
        self._attr_name = self._binary_sensor.name
        self._attr_unique_id = f"{self._binary_sensor.sensor_id}_binary_sensor"
        self._state = None
        LOGGER.debug(f"[{self._binary_sensor.hub._hostname}] Initialising binary sensor: {self._binary_sensor.name} ({self._binary_sensor.sensor_id})")

    async def async_added_to_hass(self) -> None:
        """Run when this Entity has been added to HA."""
        self._binary_sensor.register_callback(self.async_write_ha_state)

    async def async_will_remove_from_hass(self) -> None:
        """Entity being removed from hass."""
        # The opposite of async_added_to_hass. Remove any registered callbacks here.
        self._binary_sensor.remove_callback(self.async_write_ha_state)

    @property
    def device_info(self) -> DeviceInfo:
        """Match sensor to the input device"""
        suggested_area = self._binary_sensor.area if self._binary_sensor.hub._config.auto_suggest_areas else None
        
        # For wallplate buttons, group them under the wallplate device
        if hasattr(self._binary_sensor, '_is_wallplate_button') and self._binary_sensor._is_wallplate_button:
            # Use the wallplate device ID (address-1) instead of the individual button ID
            wallplate_device_id = f"edinplus-{self._binary_sensor.hub.serial_num}-{self._binary_sensor._address}-1"
            return DeviceInfo(
                identifiers={(DOMAIN, wallplate_device_id)},
                name=f"{self._binary_sensor.area} {self._binary_sensor._wallplate_name} keypad",
                model=self._binary_sensor.model,
                manufacturer=self._binary_sensor.hub.manufacturer,
                suggested_area=suggested_area,
                via_device_id=npu_device_id(self.hass, self._binary_sensor.hub),
                configuration_url=f"http://{self._binary_sensor.hub._hostname}",
            )
        
        # For regular binary sensors (contact inputs), each is its own device
        return DeviceInfo(
            identifiers={(DOMAIN,self._binary_sensor.sensor_id)},
            name=self.name,
            model=self._binary_sensor.model,
            manufacturer=self._binary_sensor.hub.manufacturer,
            suggested_area=suggested_area,
            via_device_id=npu_device_id(self.hass, self._binary_sensor.hub),
            configuration_url=f"http://{self._binary_sensor.hub._hostname}",
        )

    @property
    def is_on(self) -> bool | None:
        """Return true if sensor is closed."""
        return self._binary_sensor._is_on

# Can also add device_class... possibly as opening?
"""Hot water and heating water target temperatures."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import NctrEntity
from .hub import NctrHub
from .profiles import NCTR60WIFI_CANDIDATE

HOT_WATER_RANGE = NCTR60WIFI_CANDIDATE.ranges.hot_water
HEATING_WATER_RANGE = NCTR60WIFI_CANDIDATE.ranges.heating_water


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    hub: NctrHub = entry.runtime_data
    async_add_entities(
        [
            NctrHotWaterNumber(entry, hub, "hot_water_target"),
            NctrHeatingWaterNumber(entry, hub, "heating_water_target"),
        ]
    )


class NctrHotWaterNumber(NctrEntity, NumberEntity):
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = HOT_WATER_RANGE[0]
    _attr_native_max_value = HOT_WATER_RANGE[1]
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self) -> float | None:
        return self.hub.state.hot_water_target

    async def async_set_native_value(self, value: float) -> None:
        await self._run(self.hub.async_set_hot_water_target(round(value)))


class NctrHeatingWaterNumber(NctrEntity, NumberEntity):
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = HEATING_WATER_RANGE[0]
    _attr_native_max_value = HEATING_WATER_RANGE[1]
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self) -> float | None:
        return self.hub.state.heating_water_target

    async def async_set_native_value(self, value: float) -> None:
        await self._run(self.hub.async_set_heating_water_target(round(value)))

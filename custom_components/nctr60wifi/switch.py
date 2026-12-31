"""Power as a switch for dashboard cards.

The climate entity's on/off does the same; this one is hidden by default.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import NctrEntity
from .hub import NctrHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    hub: NctrHub = entry.runtime_data
    async_add_entities([NctrPowerSwitch(entry, hub, "power")])


class NctrPowerSwitch(NctrEntity, SwitchEntity):
    _attr_entity_registry_visible_default = False

    @property
    def is_on(self) -> bool | None:
        return self.hub.state.power_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._run(self.hub.async_set_power(True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._run(self.hub.async_set_power(False))

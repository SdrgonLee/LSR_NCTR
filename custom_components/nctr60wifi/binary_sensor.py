"""Controller connection state for the NCTR-60WIFI local integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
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
    async_add_entities([NctrConnection(entry, hub, "connection")])


class NctrConnection(NctrEntity, BinarySensorEntity):
    """On while the controller is connected and its state report is fresh."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _requires_ready = False

    @property
    def is_on(self) -> bool:
        return self.hub.ready

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        stats = self.hub.stats
        target = self.hub.provision_target()
        return {
            "tcp_connected": self.hub.connected,
            "peer": self.hub.peer,
            "connections": stats.connections,
            "state_reports": stats.state_reports,
            "resumed_sessions": stats.resumed,
            "silent_closes": stats.silent_closes,
            "last_disconnect": stats.last_disconnect,
            "state_flags": None if self.hub.state.flags is None else f"{self.hub.state.flags:02X}",
            "unknown_events": dict(stats.unknown_events),
            "last_unknown": stats.last_unknown,
            "provision_server": target["server_url"],
            "provision_port": target["port"],
        }

"""Diagnostics download for the NCTR-60WIFI local integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .hub import NctrHub


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    hub: NctrHub = entry.runtime_data
    return {
        "entry": {**entry.data, **entry.options},
        "hub": hub.diagnostics(),
    }

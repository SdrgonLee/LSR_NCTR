"""NCTR-60WIFI Local — Home Assistant integration (V5).

The Home Assistant layer is imported lazily inside the setup functions so the
standalone protocol modules in this package (protocol, profiles, messages,
provision, observer, responder, hub) can also be imported by the PC tools on
a machine without Home Assistant installed.

V4 provided read-only state sensors.  V5 adds one-shot control commands
(power, room, ondol, hot water, bath, away, hot water only, reservation) using
the candidate NCTR-200 command formats; each command must be verified on the
real controller before it is relied on.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Start the TCP server the controller connects to."""
    from homeassistant.const import CONF_HOST, CONF_PORT, Platform
    from homeassistant.exceptions import ConfigEntryNotReady
    from homeassistant.util import dt as dt_util

    from .addressing import advertised_ip, async_lan
    from .const import CONF_ALLOWED_CLIENT, DEFAULT_HOST, DEFAULT_PORT
    from .hub import NctrHub

    settings = {**entry.data, **entry.options}
    host = str(settings.get(CONF_HOST, DEFAULT_HOST))
    lan_ip, _ = await async_lan(hass)
    hub = NctrHub(
        host,
        int(settings.get(CONF_PORT, DEFAULT_PORT)),
        str(settings.get(CONF_ALLOWED_CLIENT) or "") or None,
        now=dt_util.now,
        advertised_ip=advertised_ip(host, lan_ip),
    )
    try:
        await hub.async_start()
    except OSError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="port_unavailable",
            translation_placeholders={"port": str(hub.port), "error": str(err)},
        ) from err

    entry.runtime_data = hub
    await hass.config_entries.async_forward_entry_setups(
        entry,
        [
            Platform.BINARY_SENSOR,
            Platform.CLIMATE,
            Platform.NUMBER,
            Platform.SELECT,
            Platform.SENSOR,
            Platform.SWITCH,
        ],
    )

    options = dict(entry.options)

    async def reload_on_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
        # Only option changes restart the server.
        if dict(entry.options) != options:
            await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(reload_on_options))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Stop the server and unload entities."""
    from homeassistant.const import Platform

    unloaded = await hass.config_entries.async_unload_platforms(
        entry,
        [
            Platform.BINARY_SENSOR,
            Platform.CLIMATE,
            Platform.NUMBER,
            Platform.SELECT,
            Platform.SENSOR,
            Platform.SWITCH,
        ],
    )
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded

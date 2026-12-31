"""Config flow: start the local TCP server the controller connects to.

Structure adapted from Local_nctr200 (MIT, blazepsyki), without the in-HA
provisioning step.  Provisioning is done from a PC with tools/provision.py.
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback

from . import provision
from .addressing import advertised_ip, async_lan
from .const import CONF_ALLOWED_CLIENT, DEFAULT_HOST, DEFAULT_PORT, DOMAIN

UNKNOWN = "?"


def _settings_schema(defaults: dict[str, Any], lan: str | None) -> vol.Schema:
    allowed = defaults.get(CONF_ALLOWED_CLIENT)
    if allowed is None:
        allowed = lan or ""
    return vol.Schema(
        {
            vol.Optional(CONF_ALLOWED_CLIENT, description={"suggested_value": allowed}): str,
            vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=65535)
            ),
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, DEFAULT_HOST)): str,
        }
    )


def _try_bind(host: str, port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))


async def _validate(
    hass: HomeAssistant, user_input: dict[str, Any], *, check_port: bool
) -> dict[str, str]:
    errors: dict[str, str] = {}
    allowed = str(user_input.get(CONF_ALLOWED_CLIENT, "") or "").strip()
    if allowed:
        try:
            ipaddress.ip_network(allowed, strict=False)
        except ValueError:
            errors[CONF_ALLOWED_CLIENT] = "invalid_client"
    host = str(user_input.get(CONF_HOST, "")).strip()
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        errors[CONF_HOST] = "invalid_host"
    if not errors and check_port:
        try:
            await hass.async_add_executor_job(_try_bind, host, int(user_input[CONF_PORT]))
        except OSError:
            errors[CONF_PORT] = "port_in_use"
    return errors


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        CONF_ALLOWED_CLIENT: str(user_input.get(CONF_ALLOWED_CLIENT, "") or "").strip(),
        CONF_PORT: int(user_input[CONF_PORT]),
        CONF_HOST: str(user_input[CONF_HOST]).strip(),
    }


def _placeholders(server_ip: str | None, port: int) -> dict[str, str]:
    try:
        server = provision.server_url(server_ip) if server_ip else UNKNOWN
    except ValueError:
        server = UNKNOWN
    return {
        "server": server,
        "server_ip": server_ip or UNKNOWN,
        "port": str(port),
    }


class Nctr60WifiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Start listening first; the controller is provisioned afterwards from a PC."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        lan_ip, lan = await async_lan(self.hass)
        if user_input is not None:
            errors = await _validate(self.hass, user_input, check_port=True)
            if not errors:
                return self.async_create_entry(title="NCTR-60WIFI", data=_clean(user_input))
        host = str((user_input or {}).get(CONF_HOST, DEFAULT_HOST)).strip() or DEFAULT_HOST
        port = int((user_input or {}).get(CONF_PORT, DEFAULT_PORT))
        return self.async_show_form(
            step_id="user",
            data_schema=_settings_schema(user_input or {}, lan),
            errors=errors,
            description_placeholders=_placeholders(advertised_ip(host, lan_ip), port),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> Nctr60WifiOptionsFlow:
        return Nctr60WifiOptionsFlow()


class Nctr60WifiOptionsFlow(OptionsFlow):
    """Change server settings (allowed client, port, listen address)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        current = {**self.config_entry.data, **self.config_entry.options}
        errors: dict[str, str] = {}
        if user_input is not None:
            moved = (
                str(user_input[CONF_HOST]).strip(),
                int(user_input[CONF_PORT]),
            ) != (current.get(CONF_HOST), current.get(CONF_PORT))
            errors = await _validate(self.hass, user_input, check_port=moved)
            if not errors:
                return self.async_create_entry(data=_clean(user_input))
        _, lan = await async_lan(self.hass)
        return self.async_show_form(
            step_id="init",
            data_schema=_settings_schema(user_input or current, lan),
            errors=errors,
        )

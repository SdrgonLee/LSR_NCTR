"""Read-only V4 integration on a real Home Assistant core."""

from __future__ import annotations

import asyncio
import contextlib
import socket

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations

from custom_components.nctr60wifi import addressing, config_flow
from custom_components.nctr60wifi import messages as m
from custom_components.nctr60wifi.const import CONF_ALLOWED_CLIENT, DOMAIN
from custom_components.nctr60wifi.diagnostics import async_get_config_entry_diagnostics
from custom_components.nctr60wifi.protocol import Frame, FrameDecoder, pack_frame

LAN = ("192.168.0.10", "192.168.0.0/24")


@pytest.fixture(autouse=True)
def fixed_lan(monkeypatch: pytest.MonkeyPatch) -> None:
    async def lan(hass: HomeAssistant) -> tuple[str, str]:
        return LAN

    monkeypatch.setattr(addressing, "async_lan", lan)
    monkeypatch.setattr(config_flow, "async_lan", lan)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def make_state_body() -> bytes:
    body = bytearray(103)
    body[0] = 0x81  # room heating + powered on
    body[10] = 43
    body[14] = 50
    body[16] = 23
    body[32] = 22
    body[48] = 50
    body[49] = 40
    return bytes(body)


async def start_flow(hass: HomeAssistant, **overrides: object) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    data = {CONF_ALLOWED_CLIENT: "127.0.0.1", CONF_PORT: free_port(), CONF_HOST: "127.0.0.1"}
    data.update(overrides)
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)  # type: ignore[return-value]


async def set_up(hass: HomeAssistant):
    result = await start_flow(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED
    hub = entry.runtime_data
    reader, writer = await asyncio.open_connection("127.0.0.1", hub.bound_port)
    return entry, hub, reader, writer


def entity_id_for(hass: HomeAssistant, entry, platform: str, key: str) -> str | None:
    registry = er.async_get(hass)
    for entity in registry.entities.values():
        if (
            entity.platform == DOMAIN
            and entity.config_entry_id == entry.entry_id
            and entity.domain == platform
            and entity.unique_id == f"{entry.entry_id}_{key}"
        ):
            return entity.entity_id
    return None


async def send_expect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, frame: bytes, expected: bytes) -> bytes:
    writer.write(frame)
    await writer.drain()
    reply = await asyncio.wait_for(reader.readexactly(len(expected)), 1.0)
    assert reply == expected
    return reply


async def read_frame(reader: asyncio.StreamReader) -> Frame:
    header = await asyncio.wait_for(reader.readexactly(4), 2.0)
    length = int.from_bytes(header[2:4], "big")
    rest = await asyncio.wait_for(reader.readexactly(length), 2.0)
    frames = list(FrameDecoder().feed(header + rest))
    if len(frames) != 1:
        raise AssertionError(f"expected one frame, got {frames!r}")
    return frames[0]


async def handshake(hass: HomeAssistant, entry, reader, writer) -> str:
    """001 identity ACK + 01FF state report; returns the climate entity_id."""
    await send_expect(
        reader,
        writer,
        pack_frame(0x0001, b"\xaa\x01", bytes.fromhex("31010201aabbccdd")),
        pack_frame(0x0001, b"\xaa\x01"),
    )
    await send_expect(
        reader,
        writer,
        pack_frame(0x01FF, b"\xaa\x02", make_state_body()),
        pack_frame(0x01FF, b"\xaa\x02"),
    )
    await hass.async_block_till_done()
    climate_id = entity_id_for(hass, entry, "climate", "boiler")
    assert climate_id is not None
    return climate_id


async def run_control(
    hass: HomeAssistant,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    coro,
    *,
    mid: int,
    body: bytes,
    mode_report: tuple[int, bytes, bytes] | None = None,
) -> None:
    task = asyncio.create_task(coro)
    frame = await read_frame(reader)
    assert (frame.mid, frame.body) == (mid, body)
    if mode_report is not None:
        report_mid, report_token, report_body = mode_report
        writer.write(pack_frame(report_mid, report_token, report_body))
        await writer.drain()
        ack = await read_frame(reader)
        assert (ack.mid, ack.token) == (report_mid, report_token)
        assert ack.is_ack
    else:
        writer.write(pack_frame(frame.mid, frame.token))
        await writer.drain()
    await asyncio.wait_for(task, 2.0)
    await hass.async_block_till_done()


async def test_flow_validates_input(hass: HomeAssistant) -> None:
    result = await start_flow(hass, **{CONF_ALLOWED_CLIENT: "nope", CONF_HOST: "x"})
    assert result["errors"] == {CONF_ALLOWED_CLIENT: "invalid_client", CONF_HOST: "invalid_host"}
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        result = await start_flow(hass, **{CONF_PORT: busy.getsockname()[1]})
    assert result["errors"] == {CONF_PORT: "port_in_use"}


async def test_form_suggests_lan_and_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["description_placeholders"]["server"] == "http://nas.192.168.0.10.nip.io"
    assert result["description_placeholders"]["port"] == "20000"
    field = next(k for k in result["data_schema"].schema if k == CONF_ALLOWED_CLIENT)
    assert field.description == {"suggested_value": LAN[1]}

    # The allow-list is optional; leaving it out accepts any client.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: free_port(), CONF_HOST: "127.0.0.1"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ALLOWED_CLIENT] == ""
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hub = entry.runtime_data
    assert hub.allowed is None
    assert hub.provision_target()["server_url"] == "http://nas.127.0.0.1.nip.io"
    connection_id = entity_id_for(hass, entry, "binary_sensor", "connection")
    assert connection_id is not None
    attributes = hass.states.get(connection_id).attributes
    assert attributes["provision_server"] == "http://nas.127.0.0.1.nip.io"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", hub.port)


async def test_entities_follow_controller_and_no_commands_are_sent(hass: HomeAssistant) -> None:
    entry, hub, reader, writer = await set_up(hass)
    try:
        assert hass.states.get(entity_id_for(hass, entry, "sensor", "room_current")).state == STATE_UNAVAILABLE
        assert hass.states.get(entity_id_for(hass, entry, "binary_sensor", "connection")).state == "off"

        # 0001 identity -> empty ACK (NCTR-60WIFI candidate profile)
        token1 = b"\xaa\x01"
        await send_expect(
            reader,
            writer,
            pack_frame(0x0001, token1, bytes.fromhex("31010201aabbccdd")),
            pack_frame(0x0001, token1),
        )

        # 0003 -> time reply: declared length 11 with 8-byte body (14 bytes total)
        token2 = b"\xaa\x02"
        writer.write(pack_frame(0x0003, token2))
        await writer.drain()
        reply = await asyncio.wait_for(reader.readexactly(14), 1.0)
        assert reply[:6] == bytes.fromhex("0003000b") + token2
        assert len(reply) == 14

        # 01FF state report -> ACK, state parsed with NCTR-60WIFI offsets
        token3 = b"\xaa\x03"
        await send_expect(
            reader,
            writer,
            pack_frame(0x01FF, token3, make_state_body()),
            pack_frame(0x01FF, token3),
        )
        await hass.async_block_till_done()

        expected_states = {
            "room_current": "23",
            "room_target": "22",
            "ondol_target": "50",
            "hot_water_target": "40",
            "heating_water_current": "43",
            "mode": "room",
        }
        for key, expected in expected_states.items():
            entity_id = entity_id_for(hass, entry, "sensor", key)
            assert entity_id is not None, key
            assert hass.states.get(entity_id).state == expected, key
        assert hass.states.get(entity_id_for(hass, entry, "binary_sensor", "connection")).state == "on"
        last_report = hass.states.get(entity_id_for(hass, entry, "sensor", "last_report"))
        assert last_report.state not in (STATE_UNAVAILABLE, "unknown")
        # status_flags is disabled by default in the entity registry.
        flags_registry = er.async_get(hass).async_get(
            entity_id_for(hass, entry, "sensor", "status_flags")
        )
        assert flags_registry is not None
        assert flags_registry.disabled_by is not None

        # 0104 ondol event -> ACK -> mode becomes ondol
        token4 = b"\xaa\x04"
        await send_expect(
            reader,
            writer,
            pack_frame(0x0104, token4, bytes.fromhex("00002b003200")),
            pack_frame(0x0104, token4),
        )
        await hass.async_block_till_done()
        assert hass.states.get(entity_id_for(hass, entry, "sensor", "mode")).state == "ondol"
        assert hass.states.get(entity_id_for(hass, entry, "sensor", "ondol_target")).state == "50"

        # 0101 power off event -> ACK -> mode sensor shows off, ready stays true (state still fresh)
        token5 = b"\xaa\x05"
        await send_expect(
            reader,
            writer,
            pack_frame(0x0101, token5, bytes.fromhex("010000000002")),
            pack_frame(0x0101, token5),
        )
        await hass.async_block_till_done()
        assert hass.states.get(entity_id_for(hass, entry, "sensor", "mode")).state == "off"
        assert hub.state.power_on is False

        # Read-only: nothing else is sent to the controller.
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(reader.read(1), timeout=0.25)
        assert hub.stats.identity_acks == 1
        assert hub.stats.keepalive_replies == 1
        assert hub.stats.acks_sent == 4  # identity, state, 0104, 0101
        assert hub.stats.unknown_events == {}

        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
        assert diagnostics["hub"]["ready"] is True
        assert diagnostics["hub"]["stats"]["identity_acks"] == 1
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def test_v5_control_entities_and_commands(hass: HomeAssistant) -> None:
    entry, hub, reader, writer = await set_up(hass)
    try:
        climate_id = await handshake(hass, entry, reader, writer)
        climate = hass.states.get(climate_id)
        assert climate.state == "heat"
        assert climate.attributes["current_temperature"] == 23
        assert climate.attributes["temperature"] == 22
        assert climate.attributes["preset_mode"] == "room"
        assert climate.attributes["min_temp"] == 10
        assert climate.attributes["max_temp"] == 45
        assert len(climate.attributes["fan_modes"]) == 24
        assert len(climate.attributes["swing_modes"]) == 81

        number_id = entity_id_for(hass, entry, "number", "hot_water_target")
        select_id = entity_id_for(hass, entry, "select", "operating_mode")
        switch_id = entity_id_for(hass, entry, "switch", "power")
        assert number_id is not None and select_id is not None and switch_id is not None
        assert hass.states.get(number_id).state == "40"
        heating_number_id = entity_id_for(hass, entry, "number", "heating_water_target")
        assert heating_number_id is not None
        assert hass.states.get(heating_number_id).state == "50"
        assert hass.states.get(select_id).state == "room"
        assert hass.states.get(switch_id).state == "on"
        assert hass.services.has_service(DOMAIN, "set_reservation")
        assert hass.services.has_service(DOMAIN, "set_schedule")

        # climate.set_temperature (room mode) -> 0102 room target
        await run_control(
            hass,
            reader,
            writer,
            hass.services.async_call(
                "climate",
                "set_temperature",
                {"entity_id": climate_id, "temperature": 25},
                blocking=True,
            ),
            mid=0x0102,
            body=bytes.fromhex("010000001900"),
        )
        assert hass.states.get(climate_id).attributes["temperature"] == 25

        # number.set_value(hot water) -> 0115
        await run_control(
            hass,
            reader,
            writer,
            hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": number_id, "value": 45},
                blocking=True,
            ),
            mid=0x0115,
            body=bytes.fromhex("000000002d00"),
        )
        assert hass.states.get(number_id).state == "45"

        # number.set_value(heating water) -> 0103
        await run_control(
            hass,
            reader,
            writer,
            hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": heating_number_id, "value": 55},
                blocking=True,
            ),
            mid=0x0103,
            body=bytes.fromhex("000000003700"),
        )
        assert hass.states.get(heating_number_id).state == "55"

        # select operating_mode -> away (0106 command body differs from report)
        await run_control(
            hass,
            reader,
            writer,
            hass.services.async_call(
                "select",
                "select_option",
                {"entity_id": select_id, "option": "away"},
                blocking=True,
            ),
            mid=0x0106,
            body=bytes.fromhex("010200000000"),
        )
        assert hass.states.get(select_id).state == "away"
        assert hass.states.get(climate_id).attributes["preset_mode"] == "away"

        # switch.turn_off -> 0101 ... 02 ACK
        await run_control(
            hass,
            reader,
            writer,
            hass.services.async_call(
                "switch", "turn_off", {"entity_id": switch_id}, blocking=True
            ),
            mid=0x0101,
            body=bytes.fromhex("010000000002"),
        )
        assert hass.states.get(switch_id).state == "off"
        assert hass.states.get(climate_id).state == "off"

        # switch.turn_on -> 0101 ... 01 answered by a mode report instead of ACK
        await run_control(
            hass,
            reader,
            writer,
            hass.services.async_call(
                "switch", "turn_on", {"entity_id": switch_id}, blocking=True
            ),
            mid=0x0101,
            body=bytes.fromhex("010000000001"),
            mode_report=(0x0102, b"\xbb\x01", bytes.fromhex("010117001900")),
        )
        assert hass.states.get(climate_id).state == "heat"
        assert hass.states.get(climate_id).attributes["preset_mode"] == "room"
        assert hass.states.get(climate_id).attributes["temperature"] == 25

        # Entity service set_reservation -> 0108
        await run_control(
            hass,
            reader,
            writer,
            hass.services.async_call(
                DOMAIN,
                "set_reservation",
                {
                    "entity_id": climate_id,
                    "stop_hours": 3,
                    "run_minutes": 15,
                },
                blocking=True,
            ),
            mid=0x0108,
            body=bytes.fromhex("01000000030f"),
        )
        assert hass.states.get(climate_id).attributes["preset_mode"] == "reservation"

        # Entity service set_schedule -> 0107 (49-byte body: mask 01 + 48 slots)
        schedule_text = "00:00-09:00,18:00-24:00"
        await run_control(
            hass,
            reader,
            writer,
            hass.services.async_call(
                DOMAIN,
                "set_schedule",
                {"entity_id": climate_id, "schedule": schedule_text},
                blocking=True,
            ),
            mid=0x0107,
            body=m.schedule_body(m.parse_schedule(schedule_text)),
        )
        assert hass.states.get(climate_id).attributes["schedule"] == schedule_text

        # "off" clears all 48 slots (0107) and then returns to indoor heating (0102).
        task = asyncio.create_task(
            hass.services.async_call(
                DOMAIN,
                "set_schedule",
                {"entity_id": climate_id, "schedule": "off"},
                blocking=True,
            )
        )
        clear = await read_frame(reader)
        assert (clear.mid, clear.body) == (0x0107, b"\x01" + bytes(48))
        writer.write(pack_frame(clear.mid, clear.token))
        await writer.drain()
        restore = await read_frame(reader)
        assert (restore.mid, restore.body) == (0x0102, bytes.fromhex("010000001900"))
        writer.write(pack_frame(restore.mid, restore.token))
        await writer.drain()
        await asyncio.wait_for(task, 2.0)
        await hass.async_block_till_done()
        assert hass.states.get(climate_id).attributes["schedule"] == "off"
        assert hass.states.get(climate_id).attributes["preset_mode"] == "room"

        # Responses sent to the controller are only ACKs; no extra frames.
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(reader.read(1), timeout=0.25)
        assert hub.stats.identity_acks == 1
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def test_korean_translation_labels(hass: HomeAssistant) -> None:
    translations = await async_get_translations(hass, "ko", "entity", {DOMAIN})
    prefix = f"component.{DOMAIN}.entity.climate.boiler"
    assert translations[f"{prefix}.state.heat"] == "켜짐"
    assert translations[f"{prefix}.state.off"] == "꺼짐"
    assert translations[f"{prefix}.state_attributes.preset_mode.state.room"] == "실내난방"


async def test_options_settings_reload_hub(hass: HomeAssistant) -> None:
    entry, hub, _reader, writer = await set_up(hass)
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_ALLOWED_CLIENT: "10.0.0.0/8", CONF_PORT: hub.port, CONF_HOST: "127.0.0.1"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert str(entry.runtime_data.allowed) == "10.0.0.0/8"
    assert entry.runtime_data is not hub

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import unittest
from datetime import datetime

from custom_components.nctr60wifi.hub import NctrHub
from custom_components.nctr60wifi.protocol import pack_frame, pack_time_reply

FIXED_NOW = datetime(2026, 12, 31, 10, 37, 29, 674000)


def make_state_body() -> bytes:
    body = bytearray(103)
    body[0] = 0x81  # room heating + powered on
    body[10] = 43  # heating water current
    body[14] = 50  # ondol target
    body[16] = 23  # room current
    body[32] = 22  # room target
    body[49] = 40  # hot water target (NCTR-60WIFI)
    body[62] = 0
    return bytes(body)


class HubTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_flow_ack_time_reply_state_and_events(self) -> None:
        hub = NctrHub(
            "127.0.0.1",
            0,
            "127.0.0.0/8",
            now=lambda: FIXED_NOW,
            advertised_ip="192.168.0.10",
        )
        await hub.async_start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", hub.bound_port)
            self.assertTrue(hub.connected)
            self.assertFalse(hub.ready)

            # 0001 identity -> empty ACK for NCTR-60WIFI
            token1 = b"\x10\x01"
            writer.write(pack_frame(0x0001, token1, bytes(range(8))))
            await writer.drain()
            self.assertEqual(await asyncio.wait_for(reader.readexactly(6), 1.0), pack_frame(0x0001, token1))
            self.assertTrue(hub.connected)
            self.assertFalse(hub.ready)

            # 0003 empty body -> manufacturer-style time reply (declared 11)
            token2 = b"\x10\x02"
            writer.write(pack_frame(0x0003, token2))
            await writer.drain()
            reply = await asyncio.wait_for(reader.readexactly(14), 1.0)
            self.assertEqual(reply, pack_time_reply(0x0003, token2, FIXED_NOW))
            self.assertEqual(hub.stats.keepalive_replies, 1)

            # 01FF state report -> ACK + parsed state with candidate offsets
            token3 = b"\x10\x03"
            writer.write(pack_frame(0x01FF, token3, make_state_body()))
            await writer.drain()
            self.assertEqual(await asyncio.wait_for(reader.readexactly(6), 1.0), pack_frame(0x01FF, token3))
            self.assertTrue(hub.ready)
            self.assertEqual(hub.stats.state_reports, 1)
            self.assertEqual(hub.state.flags, 0x81)
            self.assertEqual(hub.state.mode, "room")
            self.assertIs(hub.state.power_on, True)
            self.assertEqual(hub.state.room_current, 23)
            self.assertEqual(hub.state.room_target, 22)
            self.assertEqual(hub.state.ondol_target, 50)
            self.assertEqual(hub.state.hot_water_target, 40)
            self.assertEqual(hub.state.heating_water_current, 43)
            self.assertEqual(hub.state.last_report, FIXED_NOW)

            # Panel events: 0102 room, 0104 ondol, 0106 away, 0101 OFF
            events = [
                (0x0102, b"\x11\x02", bytes.fromhex("010117001600")),
                (0x0104, b"\x11\x04", bytes.fromhex("00002b003200")),
                (0x0106, b"\x11\x06", bytes.fromhex("010100000000")),
                (0x0101, b"\x11\x01", bytes.fromhex("010000000002")),
            ]
            for mid, token, body in events:
                writer.write(pack_frame(mid, token, body))
                await writer.drain()
                ack = await asyncio.wait_for(reader.readexactly(6), 1.0)
                self.assertEqual(ack, pack_frame(mid, token))

            self.assertEqual(hub.state.mode, "away")
            self.assertIs(hub.state.power_on, False)
            self.assertEqual(hub.stats.acks_sent, 6)  # identity, state, 4 events

            # An unknown event in the event range is still acknowledged and counted.
            token_u = b"\x11\x13"
            writer.write(pack_frame(0x0113, token_u, bytes.fromhex("000000003c00")))
            await writer.drain()
            self.assertEqual(await asyncio.wait_for(reader.readexactly(6), 1.0), pack_frame(0x0113, token_u))
            self.assertEqual(hub.stats.unknown_events.get("0113/6"), 1)

            # A state report with an unexpected length is acknowledged but not parsed.
            token_bad = b"\x11\xff"
            writer.write(pack_frame(0x01FF, token_bad, b"\x00" * 102))
            await writer.drain()
            self.assertEqual(await asyncio.wait_for(reader.readexactly(6), 1.0), pack_frame(0x01FF, token_bad))
            self.assertEqual(hub.stats.unknown_events.get("01FF/102"), 1)
            self.assertEqual(hub.stats.state_reports, 1)

            # No unsolicited bytes: the read-only hub only sends replies.
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(reader.read(1), timeout=0.2)

            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            await asyncio.sleep(0.05)
        finally:
            await hub.async_stop()

        target = hub.provision_target()
        self.assertEqual(target["server_url"], "http://nas.192.168.0.10.nip.io")
        self.assertEqual(target["port"], hub.port)
        diagnostics = hub.diagnostics()
        self.assertEqual(diagnostics["stats"]["state_reports"], 1)

    async def test_pair_code_request_is_not_answered(self) -> None:
        hub = NctrHub(
            "127.0.0.1", 0, "127.0.0.0/8", now=lambda: FIXED_NOW, advertised_ip="192.168.0.10"
        )
        await hub.async_start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", hub.bound_port)
            writer.write(pack_frame(0x0002, b"\x22\x02"))
            await writer.drain()
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(reader.read(1), timeout=0.25)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            await asyncio.sleep(0.05)
        finally:
            await hub.async_stop()
        self.assertEqual(hub.stats.acks_sent, 0)

    async def test_new_connection_replaces_old_one(self) -> None:
        hub = NctrHub(
            "127.0.0.1", 0, "127.0.0.0/8", now=lambda: FIXED_NOW, advertised_ip="192.168.0.10"
        )
        await hub.async_start()
        try:
            reader1, writer1 = await asyncio.open_connection("127.0.0.1", hub.bound_port)
            writer1.write(pack_frame(0x0001, b"\x01\x01", bytes(range(8))))
            await writer1.drain()
            await asyncio.wait_for(reader1.readexactly(6), 1.0)

            reader2, writer2 = await asyncio.open_connection("127.0.0.1", hub.bound_port)
            try:
                first = await asyncio.wait_for(reader1.read(1), timeout=1.0)
            except (ConnectionError, OSError):
                first = b""
            self.assertEqual(first, b"")

            writer2.write(pack_frame(0x0001, b"\x02\x02", bytes(range(8))))
            await writer2.drain()
            self.assertEqual(
                await asyncio.wait_for(reader2.readexactly(6), 1.0), pack_frame(0x0001, b"\x02\x02")
            )
            writer1.close()
            writer2.close()
            with contextlib.suppress(Exception):
                await writer1.wait_closed()
            with contextlib.suppress(Exception):
                await writer2.wait_closed()
            await asyncio.sleep(0.05)
        finally:
            await hub.async_stop()
        self.assertEqual(hub.stats.connections, 2)

    async def test_disallowed_client_is_rejected(self) -> None:
        hub = NctrHub(
            "127.0.0.1",
            0,
            str(ipaddress.ip_network("10.0.0.0/8")),
            now=lambda: FIXED_NOW,
        )
        await hub.async_start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", hub.bound_port)
            self.assertEqual(await asyncio.wait_for(reader.read(1), timeout=1.0), b"")
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            await asyncio.sleep(0.05)
        finally:
            await hub.async_stop()
        self.assertEqual(hub.stats.rejected, 1)
        self.assertEqual(hub.stats.connections, 0)


if __name__ == "__main__":
    unittest.main()

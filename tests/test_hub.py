from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import unittest
from datetime import datetime
from unittest.mock import patch

from custom_components.nctr60wifi import hub as hub_module
from custom_components.nctr60wifi import messages as m
from custom_components.nctr60wifi.hub import (
    CommandTimeoutError,
    NctrHub,
    NotReadyError,
    ReservationUnknownError,
    ScheduleClearIncompleteError,
)
from custom_components.nctr60wifi.protocol import (
    Frame,
    FrameDecoder,
    pack_frame,
    pack_time_reply,
)

FIXED_NOW = datetime(2026, 12, 31, 10, 37, 29, 674000)


async def read_frame(reader: asyncio.StreamReader) -> Frame:
    header = await asyncio.wait_for(reader.readexactly(4), 1.0)
    length = int.from_bytes(header[2:4], "big")
    rest = await asyncio.wait_for(reader.readexactly(length), 1.0)
    frames = list(FrameDecoder().feed(header + rest))
    if len(frames) != 1:
        raise AssertionError(f"expected one frame, got {frames!r}")
    return frames[0]


def make_state_body() -> bytes:
    body = bytearray(103)
    body[0] = 0x81  # room heating + powered on
    body[10] = 43  # heating water current
    body[14] = 50  # ondol target
    body[16] = 23  # room current
    body[32] = 22  # room target
    body[48] = 50  # heating water target candidate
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
            self.assertEqual(hub.state.heating_water_target, 50)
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


class CommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.hub = NctrHub(
            "127.0.0.1",
            0,
            "127.0.0.0/8",
            now=lambda: FIXED_NOW,
            advertised_ip="192.168.0.10",
        )
        await self.hub.async_start()
        self.reader, self.writer = await asyncio.open_connection("127.0.0.1", self.hub.bound_port)
        self.writer.write(pack_frame(0x0001, b"\x01\x01", bytes(range(8))))
        await self.writer.drain()
        await asyncio.wait_for(self.reader.readexactly(6), 1.0)
        self.writer.write(pack_frame(0x01FF, b"\x01\x02", make_state_body()))
        await self.writer.drain()
        await asyncio.wait_for(self.reader.readexactly(6), 1.0)
        self.assertTrue(self.hub.ready)

    async def asyncTearDown(self) -> None:
        self.writer.close()
        with contextlib.suppress(Exception):
            await self.writer.wait_closed()
        await asyncio.sleep(0.05)
        await self.hub.async_stop()

    async def run_command(
        self,
        command,
        *,
        mid: int,
        body: bytes,
        mode_report: tuple[int, bytes, bytes] | None = None,
    ) -> None:
        task = asyncio.create_task(command)
        frame = await read_frame(self.reader)
        self.assertEqual((frame.mid, frame.body), (mid, body))
        if mode_report is not None:
            report_mid, report_token, report_body = mode_report
            self.writer.write(pack_frame(report_mid, report_token, report_body))
            await self.writer.drain()
            ack = await read_frame(self.reader)
            self.assertEqual((ack.mid, ack.token), (report_mid, report_token))
            self.assertTrue(ack.is_ack)
        else:
            self.writer.write(pack_frame(frame.mid, frame.token))
            await self.writer.drain()
        await asyncio.wait_for(task, 1.0)

    async def test_room_target_selects_room_heating(self) -> None:
        await self.run_command(
            self.hub.async_set_room_target(25), mid=0x0102, body=bytes.fromhex("010000001900")
        )
        self.assertEqual(self.hub.state.room_target, 25)
        self.assertEqual(self.hub.state.mode, "room")
        self.assertIsNone(self.hub.state.overlay)
        self.assertIs(self.hub.state.power_on, True)

    async def test_power_off_ack_and_power_on_mode_report(self) -> None:
        await self.run_command(
            self.hub.async_set_power(False), mid=0x0101, body=bytes.fromhex("010000000002")
        )
        self.assertIs(self.hub.state.power_on, False)

        await self.run_command(
            self.hub.async_set_power(True),
            mid=0x0101,
            body=bytes.fromhex("010000000001"),
            mode_report=(0x0102, b"\x77\x01", bytes.fromhex("010117001600")),
        )
        self.assertIs(self.hub.state.power_on, True)
        self.assertEqual(self.hub.state.mode, "room")
        self.assertEqual(self.hub.state.room_current, 23)
        self.assertEqual(self.hub.state.room_target, 22)

    async def test_ondol_and_room_presets(self) -> None:
        await self.run_command(
            self.hub.async_select_preset("ondol"),
            mid=0x0104,
            body=bytes.fromhex("000000003200"),  # 50 preserved from state
        )
        self.assertEqual(self.hub.state.mode, "ondol")
        self.assertIs(self.hub.state.power_on, True)

        await self.run_command(
            self.hub.async_set_ondol_target(55),
            mid=0x0104,
            body=bytes.fromhex("000000003700"),
        )
        self.assertEqual(self.hub.state.ondol_target, 55)
        self.assertEqual(self.hub.state.mode, "ondol")

        await self.run_command(
            self.hub.async_select_preset("room"),
            mid=0x0102,
            body=bytes.fromhex("010000001600"),  # room target 22
        )
        self.assertEqual(self.hub.state.mode, "room")
        with self.assertRaises(ValueError):
            await self.hub.async_select_preset("saving")

    async def test_hot_water_bath_away_and_hot_water_only(self) -> None:
        await self.run_command(
            self.hub.async_set_hot_water_target(45),
            mid=0x0115,
            body=bytes.fromhex("000000002d00"),
        )
        self.assertEqual(self.hub.state.hot_water_target, 45)

        await self.run_command(
            self.hub.async_select_bath(), mid=0x0105, body=bytes.fromhex("000000003c00")
        )
        self.assertEqual(self.hub.state.overlay, "bath")
        self.assertIs(self.hub.state.power_on, True)
        # Observed on NCTR-60WIFI: bath sets the hot water target to 60.
        self.assertEqual(self.hub.state.hot_water_target, 60)

        await self.run_command(
            self.hub.async_select_away(), mid=0x0106, body=bytes.fromhex("010200000000")
        )
        self.assertEqual(self.hub.state.mode, "away")
        self.assertIsNone(self.hub.state.overlay)

        await self.run_command(
            self.hub.async_select_hot_water_only(),
            mid=0x0114,
            body=bytes.fromhex("000000003c00"),  # current hot water target is 60
        )
        self.assertEqual(self.hub.state.overlay, "hot_water_only")
        self.assertIs(self.hub.state.power_on, True)

    async def test_reservation_drafts_and_command(self) -> None:
        await self.hub.async_set_reservation_value(0, 3)
        await self.hub.async_set_reservation_value(1, 15)
        self.assertEqual(self.hub.reservation_value(0), 3)
        self.assertEqual(self.hub.reservation_value(1), 15)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(self.reader.read(1), timeout=0.15)

        await self.run_command(
            self.hub.async_select_preset("reservation"),
            mid=0x0108,
            body=bytes.fromhex("01000000030f"),
        )
        self.assertEqual(self.hub.state.mode, "reservation")
        self.assertEqual(self.hub.state.reservation, (3, 15))

        # In reservation mode, changing one value sends the full pair at once.
        await self.run_command(
            self.hub.async_set_reservation_value(1, 20),
            mid=0x0108,
            body=bytes.fromhex("010000000314"),
        )
        self.assertEqual(self.hub.state.reservation, (3, 20))

    async def test_reservation_unknown_and_restore(self) -> None:
        with self.assertRaises(ReservationUnknownError):
            await self.hub.async_select_reservation()
        self.hub.restore_reservation_value(0, 4)
        self.assertEqual(self.hub.reservation_value(0), 4)
        with self.assertRaises(ValueError):
            await self.hub.async_set_reservation_value(0, 0)
        with self.assertRaises(ValueError):
            await self.hub.async_set_reservation_value(1, 91)

    async def test_bath_event_updates_hot_water_target(self) -> None:
        token = b"\x20\x01"
        self.writer.write(
            pack_frame(0x0105, token, bytes.fromhex("000000003c00"))
        )
        await self.writer.drain()
        ack = await asyncio.wait_for(self.reader.readexactly(6), 1.0)
        self.assertEqual(ack, pack_frame(0x0105, token))
        self.assertEqual(self.hub.state.overlay, "bath")
        self.assertEqual(self.hub.state.hot_water_target, 60)

    async def test_reservation_event_clears_stale_draft(self) -> None:
        await self.hub.async_set_reservation_value(0, 3)
        await self.hub.async_set_reservation_value(1, 15)
        token = b"\x20\x02"
        self.writer.write(
            pack_frame(0x0108, token, bytes.fromhex("010000000514"))
        )
        await self.writer.drain()
        ack = await asyncio.wait_for(self.reader.readexactly(6), 1.0)
        self.assertEqual(ack, pack_frame(0x0108, token))
        self.assertEqual(self.hub.state.reservation, (5, 20))
        self.assertEqual(self.hub.reservation_value(0), 5)
        self.assertEqual(self.hub.reservation_value(1), 20)

    async def test_pending_command_fails_when_connection_replaced(self) -> None:
        task = asyncio.create_task(self.hub.async_set_power(False))
        frame = await read_frame(self.reader)
        self.assertEqual(frame.mid, 0x0101)
        _reader2, writer2 = await asyncio.open_connection(
            "127.0.0.1", self.hub.bound_port
        )
        try:
            with self.assertRaises(NotReadyError):
                await asyncio.wait_for(task, 1.0)
            self.assertIsNone(self.hub._pending)
        finally:
            writer2.close()
            with contextlib.suppress(Exception):
                await writer2.wait_closed()

    async def test_pending_command_fails_on_stop(self) -> None:
        task = asyncio.create_task(self.hub.async_set_power(False))
        frame = await read_frame(self.reader)
        self.assertEqual(frame.mid, 0x0101)
        await self.hub.async_stop()
        with self.assertRaises(NotReadyError):
            await asyncio.wait_for(task, 1.0)
        self.assertIsNone(self.hub._pending)

    async def test_schedule_clear_reports_partial_failure(self) -> None:
        with patch.object(hub_module, "ACK_TIMEOUT", 0.1):
            task = asyncio.create_task(self.hub.async_set_schedule("off"))
            clear = await read_frame(self.reader)
            self.assertEqual(clear.mid, 0x0107)
            self.writer.write(pack_frame(clear.mid, clear.token))
            await self.writer.drain()
            restore = await read_frame(self.reader)
            self.assertEqual(restore.mid, 0x0102)
            with self.assertRaises(ScheduleClearIncompleteError):
                await task
        self.assertEqual(self.hub.state.schedule, "off")
        self.assertIsNone(self.hub._pending)

    async def test_heating_water_target_and_schedule(self) -> None:
        await self.run_command(
            self.hub.async_set_heating_water_target(55),
            mid=0x0103,
            body=bytes.fromhex("000000003700"),
        )
        self.assertEqual(self.hub.state.heating_water_target, 55)

        text = "00:00-09:00,18:00-24:00"
        expected_body = m.schedule_body(m.parse_schedule(text))
        await self.run_command(
            self.hub.async_set_schedule(text), mid=0x0107, body=expected_body
        )
        self.assertEqual(self.hub.state.schedule, text)
        task = asyncio.create_task(self.hub.async_set_schedule("off"))
        clear = await read_frame(self.reader)
        self.assertEqual((clear.mid, clear.body), (0x0107, m.schedule_body((0,) * 48)))
        self.writer.write(pack_frame(clear.mid, clear.token))
        await self.writer.drain()
        restore = await read_frame(self.reader)
        self.assertEqual((restore.mid, restore.body), (0x0102, bytes.fromhex("010000001600")))
        self.writer.write(pack_frame(restore.mid, restore.token))
        await self.writer.drain()
        await asyncio.wait_for(task, 1.0)
        self.assertEqual(self.hub.state.schedule, "off")
        self.assertEqual(self.hub.state.mode, "room")
        with self.assertRaises(ValueError):
            await self.hub.async_set_schedule("")

        # A 49-byte 0107 report from the controller is acknowledged and parsed.
        report_body = m.schedule_body(m.parse_schedule("00:00-01:00"))
        self.writer.write(pack_frame(0x0107, b"\x12\x34", report_body))
        await self.writer.drain()
        ack = await read_frame(self.reader)
        self.assertEqual((ack.mid, ack.token), (0x0107, b"\x12\x34"))
        self.assertTrue(ack.is_ack)
        self.assertEqual(self.hub.state.schedule, "00:00-01:00")

    async def test_not_ready_command_raises(self) -> None:
        await self.hub.async_stop()
        with self.assertRaises(NotReadyError):
            await self.hub.async_set_power(False)
        # Reopen for tearDown symmetry.
        self.hub = NctrHub("127.0.0.1", 0, "127.0.0.0/8", now=lambda: FIXED_NOW)
        await self.hub.async_start()

    async def test_command_timeout_no_retry(self) -> None:
        with patch.object(hub_module, "ACK_TIMEOUT", 0.1):
            task = asyncio.create_task(self.hub.async_set_power(False))
            frame = await read_frame(self.reader)
            self.assertEqual((frame.mid, frame.body), (0x0101, bytes.fromhex("010000000002")))
            with self.assertRaises(CommandTimeoutError):
                await task
        # No automatic retry.
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(self.reader.read(1), timeout=0.2)
        self.assertIs(self.hub.state.power_on, True)


if __name__ == "__main__":
    unittest.main()

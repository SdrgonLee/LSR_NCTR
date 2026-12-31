from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from custom_components.nctr60wifi.profiles import NCTR200_REFERENCE, NCTR60WIFI_CANDIDATE
from custom_components.nctr60wifi.protocol import pack_frame
from custom_components.nctr60wifi.responder import MinimalResponder

FIXED_NOW = datetime(2026, 12, 31, 1, 2, 3, 456000)
TIME_BODY_HEX = "1a0c1f01020301c8"  # 26-12-31 01:02:03.456


def read_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def make_state_body() -> bytes:
    body = bytearray(103)
    body[0] = 0x81
    body[10] = 35
    body[14] = 45
    body[16] = 23
    body[32] = 25
    body[49] = 40
    body[62] = 2
    return bytes(body)


class ResponderTests(unittest.IsolatedAsyncioTestCase):
    async def test_identity_gets_manufacturer_style_time_reply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "respond.jsonl"
            responder = MinimalResponder(
                "127.0.0.1",
                0,
                log,
                NCTR200_REFERENCE,
                now=lambda: FIXED_NOW,
            )
            await responder.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", responder.bound_port)
                writer.write(
                    pack_frame(0x0001, b"\xaa\xbb", bytes.fromhex("31010201aabbccdd"))
                )
                await writer.drain()
                reply = await asyncio.wait_for(reader.readexactly(14), timeout=1.0)
                self.assertEqual(reply.hex(), "0001000baabb" + TIME_BODY_HEX)
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
                await asyncio.sleep(0.05)
            finally:
                await responder.stop()
            records = read_records(log)

        rx = [r for r in records if r["event"] == "rx"]
        tx = [r for r in records if r["event"] == "tx"]
        self.assertEqual(len(rx), 1)
        self.assertEqual(rx[0]["mid"], "0001")
        self.assertEqual(rx[0]["body"], "redacted")
        self.assertNotIn("body_hex", rx[0])
        self.assertNotIn("31010201aabbccdd", json.dumps(records))
        self.assertEqual(len(tx), 1)
        self.assertEqual(tx[0]["kind"], "time_reply")
        self.assertEqual(tx[0]["mid"], "0001")
        self.assertEqual(tx[0]["declared_length"], 11)
        self.assertEqual(tx[0]["body_len"], 8)
        self.assertEqual(tx[0]["token_ref"], rx[0]["token_ref"])
        self.assertEqual(responder.stats.identity_replies, 1)
        self.assertEqual(responder.stats.acks_sent, 0)
        self.assertEqual(responder.stats.novel_events, 0)

    async def test_candidate_identity_is_acked_without_body(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "respond.jsonl"
            responder = MinimalResponder(
                "127.0.0.1", 0, log, NCTR60WIFI_CANDIDATE, now=lambda: FIXED_NOW
            )
            await responder.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", responder.bound_port)
                writer.write(
                    pack_frame(0x0001, b"\xaa\xbb", bytes.fromhex("31010201aabbccdd"))
                )
                await writer.drain()
                reply = await asyncio.wait_for(reader.readexactly(6), timeout=1.0)
                self.assertEqual(reply.hex(), "00010002aabb")
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(reader.read(1), timeout=0.25)
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
                await asyncio.sleep(0.05)
            finally:
                await responder.stop()
            records = read_records(log)

        tx = [r for r in records if r["event"] == "tx"]
        self.assertEqual(len(tx), 1)
        self.assertEqual(tx[0]["kind"], "ack")
        self.assertEqual(tx[0]["declared_length"], 2)
        self.assertEqual(tx[0]["body_len"], 0)
        self.assertEqual(responder.stats.identity_acks, 1)
        self.assertEqual(responder.stats.identity_replies, 0)
        self.assertEqual(responder.stats.acks_sent, 1)

    async def test_time_reply_length_override_is_applied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "respond.jsonl"
            responder = MinimalResponder(
                "127.0.0.1",
                0,
                log,
                NCTR200_REFERENCE,
                now=lambda: FIXED_NOW,
                time_reply_declared_length=10,
            )
            await responder.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", responder.bound_port)
                writer.write(
                    pack_frame(0x0001, b"\xaa\xbb", bytes.fromhex("31010201aabbccdd"))
                )
                await writer.drain()
                reply = await asyncio.wait_for(reader.readexactly(14), timeout=1.0)
                self.assertEqual(reply.hex(), "0001000aaabb" + TIME_BODY_HEX)
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
                await asyncio.sleep(0.05)
            finally:
                await responder.stop()
            records = read_records(log)

        tx = [r for r in records if r["event"] == "tx"]
        self.assertEqual(tx[0]["declared_length"], 10)
        self.assertEqual(responder.time_reply_declared_length, 10)

    async def test_events_are_acked_and_state_is_parsed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "respond.jsonl"
            responder = MinimalResponder(
                "127.0.0.1", 0, log, NCTR60WIFI_CANDIDATE, now=lambda: FIXED_NOW
            )
            await responder.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", responder.bound_port)
                room = pack_frame(0x0102, b"\x01\x01", bytes.fromhex("010114001a00"))
                state = pack_frame(0x01FF, b"\x02\x02", make_state_body())
                # 0113 is an APK-analysis lead for saving mode; not a known NCTR-200 event.
                saving = pack_frame(0x0113, b"\x03\x03", bytes.fromhex("000000003c00"))
                writer.write(room + state + saving)
                await writer.drain()
                acks = await asyncio.wait_for(reader.readexactly(18), timeout=1.0)
                expected = (
                    pack_frame(0x0102, b"\x01\x01")
                    + pack_frame(0x01FF, b"\x02\x02")
                    + pack_frame(0x0113, b"\x03\x03")
                )
                self.assertEqual(acks, expected)
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
                await asyncio.sleep(0.05)
            finally:
                await responder.stop()
            records = read_records(log)

        rx = [r for r in records if r["event"] == "rx"]
        self.assertEqual([r["mid"] for r in rx], ["0102", "01FF", "0113"])
        self.assertEqual(rx[0]["body_hex"], "010114001a00")
        state_record = rx[1]
        self.assertEqual(state_record["body_len"], 103)
        self.assertEqual(state_record["state"]["room_current"], 23)
        self.assertEqual(state_record["state"]["room_target"], 25)
        self.assertEqual(state_record["state"]["hot_water_target"], 40)
        self.assertEqual(state_record["mode"], "room")
        self.assertTrue(state_record["power_on"])
        self.assertEqual(rx[2]["novel"], "unknown_id")
        tx = [r for r in records if r["event"] == "tx"]
        self.assertEqual([r["kind"] for r in tx], ["ack", "ack", "ack"])
        self.assertEqual(responder.stats.acks_sent, 3)
        self.assertEqual(responder.stats.novel_events, 1)

    async def test_keepalive_reply_and_pair_code_left_unanswered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "respond.jsonl"
            responder = MinimalResponder(
                "127.0.0.1", 0, log, NCTR60WIFI_CANDIDATE, now=lambda: FIXED_NOW
            )
            await responder.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", responder.bound_port)
                writer.write(pack_frame(0x0003, b"\x33\x44"))
                await writer.drain()
                reply = await asyncio.wait_for(reader.readexactly(14), timeout=1.0)
                self.assertEqual(reply.hex(), "0003000b3344" + TIME_BODY_HEX)
                writer.write(pack_frame(0x0002, b"\x55\x66"))
                await writer.drain()
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(reader.read(1), timeout=0.25)
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
                await asyncio.sleep(0.05)
            finally:
                await responder.stop()
            records = read_records(log)

        self.assertEqual(responder.stats.keepalive_replies, 1)
        self.assertTrue(any(r["event"] == "pair_code_request" for r in records))
        self.assertFalse(
            any(r["event"] == "tx" and r["kind"] == "ack" for r in records)
        )

    async def test_new_connection_replaces_old_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "respond.jsonl"
            responder = MinimalResponder(
                "127.0.0.1", 0, log, NCTR60WIFI_CANDIDATE, now=lambda: FIXED_NOW
            )
            await responder.start()
            try:
                reader1, writer1 = await asyncio.open_connection("127.0.0.1", responder.bound_port)
                writer1.write(pack_frame(0x0001, b"\x01\x01", bytes(range(8))))
                await writer1.drain()
                ack1 = await asyncio.wait_for(reader1.readexactly(6), timeout=1.0)
                self.assertEqual(ack1.hex(), "000100020101")

                reader2, writer2 = await asyncio.open_connection("127.0.0.1", responder.bound_port)
                try:
                    first = await asyncio.wait_for(reader1.read(1), timeout=1.0)
                except (ConnectionError, OSError):
                    first = b""
                self.assertEqual(first, b"")

                writer2.write(pack_frame(0x0001, b"\x02\x02", bytes(range(8))))
                await writer2.drain()
                ack2 = await asyncio.wait_for(reader2.readexactly(6), timeout=1.0)
                self.assertEqual(ack2.hex(), "000100020202")

                writer1.close()
                writer2.close()
                with contextlib.suppress(Exception):
                    await writer1.wait_closed()
                with contextlib.suppress(Exception):
                    await writer2.wait_closed()
                await asyncio.sleep(0.05)
            finally:
                await responder.stop()
            records = read_records(log)

        self.assertEqual(responder.stats.connections, 2)
        self.assertEqual(responder.stats.replaced_connections, 1)
        self.assertEqual(responder.stats.identity_acks, 2)
        self.assertTrue(any(r["event"] == "replace" for r in records))


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from custom_components.nctr60wifi.observer import PassiveObserver
from custom_components.nctr60wifi.profiles import NCTR60WIFI_CANDIDATE
from custom_components.nctr60wifi.protocol import pack_frame


def read_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class ObserverTests(unittest.IsolatedAsyncioTestCase):
    async def test_receive_only_redaction_and_state_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "observe.jsonl"
            observer = PassiveObserver("127.0.0.1", 0, log, NCTR60WIFI_CANDIDATE)
            await observer.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", observer.bound_port)
                identity = pack_frame(0x0001, b"\x11\x22", bytes.fromhex("31010201aabbccdd"))
                state_body = bytearray(103)
                state_body[0] = 0x81
                state_body[16] = 23
                state_body[32] = 25
                state = pack_frame(0x01FF, b"\x11\x23", bytes(state_body))
                writer.write(identity[:5])
                await writer.drain()
                writer.write(identity[5:] + state)
                await writer.drain()

                # Receive-only: the observer must not send a single byte back.
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(reader.read(1), timeout=0.25)

                writer.close()
                await writer.wait_closed()
                await asyncio.sleep(0.05)
            finally:
                await observer.stop()
            records = read_records(log)

        frames = [r for r in records if r["event"] == "frame"]
        self.assertEqual([f["mid"] for f in frames], ["0001", "01FF"])
        self.assertEqual(frames[0]["name"], "identity")
        self.assertEqual(frames[0]["body"], "redacted")
        self.assertNotIn("body_hex", frames[0])
        self.assertEqual(frames[0]["body_len"], 8)
        self.assertNotIn("31010201aabbccdd", json.dumps(records))
        self.assertEqual(frames[0]["token_ref"], "t1")
        self.assertEqual(frames[1]["token_ref"], "t2")
        self.assertEqual(frames[1]["body_len"], 103)
        self.assertEqual(frames[1]["state"]["room_current"], 23)
        self.assertEqual(frames[1]["state"]["room_target"], 25)
        self.assertEqual(frames[1]["mode"], "room")
        self.assertTrue(frames[1]["power_on"])
        self.assertEqual([r["event"] for r in records][-1], "stop")
        self.assertEqual(observer.stats.frames, 2)
        self.assertEqual(observer.stats.connections, 1)

    async def test_disallowed_network_is_rejected_without_frames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "observe.jsonl"
            observer = PassiveObserver(
                "127.0.0.1", 0, log, NCTR60WIFI_CANDIDATE, allow_network="10.0.0.0/8"
            )
            await observer.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", observer.bound_port)
                self.assertEqual(await asyncio.wait_for(reader.read(1), timeout=1.0), b"")
                writer.close()
                await writer.wait_closed()
                await asyncio.sleep(0.05)
            finally:
                await observer.stop()
            records = read_records(log)
        self.assertEqual(observer.stats.rejected, 1)
        self.assertEqual(observer.stats.frames, 0)
        self.assertIn("rejected", [r["event"] for r in records])
        self.assertNotIn("frame", [r["event"] for r in records])

    async def test_partial_frame_at_disconnect_is_logged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "observe.jsonl"
            observer = PassiveObserver("127.0.0.1", 0, log, NCTR60WIFI_CANDIDATE)
            await observer.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", observer.bound_port)
                partial = pack_frame(0x0001, b"\x01\x02", bytes(range(8)))[:9]
                writer.write(partial)
                await writer.drain()
                writer.close()
                await writer.wait_closed()
                await asyncio.sleep(0.05)
            finally:
                await observer.stop()
            records = read_records(log)
        incomplete = [r for r in records if r["event"] == "incomplete_frame"]
        self.assertEqual(len(incomplete), 1)
        self.assertEqual(incomplete[0]["buffered_bytes"], 9)
        self.assertEqual(observer.stats.frames, 0)

    async def test_bad_declared_length_logs_protocol_error_and_closes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "observe.jsonl"
            observer = PassiveObserver("127.0.0.1", 0, log, NCTR60WIFI_CANDIDATE)
            await observer.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", observer.bound_port)
                writer.write(bytes.fromhex("00010001"))
                await writer.drain()
                self.assertEqual(await asyncio.wait_for(reader.read(1), timeout=1.0), b"")
                writer.close()
                try:
                    await writer.wait_closed()
                except (ConnectionError, OSError):
                    pass
                await asyncio.sleep(0.05)
            finally:
                await observer.stop()
            records = read_records(log)
        self.assertEqual(observer.stats.protocol_errors, 1)
        self.assertIn("protocol_error", [r["event"] for r in records])


if __name__ == "__main__":
    unittest.main()

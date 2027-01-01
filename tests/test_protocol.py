from __future__ import annotations

import unittest
from datetime import datetime

from custom_components.nctr60wifi.protocol import (
    Frame,
    FrameDecoder,
    ProtocolError,
    pack_frame,
    pack_time_reply,
    time_reply_body,
)


class FrameEncodingTests(unittest.TestCase):
    def test_ack_has_id_length_2_and_token_only(self) -> None:
        raw = pack_frame(0x01FF, b"\x12\x34")
        self.assertEqual(raw, bytes.fromhex("01ff00021234"))
        frame = Frame(0x01FF, 2, b"\x12\x34", b"")
        self.assertTrue(frame.is_ack)
        self.assertEqual(frame.pack(), raw)

    def test_room_report_roundtrip(self) -> None:
        raw = pack_frame(0x0102, b"\xaa\xbb", bytes.fromhex("010114001a00"))
        self.assertEqual(raw.hex(), "01020008aabb010114001a00")
        frames = list(FrameDecoder().feed(raw))
        self.assertEqual(
            frames,
            [Frame(0x0102, 8, b"\xaa\xbb", bytes.fromhex("010114001a00"))],
        )
        self.assertFalse(frames[0].is_ack)

    def test_invalid_values(self) -> None:
        with self.assertRaises(ValueError):
            pack_frame(-1, b"\x00\x00")
        with self.assertRaises(ValueError):
            pack_frame(0x10000, b"\x00\x00")
        with self.assertRaises(ValueError):
            pack_frame(0x0001, b"\x00")
        with self.assertRaises(ValueError):
            pack_frame(0x0001, b"\x00\x00", b"", declared_length=1)
        with self.assertRaises(ValueError):
            pack_frame(0x0001, b"\x00\x00", b"", declared_length=0x10000)
        with self.assertRaises(TypeError):
            pack_frame(0x0001, b"\x00\x00", "not bytes")  # type: ignore[arg-type]

    def test_time_reply_keeps_declared_length_quirk(self) -> None:
        raw = pack_time_reply(0x0001, b"\x9d\xd5", datetime(2026, 11, 23, 0, 52, 3, 404000))
        self.assertEqual(raw.hex(), "0001000b9dd51a0b170034030194")
        self.assertEqual(len(raw), 14)
        self.assertEqual(int.from_bytes(raw[2:4], "big"), 11)
        # A strict stream decoder expects 4 + declared length = 15 bytes; the
        # off-by-one server direction is intentionally not decoded this way.
        decoder = FrameDecoder()
        self.assertEqual(list(decoder.feed(raw)), [])
        self.assertEqual(decoder.pending, 14)

    def test_time_body(self) -> None:
        self.assertEqual(
            time_reply_body(datetime(2026, 1, 2, 3, 4, 5, 6000)).hex(),
            "1a01020304050006",
        )


class DecoderTests(unittest.TestCase):
    def test_fragmented_and_concatenated_frames(self) -> None:
        first = pack_frame(0x0001, b"\x01\x02", bytes(range(8)))
        second = pack_frame(0x01FF, b"\x03\x04", b"\x05" * 103)
        decoder = FrameDecoder()
        out: list[Frame] = []
        for byte in first[:5]:
            out.extend(decoder.feed(bytes([byte])))
        self.assertEqual(out, [])
        self.assertEqual(decoder.pending, 5)
        out.extend(decoder.feed(first[5:] + second))
        self.assertEqual([frame.mid for frame in out], [0x0001, 0x01FF])
        self.assertEqual(out[0].body, bytes(range(8)))
        self.assertEqual(out[1].body, b"\x05" * 103)
        self.assertEqual(decoder.pending, 0)

    def test_declared_length_below_two_raises(self) -> None:
        decoder = FrameDecoder()
        with self.assertRaises(ProtocolError):
            list(decoder.feed(bytes.fromhex("00010001")))
        self.assertEqual(decoder.pending, 4)


if __name__ == "__main__":
    unittest.main()

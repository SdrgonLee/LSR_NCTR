"""Candidate NCTR wire framing, derived from NCTR-200 observations.

Frame layout (multi-byte integers are big-endian)::

    ID (2) | Length (2) | Token (2) | Body (Length - 2 bytes)

``Length`` counts the Token through the end of Body.  An ACK repeats ID and
Token with Length 2 and an empty body.

Evidence status: this layout is field-verified for NCTR-200 by the
Local_nctr200 research (MIT, blazepsyki).  It is only a hypothesis for
NCTR-60WIFI until the V2/V3 observations in docs/verification-plan.md confirm
it.

Length quirk: the manufacturer's time reply to 0001/0003 declares Length 11
while carrying only 10 bytes after the length field (2-byte Token + 8-byte
time).  ``Frame.declared_length`` and ``pack_frame(..., declared_length=11)``
reproduce that reply exactly.  Incoming device frames decoded from a TCP
stream are expected to follow the declared length strictly; the off-by-one
server frames are not parsed by ``FrameDecoder``.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

MIN_DECLARED_LENGTH = 2
MAX_DECLARED_LENGTH = 0xFFFF
TIME_REPLY_DECLARED_LENGTH = 11


class ProtocolError(ValueError):
    """The byte stream cannot be framed with the candidate wire format."""


@dataclass(frozen=True, slots=True)
class Frame:
    """One decoded frame."""

    mid: int
    declared_length: int
    token: bytes
    body: bytes

    @property
    def is_ack(self) -> bool:
        """True for an empty-body ACK (Length 2, no Body)."""
        return self.declared_length == MIN_DECLARED_LENGTH and not self.body

    def pack(self) -> bytes:
        return pack_frame(self.mid, self.token, self.body, declared_length=self.declared_length)


def pack_frame(
    mid: int,
    token: bytes,
    body: bytes = b"",
    *,
    declared_length: int | None = None,
) -> bytes:
    """Build a frame.  ``declared_length`` overrides the length field for quirks."""
    if not isinstance(mid, int) or not 0 <= mid <= 0xFFFF:
        raise ValueError("message ID must be 0..0xFFFF")
    if not isinstance(token, (bytes, bytearray, memoryview)) or len(token) != 2:
        raise ValueError("token must be exactly 2 bytes")
    if not isinstance(body, (bytes, bytearray, memoryview)):
        raise ValueError("body must be bytes")
    body = bytes(body)
    length = len(body) + 2 if declared_length is None else declared_length
    if not MIN_DECLARED_LENGTH <= length <= MAX_DECLARED_LENGTH:
        raise ValueError(f"declared length must be {MIN_DECLARED_LENGTH}..{MAX_DECLARED_LENGTH}")
    return struct.pack("!HH", mid, length) + bytes(token) + body


class FrameDecoder:
    """Reassemble frames from a TCP byte stream.

    Feed arbitrary chunks; incomplete frames stay buffered until the rest
    arrives.  A declared length below 2 raises ``ProtocolError`` because the
    stream can no longer be trusted.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    @property
    def pending(self) -> int:
        """Number of buffered bytes of an incomplete frame."""
        return len(self._buffer)

    def feed(self, data: bytes) -> Iterator[Frame]:
        self._buffer.extend(data)
        while len(self._buffer) >= 4:
            mid, length = struct.unpack_from("!HH", self._buffer)
            if length < MIN_DECLARED_LENGTH:
                raise ProtocolError(
                    f"declared length {length} is below the minimum {MIN_DECLARED_LENGTH}"
                )
            total = 4 + length
            if len(self._buffer) < total:
                return
            raw = bytes(self._buffer[:total])
            del self._buffer[:total]
            yield Frame(
                mid=mid,
                declared_length=length,
                token=raw[4:6],
                body=raw[6:],
            )


def time_reply_body(moment: datetime) -> bytes:
    """8-byte time body: YY MM DD hh mm ss then milliseconds (2-byte big-endian).

    Example from the NCTR-200 reference capture: 2026-11-23 00:52:03.404 ->
    ``1a0b170034030194``.  The milliseconds interpretation is an NCTR-200
    candidate; the controller's use of the value is not confirmed.
    """
    milliseconds = moment.microsecond // 1000
    return bytes(
        (
            moment.year % 100,
            moment.month,
            moment.day,
            moment.hour,
            moment.minute,
            moment.second,
        )
    ) + milliseconds.to_bytes(2, "big")


def pack_time_reply(mid: int, token: bytes, moment: datetime) -> bytes:
    """Build the manufacturer-style time reply (declared length 11, 8-byte body)."""
    return pack_frame(
        mid,
        token,
        time_reply_body(moment),
        declared_length=TIME_REPLY_DECLARED_LENGTH,
    )

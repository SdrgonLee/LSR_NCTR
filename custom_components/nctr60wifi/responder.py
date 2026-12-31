"""Minimal V3 responder for NCTR controller connections (Gate G2).

Transmits only:

- empty ACK (same ID and Token, Length 2) for device events ``0x0100``..``0x01FE``
  and the ``01FF`` state report;
- ``0001`` identity: profile-driven.  NCTR-200 reference -> time reply
  (Length field 11, Token + 8-byte time body); NCTR-60WIFI candidate -> empty
  ACK (observed in V3, 2026-12-31);
- time reply to empty ``0003`` keepalive.

It never sends ``0101``-``0115`` commands or any other server-to-device
message.  ``0002`` pair-code requests are recorded and not answered.

Logs are JSON Lines with the same redaction as the passive observer:
``0000``/``0001`` bodies are omitted and tokens are replaced by per-connection
pseudonyms.  Everything else (message ID, declared length, body length, body
hex, parsed 01FF fields, novel-event reason) is recorded for analysis.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from . import messages as m
from .observer import REDACTED_MIDS, local_timestamp
from .profiles import ProtocolProfile
from .protocol import Frame, FrameDecoder, ProtocolError, pack_frame, time_reply_body

EVENT_ACK_MIN = 0x0100
EVENT_ACK_MAX = 0x01FE

# NCTR-200 reference body lengths; 01FF comes from the profile.
_KNOWN_BODY_LENGTHS: dict[int, int] = {
    m.MID_BOOTSTRAP: 4,
    m.MID_IDENTITY: 8,
    m.MID_PAIR_CODE: 0,
    m.MID_KEEPALIVE: 0,
    m.MID_POWER: 6,
    m.MID_ROOM: 6,
    m.MID_HEATING_WATER: 6,
    m.MID_ONDOL: 6,
    m.MID_BATH: 6,
    m.MID_AWAY: 6,
    m.MID_SCHEDULE: 49,
    m.MID_RESERVATION: 6,
    m.MID_ROOM_TEMPERATURE: 6,
    m.MID_HOT_WATER_ONLY: 6,
    m.MID_HOT_WATER: 6,
}


def expected_body_length(profile: ProtocolProfile, mid: int) -> int | None:
    """Expected body length from the reference tables, or None for unknown IDs."""
    if mid == m.MID_STATE:
        return profile.state.length
    return _KNOWN_BODY_LENGTHS.get(mid)


@dataclass(slots=True)
class ResponderStats:
    connections: int = 0
    replaced_connections: int = 0
    rejected: int = 0
    frames_rx: int = 0
    acks_sent: int = 0
    identity_acks: int = 0
    identity_replies: int = 0
    keepalive_replies: int = 0
    novel_events: int = 0
    protocol_errors: int = 0


@dataclass(slots=True)
class _Connection:
    conn: int
    peer: str
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    decoder: FrameDecoder = field(default_factory=FrameDecoder)
    tokens: dict[bytes, str] = field(default_factory=dict)
    closed: bool = False

    def token_ref(self, token: bytes) -> str:
        ref = self.tokens.get(token)
        if ref is None:
            ref = f"t{len(self.tokens) + 1}"
            self.tokens[token] = ref
        return ref

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.writer.close()


class MinimalResponder:
    """One active controller session at a time; a new connection replaces the old one."""

    def __init__(
        self,
        host: str,
        port: int,
        log_path: str | Path,
        profile: ProtocolProfile,
        *,
        allow_network: str | None = None,
        echo: Callable[[str], None] | None = None,
        now: Callable[[], datetime] | None = None,
        time_reply_declared_length: int | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.profile = profile
        self._allow = (
            ipaddress.ip_network(allow_network, strict=False) if allow_network else None
        )
        self._now: Callable[[], datetime] = now or datetime.now
        if time_reply_declared_length is not None and not 2 <= time_reply_declared_length <= 0xFFFF:
            raise ValueError("time reply declared length must be 2..65535")
        self.time_reply_declared_length = (
            profile.time_reply_declared_length
            if time_reply_declared_length is None
            else time_reply_declared_length
        )
        self._log_path = Path(log_path)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._stream: TextIO = self._log_path.open("a", encoding="utf-8", buffering=1)
        self._echo = echo
        self._server: asyncio.Server | None = None
        self._current: _Connection | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._next_conn = 0
        self._closed = False
        self.stats = ResponderStats()

    @property
    def bound_port(self) -> int:
        if self._server is None or not self._server.sockets:
            raise RuntimeError("responder is not listening")
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        """Bind and start accepting connections.  Raises OSError when the port is taken."""
        if self._server is not None:
            raise RuntimeError("responder already started")
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        self._write(
            {
                "event": "listen",
                "host": self.host,
                "port": self.bound_port,
                "profile": self.profile.key,
                "evidence": self.profile.evidence,
                "mode": "minimal_responder",
                "time_reply_declared_length": self.time_reply_declared_length,
            }
        )

    async def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._current is not None:
            self._current.close()
        if self._server is not None:
            self._server.close()
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if self._server is not None:
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
        self._write({"event": "stop", **asdict(self.stats)})
        self._stream.close()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peername = writer.get_extra_info("peername")
        peer = str(peername[0]) if peername else "?"
        try:
            allowed = self._allow is None or ipaddress.ip_address(peer) in self._allow
        except ValueError:
            allowed = False
        if not allowed:
            self.stats.rejected += 1
            self._write({"event": "rejected", "peer": peer})
            self._echo_line(f"rejected peer={peer}")
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            return

        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        previous = self._current
        if previous is not None and not previous.closed:
            self.stats.replaced_connections += 1
            self._write({"event": "replace", "old_conn": previous.conn})
            self._echo_line(f"replace old_conn={previous.conn}")
            previous.close()

        self._next_conn += 1
        conn = _Connection(self._next_conn, peer, reader, writer)
        self._current = conn
        self.stats.connections += 1
        self._write({"event": "connect", "conn": conn.conn, "peer": peer})
        self._echo_line(f"connect conn={conn.conn} peer={peer}")
        try:
            while not conn.closed:
                try:
                    data = await reader.read(8192)
                except (ConnectionError, OSError) as err:
                    self._write({"event": "read_error", "conn": conn.conn, "error": str(err)})
                    return
                if not data:
                    if conn.decoder.pending:
                        self._write(
                            {
                                "event": "incomplete_frame",
                                "conn": conn.conn,
                                "buffered_bytes": conn.decoder.pending,
                            }
                        )
                    return
                try:
                    frames = list(conn.decoder.feed(data))
                except ProtocolError as err:
                    self.stats.protocol_errors += 1
                    self._write(
                        {
                            "event": "protocol_error",
                            "conn": conn.conn,
                            "error": str(err),
                            "buffered_bytes": conn.decoder.pending,
                        }
                    )
                    self._echo_line(f"protocol_error conn={conn.conn} {err}")
                    return
                for frame in frames:
                    self._handle_frame(conn, frame)
                    if conn.closed:
                        break
                try:
                    await writer.drain()
                except (ConnectionError, OSError) as err:
                    self._write({"event": "write_error", "conn": conn.conn, "error": str(err)})
                    return
        finally:
            if not conn.closed:
                conn.close()
            self._write({"event": "disconnect", "conn": conn.conn})
            self._echo_line(f"disconnect conn={conn.conn}")
            if self._current is conn:
                self._current = None
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    def _handle_frame(self, conn: _Connection, frame: Frame) -> None:
        self.stats.frames_rx += 1
        mid = frame.mid
        body = frame.body
        record: dict[str, Any] = {
            "ts": local_timestamp(),
            "event": "rx",
            "conn": conn.conn,
            "mid": f"{mid:04X}",
            "name": m.message_name(mid),
            "declared_length": frame.declared_length,
            "body_len": len(body),
            "token_ref": conn.token_ref(frame.token),
        }
        summary = (
            f"rx conn={conn.conn} {mid:04X} {record['name']} "
            f"declared={frame.declared_length} body_len={len(body)}"
        )
        if mid in REDACTED_MIDS:
            record["body"] = "redacted"
        else:
            record["body_hex"] = body.hex()
            if mid == m.MID_STATE:
                report = m.parse_state(self.profile, body)
                if report is not None:
                    record["state"] = asdict(report)
                    record["mode"] = m.mode_of(self.profile, report.flags)
                    record["power_on"] = m.power_of(report.flags)
                    summary += (
                        f" mode={record['mode']} power_on={record['power_on']}"
                        f" room={report.room_current}->{report.room_target}"
                    )

        expected = expected_body_length(self.profile, mid)
        if expected is None:
            novel: str | None = "unknown_id"
        elif len(body) != expected:
            novel = f"unexpected_length:{len(body)}!={expected}"
        else:
            novel = None
        if novel is not None:
            record["novel"] = novel
            self.stats.novel_events += 1
        self._write(record)
        self._echo_line(summary + (f" novel={novel}" if novel else ""))

        if mid == m.MID_IDENTITY:
            if len(body) == self.profile.identity_length:
                if self.profile.identity_reply == "ack":
                    self._send_ack(conn, frame)
                    self.stats.identity_acks += 1
                else:
                    self._send_time_reply(conn, m.MID_IDENTITY, frame.token)
                    self.stats.identity_replies += 1
            else:
                self._echo_line(
                    f"identity length {len(body)} != {self.profile.identity_length}; no reply"
                )
        elif mid == m.MID_KEEPALIVE:
            if not body:
                self._send_time_reply(conn, m.MID_KEEPALIVE, frame.token)
                self.stats.keepalive_replies += 1
        elif EVENT_ACK_MIN <= mid <= EVENT_ACK_MAX or mid == m.MID_STATE:
            self._send_ack(conn, frame)
        elif mid == m.MID_PAIR_CODE:
            self._write({"ts": local_timestamp(), "event": "pair_code_request", "conn": conn.conn})
            self._echo_line(f"pair_code_request conn={conn.conn} (not answered)")

    def _send_ack(self, conn: _Connection, frame: Frame) -> None:
        self._send(conn, frame.mid, frame.token, kind="ack")
        self.stats.acks_sent += 1

    def _send_time_reply(self, conn: _Connection, mid: int, token: bytes) -> None:
        self._send(
            conn,
            mid,
            token,
            time_reply_body(self._now()),
            declared_length=self.time_reply_declared_length,
            kind="time_reply",
        )

    def _send(
        self,
        conn: _Connection,
        mid: int,
        token: bytes,
        body: bytes = b"",
        *,
        declared_length: int | None = None,
        kind: str = "ack",
    ) -> None:
        if conn.closed:
            return
        data = pack_frame(mid, token, body, declared_length=declared_length)
        sent_declared = len(body) + 2 if declared_length is None else declared_length
        record = {
            "ts": local_timestamp(),
            "event": "tx",
            "conn": conn.conn,
            "mid": f"{mid:04X}",
            "name": m.message_name(mid),
            "kind": kind,
            "declared_length": sent_declared,
            "body_len": len(body),
            "token_ref": conn.token_ref(token),
        }
        conn.writer.write(data)
        self._write(record)
        self._echo_line(
            f"tx conn={conn.conn} {mid:04X} {record['name']} kind={kind} "
            f"declared={sent_declared} body_len={len(body)}"
        )

    def _write(self, record: dict[str, Any]) -> None:
        record.setdefault("ts", local_timestamp())
        self._stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._stream.flush()

    def _echo_line(self, line: str) -> None:
        if self._echo is not None:
            self._echo(line)

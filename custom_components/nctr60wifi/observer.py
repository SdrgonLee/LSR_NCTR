"""Receive-only TCP observer for controller -> server frames.

The observer never writes application data to a controller connection: no
ACKs, no identity or keepalive replies.  That makes it safe for the first
field contact; unacknowledged controller events are expected to repeat every
3-5 s on NCTR-200 and are recorded as-is.

Logs are JSON Lines with private values reduced:

- token bytes are replaced by per-connection pseudonyms (``t1``, ``t2``, ...);
- bodies of 0000 (device type prefix) and 0001 (node ID) are not written;
  only their length is recorded.

Everything else (message ID, declared length, body length, body hex and the
parsed 01FF fields when the length matches the profile) is recorded for
protocol analysis.  Capture files are local evidence and must not be published
without review.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from . import messages as m
from .profiles import ProtocolProfile
from .protocol import Frame, FrameDecoder, ProtocolError

REDACTED_MIDS = frozenset({m.MID_BOOTSTRAP, m.MID_IDENTITY})


def local_timestamp() -> str:
    """Local time with UTC offset, millisecond precision (e.g. 2026-12-31T21:00:00.123+09:00)."""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


@dataclass(slots=True)
class ObserverStats:
    connections: int = 0
    frames: int = 0
    rejected: int = 0
    protocol_errors: int = 0


@dataclass(slots=True)
class _ConnectionState:
    conn: int
    peer: str
    tokens: dict[bytes, str] = field(default_factory=dict)

    def token_ref(self, token: bytes) -> str:
        ref = self.tokens.get(token)
        if ref is None:
            ref = f"t{len(self.tokens) + 1}"
            self.tokens[token] = ref
        return ref


class PassiveObserver:
    """TCP listener that logs frames and never sends bytes to a connection."""

    def __init__(
        self,
        host: str,
        port: int,
        log_path: str | Path,
        profile: ProtocolProfile,
        *,
        allow_network: str | None = None,
        echo: Callable[[str], None] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.profile = profile
        self._allow = (
            ipaddress.ip_network(allow_network, strict=False) if allow_network else None
        )
        self._log_path = Path(log_path)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._stream: TextIO = self._log_path.open("a", encoding="utf-8", buffering=1)
        self._echo = echo
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._next_conn = 0
        self._closed = False
        self.stats = ObserverStats()

    @property
    def bound_port(self) -> int:
        if self._server is None or not self._server.sockets:
            raise RuntimeError("observer is not listening")
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        """Bind and start accepting connections.  Raises OSError when the port is taken."""
        if self._server is not None:
            raise RuntimeError("observer already started")
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        self._write(
            {
                "event": "listen",
                "host": self.host,
                "port": self.bound_port,
                "profile": self.profile.key,
                "evidence": self.profile.evidence,
                "mode": "receive_only",
            }
        )

    async def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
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

        self._next_conn += 1
        state = _ConnectionState(self._next_conn, peer)
        self.stats.connections += 1
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        decoder = FrameDecoder()
        self._write({"event": "connect", "conn": state.conn, "peer": peer})
        self._echo_line(f"connect conn={state.conn} peer={peer}")
        try:
            while True:
                try:
                    data = await reader.read(8192)
                except (ConnectionError, OSError) as err:
                    self._write({"event": "read_error", "conn": state.conn, "error": str(err)})
                    return
                if not data:
                    if decoder.pending:
                        self._write(
                            {
                                "event": "incomplete_frame",
                                "conn": state.conn,
                                "buffered_bytes": decoder.pending,
                            }
                        )
                    return
                try:
                    frames = list(decoder.feed(data))
                except ProtocolError as err:
                    self.stats.protocol_errors += 1
                    self._write(
                        {
                            "event": "protocol_error",
                            "conn": state.conn,
                            "error": str(err),
                            "buffered_bytes": decoder.pending,
                        }
                    )
                    self._echo_line(f"protocol_error conn={state.conn} {err}")
                    return
                for frame in frames:
                    self._record_frame(state, frame)
        finally:
            self._write({"event": "disconnect", "conn": state.conn})
            self._echo_line(f"disconnect conn={state.conn}")
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    def _record_frame(self, state: _ConnectionState, frame: Frame) -> None:
        self.stats.frames += 1
        mid = frame.mid
        record: dict[str, Any] = {
            "ts": local_timestamp(),
            "event": "frame",
            "conn": state.conn,
            "mid": f"{mid:04X}",
            "name": m.message_name(mid),
            "declared_length": frame.declared_length,
            "body_len": len(frame.body),
            "token_ref": state.token_ref(frame.token),
        }
        summary = (
            f"frame conn={state.conn} {mid:04X} {record['name']} "
            f"declared={frame.declared_length} body_len={len(frame.body)}"
        )
        if mid in REDACTED_MIDS:
            record["body"] = "redacted"
        else:
            record["body_hex"] = frame.body.hex()
            if mid == m.MID_STATE:
                report = m.parse_state(self.profile, frame.body)
                if report is not None:
                    record["state"] = asdict(report)
                    record["mode"] = m.mode_of(self.profile, report.flags)
                    record["power_on"] = m.power_of(report.flags)
                    summary += (
                        f" mode={record['mode']} power_on={record['power_on']}"
                        f" room={report.room_current}->{report.room_target}"
                    )
        self._write(record)
        self._echo_line(summary)

    def _write(self, record: dict[str, Any]) -> None:
        record.setdefault("ts", local_timestamp())
        self._stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._stream.flush()

    def _echo_line(self, line: str) -> None:
        if self._echo is not None:
            self._echo(line)


def echo_stdout(line: str) -> None:
    """Default echo target for CLIs: stdout with immediate flush."""
    print(line, file=sys.stdout, flush=True)

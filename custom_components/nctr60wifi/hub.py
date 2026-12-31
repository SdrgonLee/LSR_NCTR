"""Local TCP server for the NCTR-60WIFI controller (read-only V4 hub).

The controller connects to this server.  It identifies with 0001 (answered
with an empty ACK on NCTR-60WIFI), sends 0003 (answered with a time reply)
and sends 01FF state reports (103 bytes) plus panel events.  Every device
event in 0x0100..0x01FE and 01FF is acknowledged.

This module has no Home Assistant imports and no command methods: the V4 hub
is read-only.  The only bytes it ever sends are protocol replies (ACKs and the
0003 time reply); it never sends 0101-0115 control commands.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime

from . import messages as m
from . import provision
from .profiles import NCTR60WIFI_CANDIDATE, ProtocolProfile
from .protocol import Frame, FrameDecoder, ProtocolError, pack_frame, time_reply_body

_LOGGER = logging.getLogger(__name__)

# The controller sends 01FF about every 300 s while powered on.
STATE_TTL = 900.0
# Close a connection that has sent nothing at all.
SILENT_TIMEOUT = 180.0
# Close a connection that has been quiet this long after sending data.
IDLE_TIMEOUT = 900.0
WATCHDOG_INTERVAL = 30.0
EVENT_ACK_MIN = 0x0100
EVENT_ACK_MAX = 0x01FE


@dataclass
class DeviceState:
    """Latest known controller values.  None means not reported yet."""

    power_on: bool | None = None
    mode: str | None = None
    overlay: str | None = None  # bath / hot_water_only, reported by events only
    flags: int | None = None
    room_current: int | None = None
    room_target: int | None = None
    ondol_target: int | None = None
    hot_water_target: int | None = None
    heating_water_current: int | None = None
    burner_level: int | None = None
    reservation: tuple[int, int] | None = None  # (stop hours, run minutes)
    last_report: datetime | None = None


@dataclass
class Stats:
    """Counters shown in diagnostics."""

    connections: int = 0
    rejected: int = 0
    resumed: int = 0
    state_reports: int = 0
    acks_sent: int = 0
    identity_acks: int = 0
    keepalive_replies: int = 0
    silent_closes: int = 0
    last_disconnect: str | None = None
    unknown_events: dict[str, int] = field(default_factory=dict)


class _Session:
    def __init__(
        self,
        hub: NctrHub,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        peer: str,
    ) -> None:
        self.hub = hub
        self.reader = reader
        self.writer = writer
        self.peer = peer
        self.decoder = FrameDecoder()
        self.identified = False
        self.resumed = False
        self.state_at: float | None = None
        self.closed = False

    def send(
        self,
        mid: int,
        token: bytes,
        body: bytes = b"",
        *,
        declared: int | None = None,
    ) -> None:
        if self.closed:
            raise ConnectionError("connection is closed")
        data = pack_frame(mid, token, body, declared_length=declared)
        sent_declared = len(body) + 2 if declared is None else declared
        _LOGGER.debug("tx mid=%04X declared=%d body_len=%d", mid, sent_declared, len(body))
        self.writer.write(data)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.writer.close()

    async def run(self) -> str:
        loop = asyncio.get_running_loop()
        connected = last_rx = loop.time()
        received = False
        try:
            while not self.closed:
                deadline = (last_rx + IDLE_TIMEOUT) if received else (connected + SILENT_TIMEOUT)
                try:
                    async with asyncio.timeout(max(deadline - loop.time(), 0.05)):
                        data = await self.reader.read(8192)
                except TimeoutError:
                    return "idle_timeout" if received else "silent_timeout"
                if not data:
                    return "peer_closed"
                received = True
                last_rx = loop.time()
                for frame in self.decoder.feed(data):
                    self.hub.handle_frame(self, frame)
                    if self.closed:
                        break
                await self.writer.drain()
            return "closed"
        except ProtocolError as err:
            _LOGGER.warning("Closing controller connection after a framing error: %s", err)
            return "protocol_error"
        except (ConnectionError, OSError) as err:
            return f"connection_error: {err}"
        finally:
            self.close()


class NctrHub:
    """One NCTR-60WIFI controller, one connection at a time (read-only)."""

    def __init__(
        self,
        host: str,
        port: int,
        allowed_client: str | None,
        *,
        now: Callable[[], datetime],
        advertised_ip: str | None = None,
        profile: ProtocolProfile = NCTR60WIFI_CANDIDATE,
    ) -> None:
        self.host = host
        self.port = port
        self.allowed = (
            ipaddress.ip_network(allowed_client, strict=False) if allowed_client else None
        )
        self.advertised_ip = advertised_ip
        self.profile = profile
        self._now = now
        self.state = DeviceState()
        self.stats = Stats()
        self.peer: str | None = None
        self._server: asyncio.Server | None = None
        self._session: _Session | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._listeners: list[Callable[[], None]] = []
        self._ready_seen = False

    # ----- lifecycle -----

    async def async_start(self) -> None:
        """Bind the listening socket.  Raises OSError when the port is taken."""
        self._server = await asyncio.start_server(self._on_connect, self.host, self.port)
        self._spawn(self._watchdog())
        _LOGGER.info("Listening for the NCTR-60WIFI controller on %s:%s", self.host, self.port)

    async def async_stop(self) -> None:
        if self._server is not None:
            self._server.close()
        if self._session is not None:
            self._session.close()
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if self._server is not None:
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
        self._server = None

    @property
    def bound_port(self) -> int | None:
        if self._server is None or not self._server.sockets:
            return None
        return int(self._server.sockets[0].getsockname()[1])

    def _spawn(self, coro: object) -> None:
        task: asyncio.Task[None] = asyncio.get_running_loop().create_task(coro)  # type: ignore[arg-type]
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ----- listeners -----

    def add_listener(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(callback)

        def remove() -> None:
            with contextlib.suppress(ValueError):
                self._listeners.remove(callback)

        return remove

    def _notify(self) -> None:
        self._ready_seen = self.ready
        for callback in list(self._listeners):
            callback()

    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(WATCHDOG_INTERVAL)
            if self.ready != self._ready_seen:
                self._notify()

    # ----- connection state -----

    @property
    def connected(self) -> bool:
        return self._session is not None and not self._session.closed

    @property
    def ready(self) -> bool:
        session = self._session
        return (
            session is not None
            and not session.closed
            and (session.identified or session.resumed)
            and session.state_at is not None
            and asyncio.get_running_loop().time() - session.state_at <= STATE_TTL
        )

    async def _on_connect(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peername = writer.get_extra_info("peername")
        peer = str(peername[0]) if peername else "?"
        try:
            allowed = self.allowed is None or ipaddress.ip_address(peer) in self.allowed
        except ValueError:
            allowed = False
        if not allowed:
            self.stats.rejected += 1
            _LOGGER.warning("Rejected a connection from %s (not in %s)", peer, self.allowed)
            writer.close()
            return
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        if self._session is not None and not self._session.closed:
            _LOGGER.info("New controller connection from %s replaces the old one", peer)
            self._session.close()
        session = _Session(self, reader, writer, peer)
        self._session = session
        self.peer = peer
        self.stats.connections += 1
        self._notify()
        reason = await session.run()
        if reason == "silent_timeout":
            self.stats.silent_closes += 1
        self.stats.last_disconnect = reason
        _LOGGER.info("Controller connection from %s ended: %s", peer, reason)
        if self._session is session:
            self._session = None
            self._notify()

    # ----- frames -----

    def handle_frame(self, session: _Session, frame: Frame) -> None:
        mid, token, body = frame.mid, frame.token, frame.body
        if mid == m.MID_IDENTITY:
            self._on_identity(session, token, body)
        elif mid == m.MID_STATE:
            self._on_state(session, token, body)
        elif mid == m.MID_KEEPALIVE and not body:
            self.stats.keepalive_replies += 1
            session.send(
                m.MID_KEEPALIVE,
                token,
                time_reply_body(self._now()),
                declared=self.profile.time_reply_declared_length,
            )
        elif mid == m.MID_PAIR_CODE:
            _LOGGER.info("The controller asked for a pairing code; not answered")
        elif EVENT_ACK_MIN <= mid <= EVENT_ACK_MAX:
            self._on_event(session, mid, token, body)
        else:
            _LOGGER.debug("Unhandled frame mid=%04X len=%d", mid, len(body))

    def _on_identity(self, session: _Session, token: bytes, body: bytes) -> None:
        if len(body) != self.profile.identity_length:
            _LOGGER.warning(
                "Closing a connection with an invalid identity (%d bytes)", len(body)
            )
            session.close()
            return
        if self.profile.identity_reply == "ack":
            session.send(m.MID_IDENTITY, token)
            self.stats.acks_sent += 1
            self.stats.identity_acks += 1
        else:
            session.send(
                m.MID_IDENTITY,
                token,
                time_reply_body(self._now()),
                declared=self.profile.time_reply_declared_length,
            )
        session.identified = True
        session.state_at = None

    def _on_state(self, session: _Session, token: bytes, body: bytes) -> None:
        # Always acknowledge the state report, even if its layout is new.
        session.send(m.MID_STATE, token)
        self.stats.acks_sent += 1
        report = m.parse_state(self.profile, body)
        if report is None:
            self._unknown(m.MID_STATE, body)
            return
        if not session.identified and not session.resumed:
            # The controller can resume with 01FF without a new 0001 after a
            # server restart.
            session.resumed = True
            self.stats.resumed += 1
        session.state_at = asyncio.get_running_loop().time()
        self.stats.state_reports += 1
        s = self.state
        s.flags = report.flags
        s.power_on = m.power_of(report.flags)
        mode = m.mode_of(self.profile, report.flags)
        if mode is not None:
            s.mode = mode
        if not s.power_on:
            s.overlay = None
        s.room_current = report.room_current
        s.room_target = report.room_target
        s.ondol_target = report.ondol_target
        s.hot_water_target = report.hot_water_target
        s.heating_water_current = report.heating_water_current
        s.burner_level = report.burner_level
        s.last_report = self._now()
        self._notify()

    def _on_event(self, session: _Session, mid: int, token: bytes, body: bytes) -> None:
        # Acknowledge every device event in the event range.
        session.send(mid, token)
        self.stats.acks_sent += 1
        s = self.state
        if len(body) == 6:
            if mid == m.MID_ROOM:
                s.room_current, s.room_target = body[2], body[4]
                self._set_mode(m.MODE_ROOM)
            elif mid == m.MID_ONDOL:
                s.heating_water_current, s.ondol_target = body[2], body[4]
                self._set_mode(m.MODE_ONDOL)
            elif mid == m.MID_AWAY:
                self._set_mode(m.MODE_AWAY)
            elif mid == m.MID_BATH:
                s.power_on, s.overlay = True, m.OVERLAY_BATH
            elif mid == m.MID_HOT_WATER_ONLY:
                s.power_on, s.overlay = True, m.OVERLAY_HOT_WATER_ONLY
                s.hot_water_target = body[4]
            elif mid == m.MID_HOT_WATER:
                s.hot_water_target = body[4]
            elif mid == m.MID_HEATING_WATER:
                # Device report not observed on NCTR-200; accepted as an event only.
                pass
            elif mid == m.MID_ROOM_TEMPERATURE:
                s.room_current = body[4]
            elif mid == m.MID_RESERVATION:
                stop, run = body[4], body[5]
                if 1 <= stop <= 24 and 10 <= run <= 90:
                    s.reservation = (stop, run)
                    self._set_mode(m.MODE_RESERVATION)
                else:
                    self._unknown(mid, body)
                    return
            elif mid == m.MID_POWER and body[5] == 2:
                s.power_on, s.overlay = False, None
            else:
                self._unknown(mid, body)
                return
        elif mid == m.MID_SCHEDULE and len(body) == 49:
            # 24-hour schedule report is not exposed in the read-only build.
            pass
        else:
            self._unknown(mid, body)
            return
        self._notify()

    def _set_mode(self, mode: str) -> None:
        self.state.mode = mode
        self.state.overlay = None
        self.state.power_on = True

    def _unknown(self, mid: int, body: bytes) -> None:
        key = f"{mid:04X}/{len(body)}"
        count = self.stats.unknown_events.get(key, 0) + 1
        self.stats.unknown_events[key] = count
        if count == 1:
            _LOGGER.info(
                "Unknown or unexpected controller frame %04X len=%d (acknowledged)",
                mid,
                len(body),
            )

    # ----- diagnostics -----

    def provision_target(self) -> dict[str, object]:
        """What the controller's Wi-Fi settings should point at."""
        ip = self.advertised_ip
        return {
            "server_ip": ip,
            "server_url": provision.server_url(ip) if ip else None,
            "port": self.bound_port or self.port,
        }

    def diagnostics(self) -> dict[str, object]:
        session = self._session
        return {
            "listening": {"host": self.host, "port": self.bound_port or self.port},
            "allowed_client": str(self.allowed) if self.allowed else "any",
            "provision": self.provision_target(),
            "connected": self.connected,
            "ready": self.ready,
            "identified": bool(session and session.identified),
            "resumed": bool(session and session.resumed),
            "state": {
                **{
                    key: value
                    for key, value in asdict(self.state).items()
                    if key != "last_report"
                },
                "flags_hex": None if self.state.flags is None else f"{self.state.flags:02X}",
                "last_report": self.state.last_report.isoformat()
                if self.state.last_report
                else None,
            },
            "stats": asdict(self.stats),
        }

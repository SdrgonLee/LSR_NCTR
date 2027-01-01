"""NCTR message IDs, state report parsing and command bodies.

All body formats below are field-verified for NCTR-200 by the Local_nctr200
research unless noted otherwise.  They are candidates for NCTR-60WIFI; the
profile passed in decides which model's data is used.
"""

from __future__ import annotations

from dataclasses import dataclass

from .profiles import ProtocolProfile

# Device -> server / server -> device message IDs (NCTR-200 observations).
MID_BOOTSTRAP = 0x0000
MID_IDENTITY = 0x0001
MID_PAIR_CODE = 0x0002
MID_KEEPALIVE = 0x0003
MID_POWER = 0x0101
MID_ROOM = 0x0102
MID_HEATING_WATER = 0x0103
MID_ONDOL = 0x0104
MID_BATH = 0x0105
MID_AWAY = 0x0106
MID_SCHEDULE = 0x0107
MID_RESERVATION = 0x0108
MID_ROOM_TEMPERATURE = 0x010A
MID_HOT_WATER_ONLY = 0x0114
MID_HOT_WATER = 0x0115
MID_STATE = 0x01FF

MID_NAMES: dict[int, str] = {
    MID_BOOTSTRAP: "bootstrap",
    MID_IDENTITY: "identity",
    MID_PAIR_CODE: "pair_code_request",
    MID_KEEPALIVE: "keepalive",
    MID_POWER: "power",
    MID_ROOM: "room_heating",
    MID_HEATING_WATER: "heating_water",
    MID_ONDOL: "ondol",
    MID_BATH: "bath",
    MID_AWAY: "away",
    MID_SCHEDULE: "schedule_24h",
    MID_RESERVATION: "reservation",
    MID_ROOM_TEMPERATURE: "room_temperature",
    MID_HOT_WATER_ONLY: "hot_water_only",
    MID_HOT_WATER: "hot_water",
    MID_STATE: "state",
}

MODE_ONDOL = "ondol"
MODE_ROOM = "room"
MODE_RESERVATION = "reservation"
MODE_AWAY = "away"
OVERLAY_BATH = "bath"
OVERLAY_HOT_WATER_ONLY = "hot_water_only"

# Reports naming the active heating mode.  On NCTR-200 one of them answers a
# power-on command instead of an ACK.
MODE_REPORT_IDS = frozenset(
    {MID_ROOM, MID_ONDOL, MID_BATH, MID_AWAY, MID_HOT_WATER_ONLY}
)

STATE_FLAG_OPERATING = 0x80  # candidate: set while operating
STATE_FLAG_PHASE = 0x40  # candidate: phase or reservation-order bit, uncertain


def message_name(mid: int) -> str:
    """Human-readable name for logs; 'unknown' for unknown IDs."""
    return MID_NAMES.get(mid, "unknown")


@dataclass(frozen=True, slots=True)
class StateReport:
    """Named values extracted from a 0x01FF state report using a profile."""

    flags: int
    heating_water_current: int
    ondol_target: int
    hot_water_target: int
    room_current: int
    room_target: int
    burner_level: int
    heating_water_target: int | None = None


def parse_state(profile: ProtocolProfile, body: bytes) -> StateReport | None:
    """Return named values, or None when the body length differs from the profile."""
    layout = profile.state
    if len(body) != layout.length:
        return None
    heating_water_target = (
        body[layout.heating_water_target] if layout.heating_water_target is not None else None
    )
    return StateReport(
        flags=body[layout.flags],
        heating_water_current=body[layout.heating_water_current],
        ondol_target=body[layout.ondol_target],
        hot_water_target=body[layout.hot_water_target],
        room_current=body[layout.room_current],
        room_target=body[layout.room_target],
        burner_level=body[layout.burner_level],
        heating_water_target=heating_water_target,
    )


def mode_of(profile: ProtocolProfile, flags: int) -> str | None:
    """Heating mode from the low nibble of 01FF[0] (NCTR-200 candidate)."""
    return profile.status_modes.get(flags & 0x0F)


def power_of(flags: int) -> bool:
    """Power state from 01FF[0] (NCTR-200 candidate).

    0x80 is set while operating and clear when powered off (0x10).  Away mode
    was also seen without it (0x04), so away counts as on.
    """
    return bool(flags & STATE_FLAG_OPERATING) or flags & 0x0F == 4


def _in_range(name: str, value: int, bounds: tuple[int, int]) -> int:
    low, high = bounds
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be {low}..{high}")
    return value


def room_body(profile: ProtocolProfile, target: int) -> bytes:
    """0102: room heating target.  Selects room heating mode."""
    return bytes((1, 0, 0, 0, _in_range("room target", target, profile.ranges.room), 0))


def power_body(on: bool) -> bytes:
    """0101: power on (01) or off (02)."""
    return bytes((1, 0, 0, 0, 0, 1 if on else 2))


def ondol_body(profile: ProtocolProfile, target: int) -> bytes:
    """0104: ondol target."""
    return bytes((0, 0, 0, 0, _in_range("ondol target", target, profile.ranges.ondol), 0))


def hot_water_body(profile: ProtocolProfile, target: int) -> bytes:
    """0115: hot water target."""
    return bytes((0, 0, 0, 0, _in_range("hot water target", target, profile.ranges.hot_water), 0))


def hot_water_only_body(profile: ProtocolProfile, target: int) -> bytes:
    """0114: hot-water-only operation at the given hot water target."""
    return bytes(
        (0, 0, 0, 0, _in_range("hot water target", target, profile.ranges.hot_water), 0)
    )


def heating_water_body(profile: ProtocolProfile, target: int) -> bytes:
    """0103: heating water target."""
    return bytes(
        (0, 0, 0, 0, _in_range("heating water target", target, profile.ranges.heating_water), 0)
    )


def bath_body() -> bytes:
    """0105: bath (value 60; the LCD's 80 is not transmitted)."""
    return bytes((0, 0, 0, 0, 0x3C, 0))


def away_body() -> bytes:
    """0106: away command.

    Note: the NCTR-200 device reports away entry as ``01 01 00 00 00 00`` but
    the manufacturer app sends ``01 02 00 00 00 00``.
    """
    return bytes((1, 2, 0, 0, 0, 0))


def reservation_body(profile: ProtocolProfile, stop_hours: int, run_minutes: int) -> bytes:
    """0108: heating reservation (stop hours, run minutes).  Order cannot be set."""
    _in_range("reservation stop hours", stop_hours, profile.ranges.reservation_stop_hours)
    _in_range("reservation run minutes", run_minutes, profile.ranges.reservation_run_minutes)
    return bytes((1, 0, 0, 0, stop_hours, run_minutes))


def schedule_body(slots: tuple[int, ...]) -> bytes:
    """0107: 24-hour schedule, room mask 01 + 48 half-hour slots (1 = run)."""
    if len(slots) != 48 or any(slot not in (0, 1) for slot in slots):
        raise ValueError("schedule needs 48 half-hour slots of 0/1")
    return bytes((1, *slots))


def parse_schedule(text: str) -> tuple[int, ...]:
    """Parse '00:00-09:00,18:00-24:00' into 48 half-hour slots.

    'off' clears every slot.  Boundaries must be on :00 or :30.  Empty input
    is rejected so that an accidental empty value cannot silently clear a
    schedule.
    """
    compact = text.replace(" ", "")
    if compact.lower() == "off":
        return (0,) * 48
    if not compact:
        raise ValueError("schedule needs 'off' or at least one range like 09:00-18:00")
    slots = [0] * 48
    for part in compact.split(","):
        if not part:
            raise ValueError(f"empty schedule range: {text!r}")
        try:
            start, end = part.split("-")
        except ValueError:
            raise ValueError(f"schedule range must look like 09:00-18:00: {part}") from None
        first = _half_hour_index(start)
        last = _half_hour_index(end)
        if not 0 <= first < last <= 48:
            raise ValueError(f"schedule range must run forward within 00:00-24:00: {part}")
        for index in range(first, last):
            slots[index] = 1
    return tuple(slots)


def _half_hour_index(clock: str) -> int:
    parts = clock.split(":")
    if len(parts) != 2:
        raise ValueError(f"time must look like 09:30: {clock}")
    try:
        hours, minutes = (int(part) for part in parts)
    except ValueError:
        raise ValueError(f"time must look like 09:30: {clock}") from None
    if minutes not in (0, 30) or not 0 <= hours <= 24 or (hours == 24 and minutes):
        raise ValueError(f"schedule times use 30-minute steps within 00:00-24:00: {clock}")
    return hours * 2 + minutes // 30


def slots_to_text(slots: tuple[int, ...]) -> str:
    """48 half-hour slots -> '00:00-09:00,18:00-24:00' ('off' when empty)."""
    if len(slots) != 48 or any(slot not in (0, 1) for slot in slots):
        raise ValueError("schedule needs 48 half-hour slots of 0/1")
    runs: list[str] = []
    start: int | None = None
    for index, on in enumerate((*slots, 0)):
        if on and start is None:
            start = index
        elif not on and start is not None:
            runs.append(
                f"{start // 2:02d}:{start % 2 * 30:02d}-{index // 2:02d}:{index % 2 * 30:02d}"
            )
            start = None
    return ",".join(runs) or "off"

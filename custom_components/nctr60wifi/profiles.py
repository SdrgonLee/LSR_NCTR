"""Model-specific protocol profiles.

Only ``NCTR200_REFERENCE`` is backed by field observations from the
Local_nctr200 research (NCTR-200 with an L20-15HFN boiler).  It is still not
evidence for NCTR-60WIFI.

``NCTR60WIFI_CANDIDATE`` starts as a copy and is explicitly unverified.
Change it only from recorded NCTR-60WIFI evidence, and keep docs/protocol.md
in sync.  Keeping model data in a profile keeps the wire codec and message
parsers free of hard-coded assumptions about an unverified model.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType

REFERENCE = "reference"
CANDIDATE = "candidate"


@dataclass(frozen=True, slots=True)
class StateLayout:
    """Named offsets of the 0x01FF state report (NCTR-200 observations)."""

    length: int = 103
    flags: int = 0
    heating_water_current: int = 10  # candidate: equals 0104 byte 2
    ondol_target: int = 14  # confirmed
    hot_water_target: int = 15  # confirmed
    room_current: int = 16  # confirmed
    room_target: int = 32  # confirmed
    heating_water_target: int | None = None  # candidate: NCTR-60WIFI 48 (verify with 0103)
    burner_level: int = 62  # candidate


@dataclass(frozen=True, slots=True)
class Ranges:
    """Accepted value ranges, inclusive (NCTR-200 manual and field data)."""

    room: tuple[int, int] = (10, 45)
    ondol: tuple[int, int] = (45, 85)
    hot_water: tuple[int, int] = (35, 60)
    heating_water: tuple[int, int] = (45, 85)
    reservation_stop_hours: tuple[int, int] = (1, 24)
    reservation_run_minutes: tuple[int, int] = (10, 90)


def _default_status_modes() -> Mapping[int, str]:
    # Low nibble of 01FF[0] (candidate on NCTR-200).
    return MappingProxyType({0: "ondol", 1: "room", 2: "reservation", 4: "away"})


@dataclass(frozen=True, slots=True)
class ProtocolProfile:
    """Declarative, model-specific protocol data used by parsers and builders."""

    key: str
    model: str
    evidence: str  # REFERENCE or CANDIDATE
    source_note: str
    identity_length: int = 8
    # NCTR-200: server answers 0001 with a time reply.  NCTR-60WIFI (V3
    # observation, 2026-12-31): controller only advances after an empty ACK.
    identity_reply: str = "time_reply"  # "time_reply" or "ack"
    time_reply_declared_length: int = 11
    state: StateLayout = StateLayout()
    ranges: Ranges = Ranges()
    status_modes: Mapping[int, str] = field(default_factory=_default_status_modes)
    event_ack_range: tuple[int, int] = (0x0100, 0x01FE)
    saving_mode_supported: bool | None = None


NCTR200_REFERENCE = ProtocolProfile(
    key="nctr200_reference",
    model="NCTR-200 WiFi",
    evidence=REFERENCE,
    source_note=(
        "Local_nctr200 0.5.1 research (NCTR-200 with L20-15HFN field data); "
        "not verified on NCTR-60WIFI."
    ),
    saving_mode_supported=False,
)

NCTR60WIFI_CANDIDATE = replace(
    NCTR200_REFERENCE,
    key="nctr60wifi_candidate",
    model="NCTR-60WIFI",
    evidence=CANDIDATE,
    source_note=(
        "Starts from the NCTR-200 reference formats. V2/V3/V5 confirmed local "
        "provisioning, the 0001 identity frame (Length 10, Body 8B), an empty ACK "
        "reply to 0001, 01FF length 103, and LCD-matched results for the control "
        "commands 0115, 0101, 0102, 0104, 0105, 0114, 0106 and 0108. Other offsets "
        "and formats remain unverified or differ from NCTR-200."
    ),
    identity_reply="ack",
    # NCTR-60WIFI evidence: hot water target 40C appears at offset 49, not 15.
    # Offset 48 (50C in observations) is a candidate for the heating water target;
    # it is checked by changing 0103 and comparing 01FF[48].
    state=StateLayout(hot_water_target=49, heating_water_target=48),
    saving_mode_supported=None,
)

PROFILES: Mapping[str, ProtocolProfile] = MappingProxyType(
    {
        "nctr200": NCTR200_REFERENCE,
        "nctr60wifi": NCTR60WIFI_CANDIDATE,
    }
)

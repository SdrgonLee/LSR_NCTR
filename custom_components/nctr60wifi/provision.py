"""Setup-AP provisioning plan and one-shot UDP sender (candidate payload).

Derived from the Local_nctr200 research (MIT, blazepsyki), where the
manufacturer app's datagram to the NCTR-200 setup access point was captured
and the same payload was used successfully for self-provisioning.

Datagram: one UDP packet to the controller's setup AP, commands separated by
CR (``\\r``), only the first line carrying the ``WizFi250AirCmd:`` prefix::

    WizFi250AirCmd:AT+WSET=0,<SSID>
    AT+WSEC=0,,<password>
    AT+WNET=1
    AT+SCON=S,TCN,<server IP>,<port>,,1
    AT+ABCD=S,TCN,<server URL>,<port>,,1
    AT+FSOCK=6,15
    AT+MPROF=S

Evidence status: verified for NCTR-200.  For NCTR-60WIFI only the setup AP
name/password are documented officially; the AP address, UDP port, AT payload
and URL handling are hypotheses to confirm in V1/V2 (docs/verification-plan.md).
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass, field

SETUP_SSID = "krb_set"  # official for NCTR-60WIFI
SETUP_NETWORK = ipaddress.ip_network("192.168.200.0/24")
# The setup AP hands out no DHCP lease; the client must use a fixed address.
CLIENT_ADDRESS = "192.168.200.2"
AP_ADDRESS = ("192.168.200.1", 20000)
DEFAULT_SERVER_PORT = 20000
COMMAND_PREFIX = "WizFi250AirCmd:"
LINE_SEPARATOR = "\r"
REPLY_TIMEOUT = 5.0
MAX_REPLIES = 8
_FORBIDDEN = frozenset("\r\n,\x00")


def check_text(label: str, value: str) -> str:
    """Values are placed in comma-separated AT commands: printable ASCII, no comma."""
    if not value:
        raise ValueError(f"{label} is empty")
    if not value.isascii() or not value.isprintable() or _FORBIDDEN & set(value):
        raise ValueError(f"{label} must be printable ASCII without commas or control characters")
    return value


def server_url(server_ip: str) -> str:
    """The ABCD value the controller turns into a name resolving to server_ip."""
    ipaddress.IPv4Address(server_ip)
    return f"http://nas.{server_ip}.nip.io"


def queried_name(url: str) -> str:
    """The DNS name the controller will look up for an ABCD value.

    NCTR-200 inserts '4' after the first three characters of the host
    (igs.krb.co.kr -> igs4.krb.co.kr, nas.<ip>.nip.io -> nas4.<ip>.nip.io).
    """
    host = url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    if len(host) < 3:
        raise ValueError("server URL host must have at least 3 characters")
    return host[:3] + "4" + host[3:]


@dataclass(frozen=True, slots=True)
class ProvisionPlan:
    """Validated provisioning values with secret-safe display helpers."""

    ssid: str
    password: str = field(repr=False)
    server_ip: str
    port: int = DEFAULT_SERVER_PORT
    url: str | None = None

    def __post_init__(self) -> None:
        check_text("SSID", self.ssid)
        check_text("Wi-Fi password", self.password)
        ipaddress.IPv4Address(self.server_ip)
        if (
            isinstance(self.port, bool)
            or not isinstance(self.port, int)
            or not 1 <= self.port <= 65535
        ):
            raise ValueError("invalid server port")
        check_text("server URL", self.target_url)
        queried_name(self.target_url)

    @property
    def target_url(self) -> str:
        return self.url or server_url(self.server_ip)

    @property
    def lookup_name(self) -> str:
        return queried_name(self.target_url)

    def lines(self, *, mask: bool = False) -> list[str]:
        password = "*" * len(self.password) if mask else self.password
        return [
            f"AT+WSET=0,{self.ssid}",
            f"AT+WSEC=0,,{password}",
            "AT+WNET=1",
            f"AT+SCON=S,TCN,{self.server_ip},{self.port},,1",
            f"AT+ABCD=S,TCN,{self.target_url},{self.port},,1",
            "AT+FSOCK=6,15",
            "AT+MPROF=S",
        ]

    def payload(self) -> bytes:
        return (
            COMMAND_PREFIX + LINE_SEPARATOR.join(self.lines()) + LINE_SEPARATOR
        ).encode("ascii")


@dataclass(slots=True)
class SendResult:
    """Controller replies (normally none) and whether AT+MRESET was sent."""

    replies: list[str] = field(default_factory=list)
    reset_sent: bool = False

    @property
    def rejected(self) -> bool:
        return any("ERROR" in reply.upper() for reply in self.replies)


def exchange(
    payload: bytes,
    target: tuple[str, int] = AP_ADDRESS,
    timeout: float = REPLY_TIMEOUT,
) -> list[str]:
    """Send one datagram and collect replies until timeout (normally none)."""
    replies: list[str] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(payload, target)
        while len(replies) < MAX_REPLIES:
            try:
                data, _ = sock.recvfrom(2048)
            except OSError:
                # Includes timeout and Windows' ICMP port-unreachable reset.
                break
            if data:
                replies.append(data.decode("ascii", "replace").strip())
    return replies


def send(
    plan: ProvisionPlan,
    *,
    target: tuple[str, int] = AP_ADDRESS,
    timeout: float = REPLY_TIMEOUT,
) -> SendResult:
    """Send the plan once.  Only a reply without ERROR triggers AT+MRESET.

    The controller normally does not reply: it saves the settings and restarts
    by itself, so no reset command is sent then.
    """
    result = SendResult(exchange(plan.payload(), target, timeout))
    if result.replies and not result.rejected:
        exchange(
            (COMMAND_PREFIX + "AT+MRESET" + LINE_SEPARATOR).encode("ascii"),
            target,
            timeout,
        )
        result.reset_sent = True
    return result


def setup_source_ip(target: tuple[str, int] = AP_ADDRESS) -> str | None:
    """Local IPv4 address that would reach the setup AP, or None if not on its subnet."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(target)
        except OSError:
            return None
        source = sock.getsockname()[0]
    try:
        address = ipaddress.ip_address(source)
    except ValueError:
        return None
    return str(address) if address in SETUP_NETWORK else None

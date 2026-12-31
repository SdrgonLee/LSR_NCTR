#!/usr/bin/env python3
"""One-shot NCTR setup-AP provisioning CLI (candidate AT payload).

Sends a single UDP datagram to the controller's setup access point
(krb_set / 192.168.200.1:20000).  It transmits nothing unless:

- this computer has an address in 192.168.200.0/24 (joined krb_set), and
- the user types SEND after seeing the masked plan.

The Wi-Fi password is read from the console only (twice, hidden); it is never
taken from the command line or written to disk.  --dry-run prints the masked
plan without touching the network.

Evidence: payload verified on NCTR-200 only.  For NCTR-60WIFI it is a
hypothesis to test under Gate G1 (docs/verification-plan.md).
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.nctr60wifi.provision import (  # noqa: E402
    AP_ADDRESS,
    CLIENT_ADDRESS,
    DEFAULT_SERVER_PORT,
    REPLY_TIMEOUT,
    SETUP_NETWORK,
    SETUP_SSID,
    ProvisionPlan,
    send,
    setup_source_ip,
)

NOT_ON_SETUP_AP = (
    f"오류: {SETUP_NETWORK} 대역의 주소가 없어 조절기({AP_ADDRESS[0]})에 보낼 수 없습니다.",
    f"- 조절기를 설정 모드로 두고(전원 OFF에서 외출 5초) {SETUP_SSID}에 연결했는지 확인하십시오.",
    f"- {SETUP_SSID}는 DHCP를 제공하지 않습니다. PC 무선 어댑터에 {CLIENT_ADDRESS}/24를 직접 지정하십시오.",
    "  Windows(관리자 PowerShell, 어댑터 이름은 netsh wlan show interfaces로 확인):",
    f'    netsh interface ipv4 set address name="Wi-Fi" static {CLIENT_ADDRESS} 255.255.255.0',
    "  끝나면 되돌리십시오:",
    '    netsh interface ipv4 set address name="Wi-Fi" dhcp',
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "NCTR 조절기를 로컬 서버로 향하게 하는 설정 AP용 UDP 데이터그램을 한 번 보냅니다. "
            f"먼저 조절기를 설정 모드로 두고 PC를 {SETUP_SSID}에 연결하십시오."
        )
    )
    parser.add_argument("--ssid", required=True, help="조절기가 접속할 2.4GHz Wi-Fi 이름")
    parser.add_argument("--server-ip", required=True, help="로컬 서버(PC)의 LAN IPv4 주소")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_SERVER_PORT, help="로컬 서버 TCP 포트(기본 20000)"
    )
    parser.add_argument(
        "--url",
        help="AT+ABCD 값 직접 지정(기본 http://nas.<server-ip>.nip.io)",
    )
    parser.add_argument(
        "--timeout", type=float, default=REPLY_TIMEOUT, help="응답 대기 초(기본 5)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="전송하지 않고 마스킹된 계획만 출력",
    )
    return parser


def _read_password() -> str:
    first = getpass.getpass("Wi-Fi 암호(화면에 표시되지 않음): ")
    if getpass.getpass("한 번 더 입력: ") != first:
        raise ValueError("두 암호가 다릅니다")
    return first


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        password = _read_password()
        plan = ProvisionPlan(args.ssid, password, args.server_ip, args.port, args.url)
    except (OSError, ValueError) as err:
        print(f"오류: {err}", file=sys.stderr)
        return 2
    del password

    print(f"보낼 내용 (대상 {AP_ADDRESS[0]}:{AP_ADDRESS[1]}, 암호는 *):")
    for line in plan.lines(mask=True):
        print(f"  {line}")
    print(f"조절기가 DNS로 조회할 이름(가설): {plan.lookup_name}")
    if args.dry_run:
        print("dry-run: 전송하지 않았습니다.")
        return 0

    source = setup_source_ip()
    if source is None:
        for line in NOT_ON_SETUP_AP:
            print(line, file=sys.stderr)
        return 2
    print(f"이 PC의 설정 AP 대역 주소: {source}")
    try:
        answer = input("한 번 보내려면 SEND 입력: ").strip()
    except EOFError:
        answer = ""
    if answer != "SEND":
        print("보내지 않았습니다.")
        return 1

    try:
        result = send(plan, timeout=args.timeout)
    except OSError as err:
        print(f"오류: 전송 실패: {err}", file=sys.stderr)
        return 2
    for reply in result.replies:
        print(f"응답: {reply}")
    if result.rejected:
        print("조절기가 설정을 거부했습니다(ERROR 응답).", file=sys.stderr)
        return 1
    if result.reset_sent:
        print("응답이 있어 재시작 명령(AT+MRESET)을 보냈습니다.")
    print(
        f"보냈습니다. 몇 초 안에 {SETUP_SSID}가 사라지고 조절기가 Wi-Fi에 붙은 뒤 "
        "서버에 접속해야 합니다. PC의 Wi-Fi IP를 DHCP로 되돌리고 관찰 로그를 확인하십시오."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

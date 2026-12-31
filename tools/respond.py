#!/usr/bin/env python3
"""Minimal V3 NCTR responder (Gate G2).

Listens on TCP (default 0.0.0.0:20000) and transmits only protocol replies:

- 0001 identity: empty ACK for the NCTR-60WIFI candidate profile; time reply
  for the NCTR-200 reference profile (profile-driven);
- time reply to empty 0003;
- empty ACKs for device events 0x0100..0x01FE and 01FF.

It never sends 0101-0115 control commands.  Pair-code requests (0002) are
logged and not answered.

    python tools/respond.py --profile nctr60wifi --allow 192.168.0.0/24
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.nctr60wifi.observer import echo_stdout  # noqa: E402
from custom_components.nctr60wifi.profiles import PROFILES  # noqa: E402
from custom_components.nctr60wifi.responder import MinimalResponder  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "NCTR V3 최소 응답기. 장치 이벤트에 ACK하고 0003에 시간 응답, 0001에는 프로파일별 "
            "응답(60WIFI 후보=빈 ACK, 200 참고=시간 응답)만 보냅니다. 0101~0115 제어 명령은 보내지 않습니다."
        )
    )
    parser.add_argument("--host", default="0.0.0.0", help="수신 주소(기본 0.0.0.0)")
    parser.add_argument("--port", type=int, default=20000, help="수신 포트(기본 20000)")
    parser.add_argument(
        "--profile",
        choices=sorted(PROFILES),
        default="nctr60wifi",
        help="해석에 사용할 프로파일(기본 nctr60wifi, 미검증 후보)",
    )
    parser.add_argument(
        "--allow",
        metavar="CIDR",
        help="이 대역에서 오는 접속만 허용(예: 192.168.0.0/24). 생략하면 모두 허용",
    )
    parser.add_argument(
        "--out",
        metavar="PATH",
        help="JSONL 로그 경로(기본 captures/respond-<시각>.jsonl)",
    )
    parser.add_argument(
        "--time-reply-length",
        type=int,
        metavar="LEN",
        help="시간 응답(0003, 참고 프로파일의 0001)의 Length 필드 값 강제 지정(진단용, 기본 프로파일 값)",
    )
    return parser


async def _run(responder: MinimalResponder, out: Path) -> None:
    try:
        await responder.start()
    except BaseException:
        await responder.stop()
        raise
    print(
        f"최소 응답 대기 {responder.host}:{responder.bound_port} "
        f"(profile={responder.profile.key}, {responder.profile.evidence})",
        flush=True,
    )
    print(f"로그 파일: {out}", flush=True)
    print(
        "전송 범위: ACK + 0003 시간 응답(+ 프로파일별 0001 응답). 제어 명령(0101~0115)은 보내지 않습니다. 종료: Ctrl+C",
        flush=True,
    )
    try:
        await asyncio.Event().wait()
    finally:
        await responder.stop()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 0 <= args.port <= 65535:
        print("오류: 포트는 0..65535여야 합니다.", file=sys.stderr)
        return 2
    profile = PROFILES[args.profile]
    out = (
        Path(args.out)
        if args.out
        else ROOT / "captures" / f"respond-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    )
    try:
        responder = MinimalResponder(
            args.host,
            args.port,
            out,
            profile,
            allow_network=args.allow,
            echo=echo_stdout,
            time_reply_declared_length=args.time_reply_length,
        )
    except (OSError, ValueError) as err:
        print(f"오류: {err}", file=sys.stderr)
        return 2
    try:
        asyncio.run(_run(responder, out))
    except OSError as err:
        print(f"오류: {err}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    print("종료했습니다.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

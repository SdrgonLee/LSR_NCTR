#!/usr/bin/env python3
"""Receive-only NCTR frame observer.

Listens on TCP (default 0.0.0.0:20000), decodes controller frames with the
candidate wire format and writes JSON Lines to captures/.  It never sends
application data back: no ACKs and no identity/keepalive replies.

    python tools/observe.py --profile nctr60wifi --allow 192.168.0.0/24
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

from custom_components.nctr60wifi.observer import PassiveObserver, echo_stdout  # noqa: E402
from custom_components.nctr60wifi.profiles import PROFILES  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "NCTR 조절기 TCP 프레임 수신 전용 관찰자. 어떤 응답(ACK 포함)도 보내지 않습니다."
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
        help="이 대역에서 오는 접속만 기록(예: 192.168.0.0/24). 생략하면 모두 허용",
    )
    parser.add_argument(
        "--out",
        metavar="PATH",
        help="JSONL 로그 경로(기본 captures/observe-<시각>.jsonl)",
    )
    return parser


async def _run(observer: PassiveObserver, out: Path) -> None:
    try:
        await observer.start()
    except BaseException:
        await observer.stop()
        raise
    print(
        f"수신 대기 {observer.host}:{observer.bound_port} "
        f"(profile={observer.profile.key}, {observer.profile.evidence})",
        flush=True,
    )
    print(f"로그 파일: {out}", flush=True)
    print("수신 전용 모드: 조절기에 ACK/응답을 보내지 않습니다. 종료: Ctrl+C", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await observer.stop()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 0 <= args.port <= 65535:
        print("오류: 포트는 0..65535여야 합니다.", file=sys.stderr)
        return 2
    profile = PROFILES[args.profile]
    out = (
        Path(args.out)
        if args.out
        else ROOT / "captures" / f"observe-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    )
    try:
        observer = PassiveObserver(
            args.host,
            args.port,
            out,
            profile,
            allow_network=args.allow,
            echo=echo_stdout,
        )
    except (OSError, ValueError) as err:
        print(f"오류: {err}", file=sys.stderr)
        return 2
    try:
        asyncio.run(_run(observer, out))
    except OSError as err:
        print(f"오류: {err}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    print("종료했습니다.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

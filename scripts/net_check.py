"""이 컴퓨터가 카카오 서버에 닿는지 확인한다. 닿으면 0, 안 닿으면 1.

2026-11-26 ~ 2027-01-02 사이 카톡이 늦은 여섯 아침은 모두, 그날 배정된 GitHub 컴퓨터에서
kauth.kakao.com 에 연결이 안 된 날이었다. 같은 컴퓨터로 몇 시간을 다시 해도 안 됐고,
다른 컴퓨터로 바뀐 뒤에 보내졌다. 그래서 오래 붙잡지 않고 짧게 확인해서 바꾼다.

파이썬 기본 기능만 쓴다 — 의존성을 깔기 전에 돌린다.
"""
from __future__ import annotations

import socket
import ssl
import time

HOSTS = ("kauth.kakao.com", "kapi.kakao.com")      # 토큰 발급 · 메시지 발송
TRIES, TIMEOUT, PAUSE = 3, 8.0, 5.0                 # 한 곳에 길어야 34초


def _connect(host: str, port: int, timeout: float, tls: bool) -> None:
    with socket.create_connection((host, port), timeout=timeout) as s:
        if tls:
            with ssl.create_default_context().wrap_socket(s, server_hostname=host):
                pass


def reachable(host: str, port: int = 443, *, tries: int = TRIES, timeout: float = TIMEOUT,
              pause: float = PAUSE, tls: bool = True) -> bool:
    for i in range(1, tries + 1):
        try:
            _connect(host, port, timeout, tls)
            return True
        except OSError as exc:                       # 시간 초과·거절·DNS·TLS 오류가 모두 여기 든다
            print(f"  {host} 연결 안 됨 ({type(exc).__name__}) {i}/{tries}", flush=True)
            if i < tries:
                time.sleep(pause)
    return False


def main() -> int:
    for host in HOSTS:
        if not reachable(host):
            print(f"✗ {host} 에 닿지 않는 컴퓨터입니다")
            return 1
    print("✓ 카카오 서버에 닿습니다")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

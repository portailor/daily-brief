"""구독자 웹 푸시 발송 (pywebpush).

내용은 outbox 의 message 에서 줄을 그대로 가져온다 — 새 문장을 짓거나 줄을 자르지 않는다.
키는 sw.js 가 읽는 title·body·url 과 같아야 한다.
로그·반환값에는 주소(endpoint)·키·이름을 넣지 않는다. 사라진 구독은 id 만 돌려준다.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brief.collect import macro                      # noqa: E402

TTL = 86400            # 하루 안에 못 받으면 의미가 없다
TIMEOUT = 20           # 멈춘 푸시 서버 하나가 뒤의 메일 발송·기록까지 막지 않게
GONE_CODES = (404, 410)
_NUMBERED = re.compile(r"\d+\.\s")


class PushGone(Exception):
    """구독 주소가 만료됐다(404/410)."""


def push_content(message: str, date: str) -> dict:
    lines = [x.strip() for x in message.splitlines() if x.strip()]
    title = lines[0] if lines else "경제 브리핑"
    body = next((x for x in lines[1:] if _NUMBERED.match(x)), "")
    if not body and len(lines) > 1:
        body = lines[1]
    return {"title": title, "body": body, "url": f"/r/{date}"}


def configured() -> bool:
    return bool(macro._load_env().get("VAPID_PRIVATE_KEY", "").strip())


def _push(subscription: dict, data: str, vapid_key: str, vapid_sub: str) -> None:
    """실제 전송 한 건. 테스트는 이 함수를 바꿔 끼운다(네트워크 없음)."""
    # pywebpush 는 여기서만 불러온다 — 설치 안 된 환경에서도 나머지 코드가 돌게
    from pywebpush import WebPushException, webpush      # noqa: PLC0415
    try:
        webpush(subscription_info=subscription, data=data, vapid_private_key=vapid_key,
                vapid_claims={"sub": vapid_sub}, ttl=TTL, timeout=TIMEOUT)
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in GONE_CODES:
            raise PushGone() from None
        raise RuntimeError(f"HTTP {status}") from None


def send_all(recipients: list[dict], content: dict) -> tuple[int, list[str], list[str]]:
    """(보낸 수, 사라진 id, 문제). 한 명의 실패가 나머지를 막지 않는다."""
    env = macro._load_env()
    key = env.get("VAPID_PRIVATE_KEY", "").strip()
    sub = env.get("VAPID_SUBJECT", "").strip() or "mailto:contact@sejulbrief.com"
    data = json.dumps(content, ensure_ascii=False)
    sent, gone, problems = 0, [], []
    for r in recipients:
        if not r.get("push"):
            continue
        try:
            _push(r["push"], data, key, sub)
            sent += 1
        except PushGone:
            gone.append(r["id"])
        except Exception as exc:                          # noqa: BLE001
            # 예외 문자열에 주소가 들어갈 수 있어 종류만 남긴다
            problems.append(f"푸시 실패({type(exc).__name__})")
    return sent, gone, problems

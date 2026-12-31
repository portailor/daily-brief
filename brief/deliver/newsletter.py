"""구독자 메일 발송 (Resend HTTP API).

사람마다 열쇠가 붙은 링크가 달라 한 통씩 보낸다. 본문은 mailer.build_html 그대로,
맨 아래에 구독 취소 링크만 덧붙인다. 로그·반환값에 주소·열쇠를 넣지 않는다.
"""
from __future__ import annotations

import html as html_mod
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brief.collect import macro                      # noqa: E402
from brief.deliver import mailer, subscribers        # noqa: E402

API = "https://api.resend.com/emails"
FROM = "세줄브리프 <contact@sejulbrief.com>"   # worker/src/email.ts 와 같게
TIMEOUT = 20
UNSUB_URL = "https://sejulbrief.com/unsubscribe?t={}"


def configured() -> bool:
    return bool(macro._load_env().get("RESEND_API_KEY", "").strip())


def _with_footer(page: str, unsub: str) -> str:
    foot = (f'<p style="text-align:center;font-size:12px;color:#888;margin:24px 0">'
            f'<a href="{html_mod.escape(unsub)}" style="color:#888">구독 취소</a></p>')
    i = page.lower().rfind("</body>")
    return page[:i] + foot + page[i:] if i != -1 else page + foot


def send_all(recipients: list[dict], message: str, date: str,
             payload: dict) -> tuple[int, list[str]]:
    """(보낸 수, 문제). 한 통의 실패가 나머지를 막지 않는다."""
    api_key = macro._load_env().get("RESEND_API_KEY", "").strip()
    sent, problems = 0, []
    for r in recipients:
        if not r.get("email"):
            continue
        token = r.get("unsubscribe_token")
        if not token:
            # 취소 링크 없는 메일은 보내지 않는다
            problems.append("메일 건너뜀(취소 링크 없음)")
            continue
        try:
            # 본문 만들기도 안에 둔다: 한 사람 렌더 오류가 나머지 메일을 막지 않게
            unsub = UNSUB_URL.format(token)
            link = subscribers.report_link(date, r.get("key"))
            page = _with_footer(mailer.build_html(message, link, payload), unsub)
            text = f"{mailer.plain_text(message, payload)}\n\n전체 브리핑: {link}\n\n구독 취소: {unsub}"
            body = {"from": FROM, "to": [r["email"]], "subject": (payload or {}).get("subject") or f"경제 브리핑 {date}",
                    "html": page, "text": text,
                    "headers": {"List-Unsubscribe": f"<{unsub}>",
                                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}}
            res = requests.post(API, json=body, timeout=TIMEOUT,
                                headers={"Authorization": f"Bearer {api_key}"})
            if 200 <= res.status_code < 300:
                sent += 1
            else:
                problems.append(f"메일 실패(HTTP {res.status_code})")
        except Exception as exc:                          # noqa: BLE001
            problems.append(f"메일 실패({type(exc).__name__})")
    return sent, problems

"""브리핑을 이메일로도 보낸다.

파일 이름이 mailer 인 이유: email.py 로 두면 표준 라이브러리 email 을 가려
직접 실행할 때 import 가 자기 자신으로 돌아온다 (html.py, calendar.py 와 같은 함정).

카카오톡 친구 발송은 카카오가 검수받지 않은 앱을 막아 두어, 받는 사람이
카카오디벨로퍼스 개발자 계정을 만들고 팀원 초대를 수락해야만 가능하다.
브리핑 하나 받자고 시킬 일이 아니라서 이메일 경로를 따로 둔다.
받는 사람은 가입할 것이 없고, 주소만 있으면 된다.

메일은 짧게 간다. 꽉 채운 세 문장 + 링크.
전체 표는 넣지 않는다 — 링크를 누르면 어차피 다 보인다(동화님 피드백).
문장은 render/mail_text.py 가 만든다 — 이미 계산된 값을 틀에 옮겨 담을 뿐이다.

  SMTP_HOST / SMTP_PORT   기본값은 Gmail
  SMTP_USER               보내는 주소
  SMTP_PASS               Gmail '앱 비밀번호' 16자리. 계정 비밀번호가 아니다.
  MAIL_TO                 받는 사람. 쉼표로 여러 명.
"""
from __future__ import annotations

import html
import smtplib
import sys
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from brief.collect import policy_news  # noqa: E402
from brief.collect.macro import _load_env  # noqa: E402
from brief.render import mail_text, story as story_mod  # noqa: E402

DEFAULT_HOST = "smtp.gmail.com"
DEFAULT_PORT = 465

UP, DOWN = "#d64545", "#2f6fd6"
NEWS_HEAD = {"press": "지금 많이 다뤄지는 경제 뉴스", "policy": "정부가 발표한 경제 소식 (정책브리핑)"}


def _kind(payload: dict | None) -> str:
    return "policy" if (payload or {}).get("news_kind") == "policy" else "press"

# ── 메일 호환 원칙 ───────────────────────────────────────────
# 받는 사람이 Gmail·네이버·다음·Outlook 어느 것을 쓸지 모른다. 이 중 가장 좁은
# 쪽에 맞춘다: 레이아웃은 전부 <table>, 스타일은 전부 인라인, 색은 bgcolor
# 속성을 함께 준다. SVG·스크립트·flex·class·외부 CSS 는 쓰지 않는다
# (Gmail 은 SVG 를 지우고, 네이버·Outlook 은 flex 를 무시한다).


def recipients() -> list[str]:
    raw = _load_env().get("MAIL_TO", "")
    return [a.strip() for a in raw.replace(";", ",").split(",") if a.strip()]


def mail_lines(message: str, payload: dict | None) -> list[str]:
    return (payload or {}).get("mail_lines") or mail_text.from_message(message)


def plain_text(message: str, payload: dict | None) -> str:
    """HTML 을 못 보여주는 메일 앱용. 본문과 같은 문장을 쓴다."""
    first = (message.strip().splitlines() or ["경제 브리핑"])[0].strip()
    if (payload or {}).get("story"):
        today = payload.get("today")
        return "\n\n".join([first, *(f"{i}. {x['head']}\n{x['text']}"
                                     for i, x in enumerate(payload["story"], 1)),
                            *([f"오늘 볼 것: {today['text']}"] if today else [])])
    lines = mail_lines(message, payload)
    news = [f"· {n['title']} ({_news_from(n)})\n  {n['url']}" for n in (payload or {}).get("news") or []]
    tail = [NEWS_HEAD[_kind(payload)] + "\n" + "\n".join(news)] if news else []
    if not lines:
        return "\n\n".join([message, *tail])
    return "\n\n".join([message.strip().splitlines()[0].strip(),
                        *(f"{i}. {x}" for i, x in enumerate(lines, 1)), *tail])


def _sentences(lines: list[str]) -> str:
    rows = []
    for i, x in enumerate(lines, 1):
        rows.append(
            f'<tr><td width="26" valign="top" style="width:26px;padding:18px 0 0 0;font-size:16px;'
            f'font-weight:bold;color:#2563eb;line-height:1.8">{i}</td>'
            f'<td valign="top" style="padding:18px 0 0 0;font-size:16px;color:#1f2328;'
            f'line-height:1.8;word-break:keep-all">{mail_text.colored(x, UP, DOWN)}</td></tr>')
    return (f'<tr><td><table width="100%" cellpadding="0" cellspacing="0" border="0">'
            f'{"".join(rows)}</table></td></tr>')


def _news_from(n: dict) -> str:
    return " ".join(x for x in (n["source"], n.get("when")) if x)


def _news(items: list[dict], kind: str) -> str:
    """AI 가 쓴 글이 없는 날 덧붙이는 소식. 제목은 원문 그대로, 누르면 원문."""
    if not items:
        return ""
    rows = "".join(
        f'<div style="padding-top:10px;font-size:16px;line-height:1.6">'
        f'<a href="{html.escape(n["url"])}" target="_blank" style="color:#1f2328;text-decoration:underline">'
        f'{html.escape(n["title"])}</a> '
        f'<span style="font-size:12px;color:#9ca3af">{html.escape(_news_from(n))}</span></div>' for n in items)
    note = ("제목은 언론사가 쓴 그대로이고, 누르면 기사로 갑니다." if kind == "press" else
            f'출처: <a href="{policy_news.COPYRIGHT}" style="color:#9ca3af">대한민국 정책브리핑</a>'
            f' · 제목을 누르면 원문으로 갑니다.')
    return (f'<tr><td style="padding:24px 0 0 0;word-break:keep-all">'
            f'<div style="font-size:15px;font-weight:bold;color:#2563eb">{NEWS_HEAD[kind]}</div>'
            f'{rows}<div style="padding-top:8px;font-size:12px;color:#9ca3af">'
            f'{note}</div></td></tr>')


def _links(x: dict) -> str:
    return " · ".join(f'<a href="{html.escape(u)}" style="color:#9ca3af">{html.escape(n)}</a>'
                      for n, u in story_mod.sources(x))


def _story(items: list[dict], today: dict | None = None) -> str:
    """검사를 통과한 풀어 쓴 세 줄. 글은 AI 가 쓴 것이라 빠짐없이 escape 한다."""
    rows = []
    for i, x in enumerate(items, 1):
        rows.append(
            f'<tr><td style="padding:22px 0 0 0;color:#1f2328;word-break:keep-all">'
            f'<div style="font-size:17px;font-weight:bold;line-height:1.5">'
            f'<span style="color:#2563eb">{i}.</span> {html.escape(x["head"])}</div>'
            f'<div style="padding-top:6px;font-size:16px;line-height:1.8">{html.escape(x["text"])}</div>'
            f'<div style="padding-top:4px;font-size:12px;color:#9ca3af">근거 기사: {_links(x)}</div></td></tr>')
    if today:
        rows.append(
            f'<tr><td style="padding:24px 0 0 0"><table width="100%" cellpadding="0" cellspacing="0" '
            f'border="0"><tr><td bgcolor="#eef4ff" style="background:#eef4ff;padding:12px 14px;'
            f'color:#1f2328;word-break:keep-all"><div style="font-size:15px;line-height:1.7">'
            f'<b style="color:#2563eb">오늘 볼 것</b>&nbsp; {html.escape(today["text"])}</div>'
            f'<div style="padding-top:2px;font-size:12px;color:#9ca3af">근거: {_links(today)}</div>'
            f'</td></tr></table></td></tr>')
    return (f'<tr><td><table width="100%" cellpadding="0" cellspacing="0" border="0">'
            f'{"".join(rows)}</table></td></tr>')


def build_html(message: str, link: str | None, payload: dict | None) -> str:
    """꽉 채운 세 문장. 표·그래프는 12/30 동화님 요청으로 뺐다(필요하면 git 기록에서 되살린다)."""
    first = [x.strip() for x in message.splitlines() if x.strip()]
    title = first[0] if first else "경제 브리핑"
    story = (payload or {}).get("story")
    body = _story(story, payload.get("today")) if story else (
        _sentences(mail_lines(message, payload)) + _news((payload or {}).get("news") or [], _kind(payload)))
    made = ("위에 적은 기사를 바탕으로 AI가 정리했습니다. " if story
            else "한국거래소 · 야후 파이낸스 시세로 자동 작성했습니다. ")

    button = ""
    if link:
        button = (
            f'<tr><td style="padding:24px 0 0 0">'
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td align="center" bgcolor="#2563eb" style="background:#2563eb;padding:13px 0">'
            f'<a href="{html.escape(link)}" target="_blank" style="color:#ffffff;'
            f'font-size:15px;font-weight:bold;text-decoration:none">전체 브리핑 보기 →</a>'
            f'</td></tr></table>'
            f'<div style="padding-top:6px;font-size:11.5px;color:#9ca3af;text-align:center">'
            f'전체 지표 · 시가총액 상위 · 공시와 뉴스 · 오늘의 시사상식</div></td></tr>')

    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:0;background:#f4f5f7">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#f4f5f7">'
        '<tr><td align="center" style="padding:18px 10px">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#ffffff" '
        'style="max-width:520px;background:#ffffff;font-family:\'Malgun Gothic\','
        '\'Apple SD Gothic Neo\',sans-serif;line-height:1.6">'
        '<tr><td style="padding:22px 20px 20px 20px">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0">'
        f'<tr><td style="padding-bottom:10px;border-bottom:2px solid #1f2328;font-size:17px;'
        f'font-weight:bold;color:#1f2328">{html.escape(title)}</td></tr>'
        + body
        + button
        + '<tr><td style="padding-top:18px;font-size:11px;color:#9ca3af;line-height:1.55">'
          f'{made}전망이나 추천은 없으며, 투자 판단의 책임은 본인에게 있습니다.</td></tr>'
        '</table></td></tr></table>'
        '</td></tr></table></body></html>')


def send(message: str, link: str | None = None, payload: dict | None = None,
         subject: str | None = None) -> tuple[list[str], str]:
    """(보낸 주소들, 문제 설명). 설정이 없으면 조용히 건너뛴다."""
    env = _load_env()
    to = recipients()
    user, password = env.get("SMTP_USER", ""), env.get("SMTP_PASS", "")
    if not to:
        return [], ""
    if not user or not password:
        return [], "SMTP_USER / SMTP_PASS 가 설정되지 않았습니다"

    msg = EmailMessage()
    msg["Subject"] = subject or "오늘의 경제 브리핑"
    msg["From"] = formataddr(("경제 브리핑", user))
    msg["To"] = ", ".join(to)
    msg.set_content(plain_text(message, payload) + (f"\n\n전체 브리핑: {link}" if link else ""))
    msg.add_alternative(build_html(message, link, payload), subtype="html")

    host = env.get("SMTP_HOST", DEFAULT_HOST)
    port = int(env.get("SMTP_PORT", DEFAULT_PORT))
    try:
        with smtplib.SMTP_SSL(host, port, timeout=30) as s:
            s.login(user, password)
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        return [], ("로그인 거부 — Gmail 이라면 계정 비밀번호가 아니라 "
                    "'앱 비밀번호' 16자리를 SMTP_PASS 에 넣어야 합니다")
    except Exception as exc:                                  # noqa: BLE001
        return [], f"{type(exc).__name__}: {str(exc)[:120]}"
    return to, ""


if __name__ == "__main__":
    import json

    box_path = ROOT / "data" / "outbox.json"
    if len(sys.argv) > 1 and sys.argv[1] == "preview" and box_path.exists():
        box = json.loads(box_path.read_text(encoding="utf-8"))
        out = ROOT / "data" / "mail_preview.html"
        out.write_text(build_html(box["message"], box.get("link"), box), encoding="utf-8")
        print(f"미리보기 저장: {out}")
        sys.exit(0)

    from datetime import datetime
    sent, problem = send(
        "✅ 경제 브리핑 연결 테스트\n\n"
        f"{datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        "이 메일이 보이면 발송 경로가 정상입니다.\n"
        "내일 아침부터 매일 브리핑이 도착합니다.",
        link="https://portailor.github.io/daily-brief/",
        subject="경제 브리핑 연결 테스트")
    if sent:
        print(f"✓ 발송: {', '.join(sent)}")
    elif problem:
        print(f"✗ {problem}", file=sys.stderr)
        sys.exit(1)
    else:
        print("config/.env 의 MAIL_TO 에 받는 주소를 넣으세요.", file=sys.stderr)
        sys.exit(1)

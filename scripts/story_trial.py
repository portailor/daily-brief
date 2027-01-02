"""풀어 쓴 세 줄 시험 발송 — 동화님께만 (12/30 동화님: 며칠 지켜본 뒤 구독자 메일에 넣는다).

.github/workflows/story-trial.yml 이 부른다. 구독자가 한 명(동화님)이 아니면 아무것도 보내지 않는다.
실행 기록은 공개이므로 글 내용·주소·열쇠를 찍지 않는다.

  python scripts/story_trial.py <글.json> <리포트.html>          검사하고 보낸다
  python scripts/story_trial.py <글.json> <리포트.html> --check  검사만
  (리포트.html 대신 data/basis.json 을 줘도 된다)
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from brief import clock                                      # noqa: E402
from brief.render import mail_text, story                    # noqa: E402

NAMES = {"코스피": "KOSPI", "코스닥": "KOSDAQ", "S&P 500": "SPX", "나스닥": "NASDAQ"}
REPORT = "https://portailor.github.io/daily-brief/{}.html"


def read_report(page: str, day: str) -> tuple[dict[str, float], str, str]:
    """이미 나간 리포트에서 (등락률, 한국 기준일, 미국 기준일)."""
    changes = {}
    for n, c in re.findall(r'tile-name">([^<]+)</div>.*?tile-chg[^>]*>([^<]+)<', page, flags=re.S):
        n, v = n.replace("&amp;", "&").strip(), mail_text._pct(c)
        if n in NAMES and v is not None:
            changes[NAMES[n]] = v
    m = re.search(r"한국 (\d+)/(\d+)\([^)]*\) · 미국 (\d+)/(\d+)\([^)]*\) 마감 기준", page)
    if not m:
        return changes, "", ""
    y, mon = int(day[:4]), int(day[5:7])

    def iso(a: str, b: str) -> str:
        return date(y - (int(a) > mon), int(a), int(b)).isoformat()     # 1월 초에 보는 12월 날짜
    return changes, iso(m[1], m[2]), iso(m[3], m[4])


def read_basis(path: Path, day: str) -> tuple[dict[str, float], str, str]:
    """리포트 대신 쪽지(data/basis.json)에서 같은 것을. 다른 날 것이면 빈 값."""
    n = json.loads(path.read_text(encoding="utf-8"))
    if n.get("date") != day:
        return {}, "", ""
    return n.get("changes") or {}, n.get("kr_date") or "", n.get("us_date") or ""


def main(argv: list[str]) -> int:
    path = Path(argv[0])
    day = path.stem
    data = json.loads(path.read_text(encoding="utf-8"))
    src = Path(argv[1])
    changes, kr, us = (read_basis(src, day) if src.suffix == ".json"
                       else read_report(src.read_text(encoding="utf-8"), day))
    if not (changes and kr and us):
        print("✗ 리포트에서 숫자를 읽지 못함")
        return 1
    bad = story.check(data, day, changes, kr, us)
    if data.get("unopened"):
        print("열지 못한 기사: " + ", ".join(data["unopened"]))
    print("검사 통과" if not bad else "검사에 걸림: " + ", ".join(bad))
    if data.get("today_dropped"):
        print("오늘 볼 것은 뺌: " + data["today_dropped"])
    if "--check" in argv:
        return 1 if bad else 0

    from brief.deliver import newsletter, subscribers         # noqa: PLC0415
    recs = subscribers.recipients()
    if len(recs) != 1 or not recs[0].get("email"):
        print("✗ 받는 사람이 동화님 한 명이 아니라 보내지 않습니다")
        return 1
    subscribers.report_link = lambda d, key=None: REPORT.format(d)      # 시험 동안은 지금 쓰는 리포트로
    title = f"📊 {clock.label(day)} 경제 브리핑"
    if bad:
        payload = {"mail_lines": ["오늘 AI가 쓴 글이 검사에 걸려서 보내지 않았어요.",
                                  "걸린 이유: " + ", ".join(bad)]}
    else:
        payload = story.mail_parts(data)
    sent, problems = newsletter.send_all(recs, title, day, payload)
    print(f"시험 메일 {sent}통, 문제 {len(problems)}건")
    return 0 if sent == 1 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

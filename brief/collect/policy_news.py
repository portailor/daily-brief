"""정부가 발표한 경제 소식 세 개 — AI 가 쓴 글이 없는 날 메일에 제목과 링크로 넣는다 (2027-01-02 동화님).

  출처    대한민국 정책브리핑 정책뉴스. 공공데이터포털의 정식 API(data.go.kr 15095335, 기존 DATA_GO_KR_KEY).
          공공누리 제1유형이라 출처를 밝히면 쓸 수 있다. 사이트는 해외에 있는 GitHub 컴퓨터에서 열리지 않는다.
  고르기  경제를 맡은 부처의 글만, 최근 사흘, 우리가 다루는 주제(물가·수출·금리…)를 먼저, 주제마다 하나
  빼는 것 말머리([ ])가 붙은 글, 해명·설명 자료

지금은 언론사 기사(top_news.py)를 쓰고, 이것은 settings.yaml subscribers.mail_news 를 policy 로 바꾸면 쓴다.
언론사 RSS 는 개인·비상업 용도로만 허용되어(2027-01-02 확인) 공개 구독을 열면 이쪽으로 바꾼다.
제목은 고치지 않는다. 요약하지 않는다.
"""
from __future__ import annotations

import html
import re
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from brief import clock                            # noqa: E402

API = "https://apis.data.go.kr/1371000/policyNewsService2/policyNewsList2"
VIEW = "https://www.korea.kr/news/policyNewsView.do?newsId={}"
COPYRIGHT = "https://www.korea.kr/guide/copyRight.do"     # 링크할 때 함께 걸어 달라고 한다
DAYS = 3
COUNT = 3
DEPTS = ("재정경제부", "기획예산처", "산업통상부", "국토교통부", "금융위원회", "공정거래위원회", "국가데이터처",
         "중소벤처기업부", "국세청", "관세청", "고용노동부", "기후에너지환경부", "한국은행")
TOPICS = {
    "금융": r"금리|증시|주식|채권|환율|외환|금융|대출|가계부채|연금|예금|보험",
    "에너지": r"유가|원유|휘발유|경유|기름값|석유|가스|전기요금|에너지",
    "무역": r"수출|수입|무역|관세|통상|경상수지",
    "경기": r"물가|성장률|경기(?!도|장|력)|고용|실업|취업|일자리|내수|소비|예산|민생",
    "부동산": r"부동산|집값|아파트|전세|월세|주택|분양|청약",
    "세금": r"세금|세제|소득세|공제|비과세",
    "산업": r"반도체|배터리|자동차|조선|인공지능|AI",
}
SKIP = re.compile(r"^\s*\[|\(설명\)|\(해명\)|\.\.\.$")


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse(xml: str) -> list[dict]:
    """새 글이 먼저 오게. 항목 이름은 포털 문서의 것 (Title, ApproveDate, MinisterCode, OriginalUrl, NewsItemId)."""
    out = {}
    for it in ET.fromstring(xml).iter("NewsItem"):
        nid, title = (it.findtext("NewsItemId") or "").strip(), _text(it.findtext("Title") or "")
        try:
            at = datetime.strptime((it.findtext("ApproveDate") or "").strip(), "%m/%d/%Y %H:%M:%S")
        except ValueError:
            continue
        if not (nid and title):
            continue
        url = (it.findtext("OriginalUrl") or "").strip()
        out[nid] = {"title": title, "url": url if url.startswith("https://www.korea.kr/") else VIEW.format(nid),
                    "source": _text(it.findtext("MinisterCode") or ""), "day": at.date(), "at": at}
    return sorted(out.values(), key=lambda x: x["at"], reverse=True)


def pick(items: list[dict], today: date) -> list[dict]:
    ok = [x for x in items if timedelta(0) <= today - x["day"] <= timedelta(days=DAYS)
          and any(d in x["source"] for d in DEPTS) and not SKIP.search(x["title"])]
    topics = [{n for n, pat in TOPICS.items() if re.search(pat, x["title"])} for x in ok]
    got, used = [], set()
    for i in sorted(range(len(ok)), key=lambda i: (not topics[i], today - ok[i]["day"])):      # 같으면 목록 순서
        if topics[i] & used:
            continue
        used |= topics[i]
        x = ok[i]
        got.append({"title": x["title"], "url": x["url"], "source": x["source"],
                    "when": f"{x['day'].month}/{x['day'].day}"})
        if len(got) == COUNT:
            break
    return got


def _day(day: date, key: str) -> str:
    d = f"{day:%Y%m%d}"
    res = requests.get(API, params={"serviceKey": key, "startDate": d, "endDate": d}, timeout=15)
    if res.status_code != 200:                   # 주소에 키가 들어 있어 raise_for_status 의 문구를 쓰지 않는다
        raise RuntimeError(f"HTTP {res.status_code}")
    res.encoding = "utf-8"
    return res.text


def _pages(today: date) -> list[str]:
    from brief.collect.macro import _load_env
    key = _load_env().get("DATA_GO_KR_KEY", "")
    if not key:
        return []
    with ThreadPoolExecutor(DAYS + 1) as pool:
        return list(pool.map(lambda n: _day(today - timedelta(days=n), key), range(DAYS + 1)))


def collect(today: date | None = None) -> list[dict]:
    today = today or clock.today_kst()
    return pick([x for page in _pages(today) for x in parse(page)], today)


if __name__ == "__main__":
    for n in collect():
        print(n["when"], n["source"], "|", n["title"], "|", n["url"])

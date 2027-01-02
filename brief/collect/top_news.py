"""오늘의 주요 경제 기사 세 개 — AI 가 쓴 글이 없는 날 메일에 제목과 원문 링크로 넣는다 (2027-01-02 동화님).

  출처    큰 언론사 경제면 RSS (연합뉴스·뉴시스·매일경제·한국경제·조선·동아·경향·SBS)
  고르기  같은 소식을 다룬 언론사가 많은 순서. 두 곳 이상이 다룬 것만, 주제마다 하나씩 최대 세 개
  빼는 것 신년사·칼럼·인터뷰·광고성 글, 말머리([ ])가 붙은 연재, 말줄임표로 잘린 제목

동화님과 친구 몇 명만 받는 동안 쓴다(2027-01-02 동화님 결정). 언론사 RSS 는 개인·비상업 용도로만 허용되므로,
공개 구독을 열거나 돈을 받게 되면 settings.yaml subscribers.mail_news 를 policy 로 바꾼다.

제목은 고치지 않고 그대로 쓴다. 요약하지 않는다 — 자동 요약은 틀릴 수 있다.
"""
from __future__ import annotations

import html
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from brief.clock import KST                        # noqa: E402

WINDOW = timedelta(hours=24)
COUNT = 3
MIN_OUTLETS = 2
# 브리핑이 다루는 주제. 여기 안 걸리는 기사(신차 가격, 기업 행사 등)는 많이 다뤄도 넣지 않는다.
TOPICS = {
    "증시": r"코스피|코스닥|증시|나스닥|S&P|다우지수|외국인 (순)?매[수도]",
    "금리": r"금리|연준|FOMC|국채|통화정책",
    "환율": r"(?<![전교])환율|원화|강달러|약달러|달러화|(?<![0-9억만조천백])\s?달러(?! ?(규모|투자))|엔화|위안화",
    "에너지": r"유가|원유|휘발유|휘발윳값|경유 |기름값|OPEC|LNG|천연가스",
    "무역": r"수출|무역|관세|통상|경상수지",
    "경기": r"물가|GDP|성장률|경기(?!도|장|력)|고용|실업|취업자|내수|소비심리|예산|추경",
    "부동산": r"부동산|집값|아파트|아파트값|전세|전셋값|월세|주택|미분양|청약",
    "돈 관리": r"대출|주담대|가계부채|세제|세금|稅|연금|예금",
    "반도체": r"반도체|HBM|파운드리|메모리",
    "코인": r"비트코인|가상자산|코인 ",
}
SAME = 0.34          # 이만큼 닮으면 같은 소식
RELATED = 0.20       # 이미 고른 것과 이만큼만 닮아도 뺀다 — 세 개가 서로 다른 이야기가 되게
UA = {"User-Agent": "Mozilla/5.0 (daily-brief; news digest)"}
FEEDS = [("연합뉴스", "https://www.yna.co.kr/rss/economy.xml"),
         ("연합뉴스", "https://www.yna.co.kr/rss/market.xml"),
         ("뉴시스", "https://www.newsis.com/RSS/economy.xml"),
         ("매일경제", "https://www.mk.co.kr/rss/30100041/"),
         ("한국경제", "https://www.hankyung.com/feed/economy"),
         ("한국경제", "https://www.hankyung.com/feed/finance"),
         ("조선일보", "https://www.chosun.com/arc/outboundfeeds/rss/category/economy/?outputType=xml"),
         ("동아일보", "https://rss.donga.com/economy.xml"),
         ("경향신문", "https://www.khan.co.kr/rss/rssdata/economy_news.xml"),
         ("SBS", "https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=02&plink=RSSREADER")]
# 제목으로 내보내지 않을 것. 묶음 세기에는 쓴다(연재 말머리가 붙어도 같은 소식이면 한 곳으로 친다).
NOT_TITLE = re.compile(r"^\s*[\[<【(]|[\])】>]\s*$|\.\.\.|…\s*$|\?|특가|할인|초특가|만원대|단독")
# 여러 언론사가 받아쓰는 보도자료라 '많이 다룬 순서'를 속이는 것 — 아예 뺀다.
NOISE = re.compile(r"신년사|취임|인사\]|부고|기고|칼럼|사설|인터뷰|포토|헤드라인|캘린더|운세|로또")


def _clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(html.unescape(re.sub(r"<[^>]+>", "", s or "")))).strip()


def _when(item) -> datetime | None:
    raw = item.findtext("pubDate") or item.findtext("{http://purl.org/dc/elements/1.1/}date")
    for parse in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            at = parse((raw or "").strip())
            return (at if at.tzinfo else at.replace(tzinfo=KST)).astimezone(KST)
        except (TypeError, ValueError):
            continue
    return None


def _feed(src: tuple[str, str]) -> list[dict]:
    """한 곳이 안 열려도 나머지로 고른다. 시각이 없는 기사는 오늘 것인지 알 수 없어 뺀다."""
    name, url = src
    try:
        res = requests.get(url, headers=UA, timeout=15)
        res.raise_for_status()
        items = ET.fromstring(res.content).findall(".//item")
    except Exception:                                     # noqa: BLE001
        return []
    return [{"title": t, "url": u, "source": name, "at": at} for i in items
            if (t := _clean(i.findtext("title"))) and (at := _when(i))
            and (u := (i.findtext("link") or "").strip()).startswith(("http://", "https://"))]


def _grams(title: str) -> set[str]:
    words = re.findall(r"[0-9A-Za-z가-힣]+", re.sub(r"\[[^\]]*\]", " ", title.lower()))
    return {w[i:i + 2] for w in words for i in range(len(w) - 1)}


def pick(articles: list[dict], now: datetime) -> list[dict]:
    arts = [a for a in articles if timedelta(0) <= now - a["at"] <= WINDOW and not NOISE.search(a["title"])]
    grams = [_grams(a["title"]) for a in arts]
    seen = Counter(g for s in grams for g in s)
    weight = {g: math.log((len(arts) + 1) / n) for g, n in seen.items()}      # 흔한 말은 가볍게

    def size(s: set[str]) -> float:
        return sum(weight[g] for g in s)

    def like(i: int, j: int) -> float:
        return size(grams[i] & grams[j]) / max(1e-9, min(size(grams[i]), size(grams[j])))

    groups = [[j for j in range(len(arts)) if j == i or like(i, j) >= SAME] for i in range(len(arts))]
    outlets = [len({arts[j]["source"] for j in g}) for g in groups]
    order = sorted((i for i in range(len(arts)) if outlets[i] >= MIN_OUTLETS and not NOT_TITLE.search(arts[i]["title"])),
                   key=lambda i: (outlets[i], arts[i]["source"] == "연합뉴스", arts[i]["at"]), reverse=True)
    got: list[int] = []
    used: set[str] = set()
    for i in order:
        topics = {n for n, pat in TOPICS.items() if re.search(pat, arts[i]["title"])}
        if topics and not topics & used and all(like(i, j) < RELATED and j not in groups[i] for j in got):
            got.append(i)
            used |= topics
        if len(got) == COUNT:
            break
    return [{"title": arts[i]["title"], "url": arts[i]["url"], "source": arts[i]["source"],
             "outlets": outlets[i]} for i in got]


def collect(now: datetime | None = None) -> list[dict]:
    with ThreadPoolExecutor(6) as pool:
        arts = [a for part in pool.map(_feed, FEEDS) for a in part]
    return pick(arts, now or datetime.now(KST))


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=1))

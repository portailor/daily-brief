"""AI 글이 없는 날 메일에 넣는 주요 기사 — 많이 다룬 순서, 주제마다 하나, 제목은 그대로."""
from datetime import datetime, timedelta

import run
from brief.clock import KST
from brief.collect import theme_news, top_news
from brief.deliver import mailer

NOW = datetime(2027, 1, 4, 7, 20, tzinfo=KST)


def art(title, source, hours=1, url=None):
    return {"title": title, "source": source, "url": url or f"https://x.kr/{source}/{abs(hash(title))}",
            "at": NOW - timedelta(hours=hours)}


EXPORT = [art("작년 수출 역대 최대 1조1931억달러", "동아일보"), art("작년 수출 1조1931억달러 역대 최대 세계 4위", "연합뉴스"),
          art("[속보] 수출 1조1931억달러 역대 최대", "SBS")]
OIL = [art("트럼프 이란 공습에 국제유가 급등", "연합뉴스"), art("이란 공습 여파에 국제유가 급등", "뉴시스")]
OIL2 = [art("주유소 휘발유 가격 33주째 하락", "조선일보"), art("전국 주유소 휘발유 가격 33주 연속 하락", "연합뉴스")]
FILLER = [art(t, s) for t, s in [("서울 아파트 분양 물량 반토막", "경향신문"), ("은행 점포 줄폐쇄 가속", "한국경제"),
                                 ("카드사 연체율 관리 비상", "매일경제")]]


def titles(arts):
    return [x["title"] for x in top_news.pick(arts + FILLER, NOW)]


def test_most_covered_first_one_per_topic():
    got = titles(OIL + OIL2 + EXPORT)
    assert got[0] == "작년 수출 1조1931억달러 역대 최대 세계 4위"      # 세 곳이 다룸, 연합뉴스 제목
    assert got[1:] == ["트럼프 이란 공습에 국제유가 급등"] or got[1:] == ["전국 주유소 휘발유 가격 33주 연속 하락"]


def test_single_outlet_old_or_press_release_is_left_out():
    assert titles([art("금리 인상 전망 나왔다", "연합뉴스")]) == []
    assert titles([art("국제유가 급등 이란 공습", "연합뉴스", 30), art("이란 공습 국제유가 급등", "뉴시스", 30)]) == []
    assert titles([art(f"무역협회장 신년사 수출 도약 {s}", s) for s in ("연합뉴스", "뉴시스", "SBS")]) == []


def test_company_news_outside_our_topics_is_left_out():
    assert titles([art("테슬라 모델Y 가격 기습 인상", s) for s in ("연합뉴스", "뉴시스", "SBS")]) == []


def test_truncated_or_tagged_titles_are_not_shown():
    got = titles([art("이란 공습에 국제유가 급등...", "뉴시스"), art("[이란 공습] 국제유가 급등", "연합뉴스"),
                  art("이란 공습에 국제유가 급등", "SBS")])
    assert got == ["이란 공습에 국제유가 급등"]


def test_no_articles_is_fine():
    assert top_news.pick([], NOW) == []


def test_conversion_rate_is_not_exchange_rate():
    pat = next(p for n, p, _ in theme_news.THEMES if n == "환율")
    import re
    assert not re.search(pat, "AI 쇼핑파트너 구매전환율 2배") and re.search(pat, "원/달러 환율 하락")


NEWS = [{"title": "유가 <급등> & 하락", "url": "https://a.kr/?a=1&b=2", "source": "연합뉴스"}]


def test_mail_shows_headlines_only_without_story():
    page = mailer.build_html("제목\n1. 한 줄", "https://l", {"mail_lines": ["코스피 한 줄"], "news": NEWS})
    assert "유가 &lt;급등&gt; &amp; 하락" in page and 'href="https://a.kr/?a=1&amp;b=2"' in page and "연합뉴스" in page
    text = mailer.plain_text("제목", {"mail_lines": ["코스피 한 줄"], "news": NEWS})
    assert "유가 <급등> & 하락" in text and "https://a.kr/?a=1&b=2" in text
    assert "많이 다뤄지는" not in mailer.build_html("제목", None, {"mail_lines": ["한 줄"], "news": []})


def test_news_failure_never_stops_the_mail(monkeypatch):
    def boom():
        raise OSError("x")
    monkeypatch.setattr(top_news, "collect", boom)
    assert run._top_news() == {}

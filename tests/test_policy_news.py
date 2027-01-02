"""AI 글이 없는 날 메일에 넣는 정부 발표 — 경제 부처만, 최근 것만, 주제마다 하나, 제목은 그대로."""
import re
from datetime import date

import pytest

import run
from brief.collect import policy_news, theme_news
from brief.deliver import mailer

TODAY = date(2027, 1, 4)


def row(nid, title, when, dept, url=""):
    return (f"<NewsItem><NewsItemId>{nid}</NewsItemId><Title><![CDATA[{title}]]></Title><ApproveDate>{when}</ApproveDate>"
            f"<MinisterCode>{dept}</MinisterCode><OriginalUrl>{url}</OriginalUrl></NewsItem>")


def wrap(*rows):
    return f"<response><header><resultCode>0</resultCode></header><body>{''.join(rows)}</body></response>"


PAGE = wrap(
    row(5, "하사 월급 오른다…예산 확대", "01/04/2027 06:00:00", "국방부"),
    row(6, "[정책 바로보기] 물가 오른다?", "01/04/2027 06:00:00", "재정경제부"),
    row(3, "공공기관 이전 고시", "01/04/2027 05:00:00", "국토교통부"),
    row(2, "12월 수출입 동향 발표", "01/03/2027 09:00:00", "관세청"),
    row(1, "작년 수출 '역대 최대'…세계 4위 도약", "01/03/2027 14:42:00", "산업통상부", "http://evil.example/"),
    row(4, "휘발유 최고가격 해제", "01/02/2027 09:00:00", "산업통상부"),
    row(7, "소비자물가 2% 상승", "12/20/2026 09:00:00", "국가데이터처"),
    row(8, "날짜 없는 수출 소식", "", "산업통상부"))


def test_picks_recent_economy_items_one_per_topic():
    got = policy_news.pick(policy_news.parse(PAGE), TODAY)
    assert [x["title"] for x in got] == ["작년 수출 '역대 최대'…세계 4위 도약", "휘발유 최고가격 해제", "공공기관 이전 고시"]
    assert got[0] == {"title": "작년 수출 '역대 최대'…세계 4위 도약", "source": "산업통상부", "when": "1/3",
                      "url": "https://www.korea.kr/news/policyNewsView.do?newsId=1"}


def test_empty_day_gives_nothing():
    assert policy_news.pick(policy_news.parse(wrap()), TODAY) == []


NEWS = [{"title": "유가 <급등> & 하락", "url": "https://a.kr/?a=1&b=2", "source": "산업통상부", "when": "1/3"}]


def test_mail_shows_source_and_escapes():
    page = mailer.build_html("제목\n1. 한 줄", "https://l", {"mail_lines": ["코스피 한 줄"], "news": NEWS})
    assert "유가 &lt;급등&gt; &amp; 하락" in page and 'href="https://a.kr/?a=1&amp;b=2"' in page
    assert "산업통상부 1/3" in page and "대한민국 정책브리핑" in page and policy_news.COPYRIGHT in page
    text = mailer.plain_text("제목", {"mail_lines": ["코스피 한 줄"], "news": NEWS})
    assert "유가 <급등> & 하락" in text and "정책브리핑" in text
    assert "정부가 발표한" not in mailer.build_html("제목", None, {"mail_lines": ["한 줄"], "news": []})


def test_failure_never_stops_the_mail(monkeypatch):
    def boom():
        raise OSError("x")
    monkeypatch.setattr(policy_news, "collect", boom)
    assert run._policy_news() == {}


def test_conversion_rate_is_not_exchange_rate():
    pat = next(p for n, p, _ in theme_news.THEMES if n == "환율")
    assert not re.search(pat, "AI 쇼핑파트너 구매전환율 2배") and re.search(pat, "원/달러 환율 하락")


def test_key_never_appears_in_errors(monkeypatch):
    class Res:
        status_code = 403
    monkeypatch.setattr(policy_news.requests, "get", lambda *a, **k: Res())
    with pytest.raises(RuntimeError) as e:
        policy_news._day(TODAY, "비밀열쇠")
    assert "비밀열쇠" not in str(e.value)

"""메일 세 문장 — 숫자가 그대로 옮겨지는지, 재료가 없거나 날짜가 다를 때 틀린 말을 안 하는지."""
from __future__ import annotations

import copy
from datetime import date

from brief.collect.events import Event
from brief.deliver import mailer
from brief.interpret.weekly import WeekMove, WeekSummary
from brief.render import mail_text


def row(i, close, change, asof=""):
    return {"id": i, "close": close, "change": change, "asof": asof}


P = {
    "kr_date": "2026-10-01", "us_date": "2026-10-01",
    "dashboard": [row("KOSPI", "6,971.35", "+1.95%"), row("KOSDAQ", "894.29", "+4.48%"),
                  row("USDKRW", "1,356.84", "+0.47%"), row("SPX", "7,666.45", "+0.19%"),
                  row("NASDAQ", "26,871.60", "-0.04%"), row("WTI", "92.87", "+2.71%"),
                  row("GOLD", "4,202.30", "+0.37%")],
    "detail": {
        "kr": {"date": "2026-10-01",
               "foreign": {"buy": [{"name": "우리금융지주", "net_eok": 6381.3},
                                   {"name": "삼성전기", "net_eok": 12641.1}],
                           "sell": [{"name": "SK하이닉스", "net_eok": -2176.3},
                                    {"name": "삼성전자", "net_eok": -1988.5}]},
               "sectors": [{"name": "제약", "chg_pct": 2.89}, {"name": "화학", "chg_pct": -1.12}]},
        "us": {"date": "2026-10-01",
               "big": [{"name": "엔비디아", "chg_pct": 1.09}, {"name": "브로드컴", "chg_pct": -2.15}],
               "sectors": [{"name": "에너지", "chg_pct": 1.95}, {"name": "헬스케어", "chg_pct": -1.32}]}},
}


def test_three_full_sentences():
    assert mail_text.build(P) == [
        "10월 1일 코스피는 1.95% 오른 6,971.35, 코스닥은 4.48% 오른 894.29로 마감했고, "
        "원/달러 환율은 0.47% 오른 1,356.84원을 기록했습니다.",
        "외국인은 우리금융지주(6,381억 원)와 삼성전기(1.3조 원)를 가장 많이 사고 "
        "SK하이닉스(2,176억 원)와 삼성전자(1,988억 원)를 가장 많이 팔았으며, "
        "코스피 업종 등락률은 제약(+2.89%)이 가장 높고 화학(-1.12%)이 가장 낮았습니다.",
        "미국은 10월 1일 S&P 500이 0.19% 오른 7,666.45, 나스닥이 0.04% 내린 26,871.60으로 마감했고, "
        "등락률은 대형주 2곳 중 엔비디아(+1.09%)가 가장 높고 브로드컴(-2.15%)이 가장 낮았으며, "
        "업종 ETF 중 에너지(+1.95%)가 가장 높고 헬스케어(-1.32%)가 가장 낮았습니다.",
    ]


def test_detail_from_another_day_is_not_mixed_in():
    p = copy.deepcopy(P)
    p["detail"]["kr"]["date"] = "2026-09-30"
    text = " ".join(mail_text.build(p))
    assert "외국인" not in text and "제약" not in text
    assert "국제유가(WTI)는 배럴당 92.87달러로" in text          # 빈자리는 원자재로 채운다


def test_rate_from_another_day_is_left_out():
    p = copy.deepcopy(P)
    p["dashboard"][0]["asof"] = p["dashboard"][1]["asof"] = "9/30"
    assert "환율" not in mail_text.build(p)[0]


def test_missing_data_makes_no_broken_sentence():
    assert mail_text.build({"dashboard": [], "detail": {}}) == []
    p = {**P, "detail": {"kr": {"error": "x"}, "us": {"error": "x"}}}
    assert mail_text.build(p)[1].endswith("마감했습니다.")
    flat = {**P, "dashboard": [row("KOSPI", "6,971.35", "+0.00%"), row("KOSDAQ", "894.29", "—")]}
    assert mail_text.build(flat)[0] == "10월 1일 코스피는 변동 없는 6,971.35로 마감했습니다."


def test_particles():
    assert mail_text._j("S-Oil", "은/는") == "은" and mail_text._j("NAVER", "은/는") == "는"
    assert mail_text._j("삼성물산(우)", "을/를") == "을"


def test_weekly():
    w = WeekSummary(start=date(2026, 9, 21), end=date(2026, 9, 25), moves=[
        WeekMove("KOSPI", "코스피", 6800.1, -0.23, "index", 2),
        WeekMove("SPX", "S&P 500", 7600.0, 1.2, "index", 2),
        WeekMove("USDKRW", "원/달러", 1350.5, 0.5, "fx", 2)],
        flows=[{"market": "KOSPI", "total_eok": -12000.0}, {"market": "KOSDAQ", "total_eok": 300.0}])
    ev = [Event(date(2026, 9, 30), None, "소비자물가", "US", 3), Event(date(2026, 9, 29), None, "참고", "KR", 1)]
    got = mail_text.build_weekly({"week": w, "events": ev})
    assert got == [
        "지난주(9/21~9/25) 코스피는 0.23% 내린 6,800.10으로 한 주를 마쳤고, "
        "외국인은 코스피에서 1.2조 원을 순매도하고 코스닥에서 300억 원을 순매수했습니다.",
        "미국은 지난주 S&P 500이 1.20% 오른 7,600.00으로 마감했고, "
        "원/달러 환율은 한 주 동안 0.50% 오른 1,350.50원이 됐습니다.",
        "이번 주 주요 일정은 9/30(수) 미국 소비자물가입니다."]
    assert mail_text.build_weekly({"week": None}) == []


def test_html_has_sentences_and_no_chart():
    lines = mail_text.build(P)
    page = mailer.build_html("📊 10/2(금) 경제 브리핑\n\n1. 짧은 줄", "https://x/?k=1", {"mail_lines": lines})
    assert "우리금융지주(6,381억&nbsp;원)" in page and "짧은 줄" not in page
    assert "지수 · 환율 등락" not in page and "S&amp;P 500" in page
    assert '<b style="color:#d64545;white-space:nowrap">1.95% 오른</b>' in page
    assert '<b style="color:#2f6fd6;white-space:nowrap">-1.12%</b>' in page and '<b style="color:#2f6fd6;white-space:nowrap">0.04% 내린</b>' in page
    assert lines[1] in mailer.plain_text("제목\n\n1. 짧은 줄", {"mail_lines": lines})


def test_holiday_mail_uses_the_message_itself():
    msg = "📊 10/3(토) 경제 브리핑\n\n1. 휴장으로 새로 마감된 거래가 없습니다.\n2. 마지막 마감: 한국 10/1\n\n꼬리말"
    page = mailer.build_html(msg, None, {"mail_lines": None})
    assert "새로 마감된 거래가 없습니다." in page and "꼬리말" not in page

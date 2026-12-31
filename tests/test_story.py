"""AI 가 쓴 글의 검사기 — 틀린 글을 통과시키지 않는지가 핵심이다."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

import run
from brief.deliver import mailer
from brief.render import story

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import story_trial  # noqa: E402

U = "https://news.example.com/1"
Q = "삼성SDI 주식은 전날보다 11.89% 오른 47만500원에 마쳤고 코스피는 5238.44를 기록했다"
PAGE = "<p>머리말</p> 삼성SDI 주식은 전날보다 11.89% 오른  47만500원에 마쳤고 코스피는 5238.44를 기록했다. 끝"
ITEM = {"head": "배터리가 가장 뜨거웠어요",
        "text": "중국이 배터리 생산을 조절하겠다고 하자 넘쳐나던 물량이 줄 거라는 기대가 커졌어요. "
                "삼성SDI가 하루에 12% 가까이 뛰었고 코스피도 5,200선을 넘었어요.",
        "evidence": [{"name": "예시신문", "url": U, "quote": Q}]}
S = {"date": "2026-12-30", "mode": "daily", "kr_date": "2026-12-29", "us_date": "2026-12-29",
     "facts": {"KOSPI": "up", "SPX": "down"}, "items": [ITEM, ITEM, ITEM]}
C = {"KOSPI": 1.93, "KOSDAQ": 3.27, "SPX": -0.34, "NASDAQ": -0.61}


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(story.time, "sleep", lambda s: None)


def run_check(change=None, page=PAGE, changes=C):
    s = copy.deepcopy(S)
    if change:
        change(s)
    return s, story.check(s, "2026-12-30", changes, "2026-12-29", "2026-12-29", fetch=lambda u: page)


def test_good_story_passes_and_lists_checked_source():
    s, bad = run_check()
    assert bad == []
    assert story.sources(s["items"][0]) == [("예시신문", U)]


@pytest.mark.parametrize("change, why", [
    (lambda s: s.update(date="2026-12-29"), "날짜"),
    (lambda s: s.update(kr_date="2026-12-28"), "기준일"),
    (lambda s: s["items"].pop(), "세 개"),
    (lambda s: s["facts"].update(KOSPI="down"), "방향"),
    (lambda s: s.update(facts={}), "방향"),
    (lambda s: s["items"][0].update(text=ITEM["text"].replace("12%", "15%")), "숫자"),
    (lambda s: s["items"][0].update(text=ITEM["text"].replace("5,200", "5,300")), "숫자"),
    (lambda s: s["items"][0].update(text=ITEM["text"] + " 지금 사세요."), "표현"),
    (lambda s: s["items"][0].update(text=ITEM["text"] + "<script>"), "표현"),
    (lambda s: s["items"][0].update(text="짧다"), "길이"),
    (lambda s: s["items"][0].update(evidence=[]), "확인하지 못함"),
    (lambda s: s["items"][0]["evidence"][0].update(quote="기사에 없는 말을 근거라고 적어 놓은 문장입니다"), "기사에 없음"),
    (lambda s: s["items"].__setitem__(0, "글"), "형식"),
])
def test_wrong_story_is_rejected(change, why):
    _, bad = run_check(change)
    assert any(why in b for b in bad), bad


def test_unreadable_article_is_not_evidence():
    _, bad = run_check(page="")
    assert "1번 근거를 확인하지 못함" in bad


def test_article_is_retried_then_reported_by_host_only():
    calls = []

    def flaky(url):
        calls.append(url)
        if len(calls) < 3:
            raise OSError("HTTP 403")
        return PAGE
    s = copy.deepcopy(S)
    assert story.check(s, "2026-12-30", C, "2026-12-29", "2026-12-29", fetch=flaky) == []
    assert len(calls) == 3 and "unopened" not in s

    def blocked(url):
        raise OSError("HTTP 403")
    s = copy.deepcopy(S)
    assert story.check(s, "2026-12-30", C, "2026-12-29", "2026-12-29", fetch=blocked)
    assert s["unopened"] == ["news.example.com HTTP 403"]


def test_problem_text_never_contains_the_story():
    _, bad = run_check(lambda s: s["items"][0].update(text=ITEM["text"].replace("12%", "15%")))
    assert "삼성" not in " ".join(bad) and "15" not in " ".join(bad)


def test_rounding_only_goes_toward_less_detail():
    assert story._backed("12", ["11.89"]) and story._backed("5200", ["5238.44"])
    assert story._backed("11.8", ["11.89"]) and story._backed("11.9", ["11.89"])
    assert not story._backed("13", ["11.89"]) and not story._backed("11.88", ["11.89"])
    assert not story._backed("5100", ["5238.44"]) and not story._backed("1", ["1.4"])


@pytest.mark.parametrize("url", ["http://127.0.0.1/a", "http://169.254.169.254/latest", "file:///etc/passwd",
                                 "http://localhost/", "http://example.com:8080/"])
def test_internal_addresses_are_never_opened(url):
    assert not story._public(url)


def test_mail_shows_story_with_source_and_ai_notice():
    s, _ = run_check(lambda s: s["items"][0].update(head="A&B 이야기"))
    page = mailer.build_html("📊 12/30(수) 경제 브리핑\n\n1. 짧은 줄", "https://x/", {"story": s["items"]})
    assert "A&amp;B 이야기" in page and U in page and "AI가 정리했습니다" in page
    assert "짧은 줄" not in page and "야후" not in page
    assert "12% 가까이" in mailer.plain_text("제목", {"story": s["items"]})


def test_missing_or_bad_story_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "LOG_PATH", tmp_path / "run.log")
    box = {"brief_date": "2026-12-30", "kr_date": "2026-12-29", "us_date": "2026-12-29",
           "dashboard": [{"id": "KOSPI", "change": "+1.93%"}, {"id": "SPX", "change": "-0.34%"}]}
    assert run._story_parts(box) == {}
    d = tmp_path / "story" / "세줄브리프" / "stories"
    d.mkdir(parents=True)
    run._write_json(d / "2026-12-30.json", S)
    monkeypatch.setattr(story, "_check", lambda *a: ["걸림"])
    assert run._story_parts(box) == {}
    monkeypatch.setattr(story, "_check", lambda *a: [])
    assert len(run._story_parts(box)["story"]) == 3


TQ = "한국거래소는 연말 휴장일인 30일 증시를 열지 않는다고 밝혔다"
TODAY = {"text": "한국 증시는 연말 휴장이라 쉬어요.", "evidence": [{"name": "예시신문", "url": U, "quote": TQ}]}


def with_today(**kw):
    def change(s):
        s["today"] = {**copy.deepcopy(TODAY), **kw}
    return run_check(change, page=PAGE + TQ + "."
                     + "내년 1월 30일에는 새 물가 지표가 나올 예정이라고 했다. 29일에는 미국에서 다른 물가 지표 발표가 있었다고 전했다.")


def test_today_line_is_shown_when_article_names_the_day():
    s, bad = with_today()
    assert bad == [] and s["today"]["checked"] == [U]
    p = story.mail_parts(s)
    page = mailer.build_html("제목", "https://x/", p)
    assert "오늘 볼 것" in page and "연말 휴장이라" in page
    assert "오늘 볼 것: 한국 증시는" in mailer.plain_text("제목", p)


@pytest.mark.parametrize("kw, why", [
    ({"evidence": [{"name": "a", "url": U, "quote": "29일에는 미국에서 다른 물가 지표 발표가 있었다고 전했다. "}]}, "날짜"),
    ({"evidence": [{"name": "a", "url": U, "quote": "내년 1월 30일에는 새 물가 지표가 나올 예정이라고 했다"}]}, "날짜"),
    ({"evidence": []}, "날짜"),
    ({"evidence": [{"name": "a", "url": U, "quote": "기사에 없는 30일 일정을 근거라고 적은 문장입니다"}]}, "기사에 없음"),
    ({"text": "오후 9시에 한국 증시 소식이 나와요."}, "숫자"),
    ({"text": "오늘 주식을 꼭 사세요. 좋은 날이에요."}, "표현"),
    ({"text": "휴장"}, "길이"),
    ({"text": None}, "형식"),
])
def test_bad_today_line_is_dropped_but_story_still_goes(kw, why):
    s, bad = with_today(**kw)
    assert bad == [] and s["today"] is None and why in s["today_dropped"]
    page = mailer.build_html("제목", "https://x/", story.mail_parts(s))
    assert "오늘 볼 것" not in page and ITEM["head"] in page


def test_subject_is_the_lead_headline():
    s, _ = run_check()
    for i, x in enumerate(s["items"], 1):
        s["items"][i - 1] = {**x, "head": f"{i}번\n제목"}
    assert story.mail_parts(s)["subject"] == "2번 제목"
    assert story.mail_parts({**s, "lead": 3})["subject"] == "3번 제목"
    for wrong in (0, 9, "1", True, None):
        assert story.mail_parts({**s, "lead": wrong})["subject"] == "2번 제목"


def test_trial_reads_numbers_and_dates_from_report():
    page = ('<div class="basis-line">한국 12/31(목) · 미국 1/1(금) 마감 기준</div>'
            '<div class="tile-name">코스피</div><div class="tile-val num">1</div>\n<div class="tile-chg num up">+1.93%</div>'
            '<div class="tile-name">S&P 500</div><div class="tile-val num">1</div><div class="tile-chg num down">-0.34%</div>')
    assert story_trial.read_report(page, "2027-01-02") == (
        {"KOSPI": 1.93, "SPX": -0.34}, "2026-12-31", "2027-01-01")

"""글쓰기 작업에 건네는 쪽지 — 공개 저장소에 남으므로 리포트 내용은 넣지 않는다."""
import json
import re
import subprocess
import sys
from pathlib import Path

from brief.render import writer_note

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import story_trial  # noqa: E402

BOX = {
    "brief_date": "2027-01-04", "kr_date": "2026-12-30", "us_date": "2026-12-31", "is_new": True,
    "message": "비밀 메시지", "link": "https://sejulbrief.com/r/2027-01-04",
    "dashboard": [{"id": "KOSPI", "value": "4,321.00", "change": "+1.95%"}, {"id": "KOSDAQ", "change": "-0.40%"},
                  {"id": "SPX", "change": "+0.19%"}, {"id": "NASDAQ", "change": "0.00%"},
                  {"id": "USDKRW", "change": "+0.47%"}],
    "detail": {"kr": {"sectors": [{"name": "전기·전자", "chg_pct": 3.1}, {"name": "운수", "chg_pct": 0.5},
                                  {"name": "은행", "chg_pct": -2.2}],
                      "issues": [{"side": "up", "name": "삼성SDI", "chg_pct": 11.89},
                                 {"side": "down", "name": "어떤회사", "chg_pct": -9.0}]},
               "us": {"sectors": [{"name": "에너지", "chg_pct": 1.9}, {"name": "기술", "chg_pct": -0.7}]}},
}
THEMES = {"themes": [{"name": "반도체", "news": [{"title": "기사 제목", "url": "https://a.kr/1"},
                                              {"title": "다른 제목", "url": "https://a.kr/2"}]},
                     {"name": "관세", "news": [{"title": "또", "url": "https://a.kr/1"}]}]}


def test_note_has_what_the_writer_needs():
    n = writer_note.build(BOX, THEMES, "daily")
    assert (n["date"], n["kr_date"], n["us_date"], n["mode"], n["is_new"]) == \
        ("2027-01-04", "2026-12-30", "2026-12-31", "daily", True)
    assert n["changes"] == {"KOSPI": 1.95, "KOSDAQ": -0.4, "SPX": 0.19, "NASDAQ": 0.0}
    assert n["movers"]["kr_up"] == ["전기·전자", "운수", "삼성SDI"] and n["movers"]["kr_down"] == ["은행", "어떤회사"]
    assert n["movers"]["us_up"] == ["에너지"] and n["movers"]["us_down"] == ["기술"]
    assert n["news"] == ["https://a.kr/1", "https://a.kr/2"]


def test_note_leaks_no_report_text_links_or_levels():
    raw = json.dumps(writer_note.build(BOX, THEMES, "daily"), ensure_ascii=False)
    for s in ("비밀 메시지", "sejulbrief", "4,321", "11.89", "기사 제목"):
        assert s not in raw


def test_note_survives_missing_pieces():
    n = writer_note.build({"brief_date": "2027-01-04"}, {}, "weekly")
    assert n["changes"] == {} and n["news"] == [] and n["movers"]["kr_up"] == []


def test_trial_checker_reads_the_note_like_the_page(tmp_path):
    f = tmp_path / "basis.json"
    f.write_text(json.dumps(writer_note.build(BOX, THEMES, "daily")), encoding="utf-8")
    assert story_trial.read_basis(f, "2027-01-04") == (
        {"KOSPI": 1.95, "KOSDAQ": -0.4, "SPX": 0.19, "NASDAQ": 0.0}, "2026-12-30", "2026-12-31")
    assert story_trial.read_basis(f, "2027-01-05") == ({}, "", "")      # 어제 쪽지는 쓰지 않는다


def test_note_is_committed_by_the_morning_job():
    wf = (ROOT / ".github/workflows/brief-once.yml").read_text(encoding="utf-8")
    assert re.search(r"git add [^\n]*data/basis\.json", wf)
    ignored = subprocess.run(["git", "check-ignore", "-q", "data/basis.json"], cwd=ROOT).returncode == 0
    assert not ignored
    assert "data/basis.json" in (ROOT / "scripts/rebase_onto_main.sh").read_text(encoding="utf-8")

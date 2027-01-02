"""지난 리포트를 새 사이트로 옮기는 도구 — 이미 있는 날은 건드리지 않고, 목록에서 아무 날도 잃지 않는다."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import move_reports as mv  # noqa: E402


def test_only_dated_reports_are_picked():
    files = ["docs/2026-09-11.html", "docs/index.html", "docs/invite.html", "docs/privacy.html",
             "docs/robots.txt", "docs/2026-09-12.html"]
    assert mv.report_dates(files) == ["2026-09-11", "2026-09-12"]


def test_existing_days_are_left_alone_and_index_keeps_everything():
    keys = {"report:2026-12-30", "build:2026-12-30", "index"}
    out = mv.entries(["2026-09-11", "2026-12-30"], keys, ["2026-12-30", "2027-01-04"], lambda d: f"<html>{d}")
    got = {e["key"]: e["value"] for e in out}
    assert set(got) == {"report:2026-09-11", "build:2026-09-11", "index"}
    assert got["report:2026-09-11"] == "<html>2026-09-11"
    assert json.loads(got["index"]) == ["2026-09-11", "2026-12-30", "2027-01-04"]
    assert out[-1]["key"] == "index"


def test_report_without_index_entry_is_repaired():
    out = mv.entries(["2026-09-11"], {"report:2026-09-11", "build:2026-09-11"}, [], lambda d: "x")
    assert [e["key"] for e in out] == ["index"]


def test_nothing_to_do():
    keys = {"report:2026-09-11", "build:2026-09-11", "index"}
    assert mv.entries(["2026-09-11"], keys, ["2026-09-11"], lambda d: "x") == []

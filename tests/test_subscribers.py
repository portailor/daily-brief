"""Worker 관리 API 클라이언트 — 네트워크 없이 requests 만 바꿔 끼운다."""
from __future__ import annotations

import pytest
import requests

import run
from brief.collect import macro
from brief.deliver import subscribers as sub

TOKEN = "tok-SECRET-123"


class FakeResp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body
        self.text = text

    def json(self):
        return self._body


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(macro, "_load_env",
                        lambda: {"SITE_ADMIN_TOKEN": TOKEN, "SITE_ADMIN_URL": "https://example.test/"})
    monkeypatch.setattr("time.sleep", lambda s: None)


def _capture(monkeypatch, resp):
    calls = []

    def fake(method, url, **kw):
        calls.append({"method": method, "url": url, **kw})
        return resp
    monkeypatch.setattr(requests, "request", fake)
    return calls


def test_upload_sends_bearer_and_build_header(env, monkeypatch):
    calls = _capture(monkeypatch, FakeResp(200, {"ok": True}))
    sub.upload_report("2026-12-18", "<html>한글</html>", "20261218073000")
    c = calls[0]
    assert c["method"] == "PUT" and c["url"] == "https://example.test/admin/report/2026-12-18"
    assert c["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert c["headers"]["X-Build-Id"] == "20261218073000"
    assert c["data"] == "<html>한글</html>".encode("utf-8")
    assert c["timeout"] == 20


def test_upload_error_raises(env, monkeypatch):
    _capture(monkeypatch, FakeResp(500, text="boom"))
    with pytest.raises(sub.SubscriberApiError, match="500"):
        sub.upload_report("2026-12-18", "x", "b1")


def test_report_link_with_and_without_key():
    assert sub.report_link("2026-12-18", None) == "https://sejulbrief.com/r/2026-12-18"
    assert sub.report_link("2026-12-18", "abc") == "https://sejulbrief.com/r/2026-12-18?k=abc"


def test_token_never_in_error_message(env, monkeypatch):
    _capture(monkeypatch, FakeResp(401, text="x" * 500))
    with pytest.raises(sub.SubscriberApiError) as e:
        sub.upload_report("2026-12-18", "x", "b1")
    assert TOKEN not in str(e.value) and len(str(e.value)) < 300

    def boom(*a, **k):
        raise requests.ConnectionError(f"https://example.test Bearer {TOKEN}")
    monkeypatch.setattr(requests, "request", boom)
    with pytest.raises(sub.SubscriberApiError) as e:
        sub.upload_report("2026-12-18", "x", "b1")
    assert TOKEN not in str(e.value)


def test_no_token_upload_raises_and_reads_degrade(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {})
    calls = _capture(monkeypatch, FakeResp(200, {}))
    with pytest.raises(sub.SubscriberApiError, match="SITE_ADMIN_TOKEN"):
        sub.upload_report("2026-12-18", "x", "b1")
    assert sub.report_build_id("2026-12-18") is None
    assert sub.already_sent("2026-12-18") is False
    assert sub.recipients() == []
    assert sub.alerts("2026-12-18") == []
    assert calls == []


def test_default_url(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {"SITE_ADMIN_TOKEN": TOKEN})
    calls = _capture(monkeypatch, FakeResp(200, {"sent": True}))
    assert sub.already_sent("2026-12-18") is True
    assert calls[0]["url"] == "https://sejulbrief.com/admin/sent/2026-12-18"


def test_report_build_id(env, monkeypatch):
    _capture(monkeypatch, FakeResp(200, {"build_id": "b7"}))
    assert sub.report_build_id("2026-12-18") == "b7"
    _capture(monkeypatch, FakeResp(404))
    assert sub.report_build_id("2026-12-18") is None


def test_retry_once_on_connection_error(env, monkeypatch):
    n = {"c": 0}

    def flaky(*a, **k):
        n["c"] += 1
        if n["c"] == 1:
            raise requests.ConnectionError("x")
        return FakeResp(200, {"ok": True})
    monkeypatch.setattr(requests, "request", flaky)
    sub.upload_report("2026-12-18", "x", "b1")
    assert n["c"] == 2


def test_bad_build_id_rejected(env, monkeypatch):
    calls = _capture(monkeypatch, FakeResp(200))
    with pytest.raises(sub.SubscriberApiError):
        sub.upload_report("2026-12-18", "x", "bad id!")
    assert calls == []


# ── run.py 쪽 ─────────────────────────────────────────────

def test_upload_only_skips_when_upload_false(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "OUTBOX", tmp_path / "outbox.json")
    run._write_json(run.OUTBOX, {"brief_date": "2026-12-18", "build_id": "b1", "upload": False})
    calls = _capture(monkeypatch, FakeResp(200))
    monkeypatch.setattr(macro, "_load_env", lambda: {"SITE_ADMIN_TOKEN": TOKEN})
    assert run.upload_only() == 0
    assert calls == []


def test_upload_only_uploads_site_file(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "OUTBOX", tmp_path / "outbox.json")
    monkeypatch.setattr(report_dir := run.report, "OUT_DIR", tmp_path)
    (tmp_path / "2026-12-18.html").write_text("<p>hi</p>", encoding="utf-8")
    run._write_json(run.OUTBOX, {"brief_date": "2026-12-18", "build_id": "b1", "upload": True})
    monkeypatch.setattr(macro, "_load_env", lambda: {"SITE_ADMIN_TOKEN": TOKEN})
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = _capture(monkeypatch, FakeResp(200, {"ok": True}))
    assert run.upload_only() == 0
    assert calls[0]["headers"]["X-Build-Id"] == "b1" and calls[0]["data"] == b"<p>hi</p>"


def test_wait_until_live_matches_remote_build(env, monkeypatch):
    seen = iter([None, "old", "b9"])
    monkeypatch.setattr(sub, "report_build_id", lambda d: next(seen))
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert run.wait_until_live("2026-12-18", "b9") is True


def test_wait_until_live_times_out(env, monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr("time.time", lambda: clock["t"])
    monkeypatch.setattr("time.sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    monkeypatch.setattr(sub, "report_build_id", lambda d: "old")
    assert run.wait_until_live("2026-12-18", "b9", timeout_s=30) is False


def test_wait_until_live_no_token_returns_immediately(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {})
    slept = []
    monkeypatch.setattr("time.sleep", lambda s: slept.append(s))
    assert run.wait_until_live("2026-12-18", "b9") is False
    assert slept == []


def test_report_build_id_non_json_raises_api_error(env, monkeypatch):
    class Html(FakeResp):
        def json(self):
            raise ValueError("not json")
    _capture(monkeypatch, Html(200, text="<html>parked</html>"))
    with pytest.raises(sub.SubscriberApiError):
        sub.report_build_id("2026-12-18")
    _capture(monkeypatch, FakeResp(200, ["not", "dict"]))
    with pytest.raises(sub.SubscriberApiError):
        sub.report_build_id("2026-12-18")
    with pytest.raises(sub.SubscriberApiError):
        sub.already_sent("2026-12-18")


def test_wait_until_live_survives_odd_errors(env, monkeypatch):
    def boom(d):
        raise ValueError("https://secret.example/?k=abc")
    monkeypatch.setattr(sub, "report_build_id", boom)
    logs = []
    monkeypatch.setattr(run, "log", lambda m: logs.append(m))
    clock = {"t": 0.0}
    monkeypatch.setattr("time.time", lambda: clock["t"])
    monkeypatch.setattr("time.sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    assert run.wait_until_live("2026-12-18", "b9", timeout_s=20) is False
    assert not any("secret" in m for m in logs)


def test_api_error_carries_status(env, monkeypatch):
    _capture(monkeypatch, FakeResp(401, text="no"))
    with pytest.raises(sub.SubscriberApiError) as e:
        sub.report_build_id("2026-12-18")
    assert e.value.status == 401

    def down(*a, **k):
        raise requests.ConnectionError("https://example.test/admin?x")
    monkeypatch.setattr(requests, "request", down)
    with pytest.raises(sub.SubscriberApiError) as e:
        sub.report_build_id("2026-12-18")
    assert e.value.status is None


def _fake_clock(monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr("time.time", lambda: clock["t"])
    monkeypatch.setattr("time.sleep", lambda s: clock.__setitem__("t", clock["t"] + s))


def test_wait_until_live_stops_on_4xx(env, monkeypatch):
    calls = []

    def bad(d):
        calls.append(d)
        raise sub.SubscriberApiError("리포트 반영 확인 실패: HTTP 401", status=401)
    monkeypatch.setattr(sub, "report_build_id", bad)
    _fake_clock(monkeypatch)
    assert run.wait_until_live("2026-12-18", "b9") is False
    assert len(calls) == 1


def test_wait_until_live_stops_after_two_connection_failures(env, monkeypatch):
    calls = []

    def down(d):
        calls.append(d)
        raise sub.SubscriberApiError("GET 연결 실패 (ConnectionError)")
    monkeypatch.setattr(sub, "report_build_id", down)
    _fake_clock(monkeypatch)
    assert run.wait_until_live("2026-12-18", "b9") is False
    assert len(calls) == 2


def test_wait_until_live_one_connection_blip_keeps_waiting(env, monkeypatch):
    seen = iter([sub.SubscriberApiError("연결 실패"), "old", sub.SubscriberApiError("연결 실패"), "b9"])

    def flaky(d):
        v = next(seen)
        if isinstance(v, Exception):
            raise v
        return v
    monkeypatch.setattr(sub, "report_build_id", flaky)
    _fake_clock(monkeypatch)
    assert run.wait_until_live("2026-12-18", "b9") is True


def test_wait_until_live_5xx_keeps_waiting(env, monkeypatch):
    seen = iter([sub.SubscriberApiError("HTTP 503", status=503)] * 3 + ["b9"])

    def flaky(d):
        v = next(seen)
        if isinstance(v, Exception):
            raise v
        return v
    monkeypatch.setattr(sub, "report_build_id", flaky)
    _fake_clock(monkeypatch)
    assert run.wait_until_live("2026-12-18", "b9") is True


# ── --upload-only --alert-on-failure ─────────────────────

@pytest.fixture
def upload_world(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "OUTBOX", tmp_path / "outbox.json")
    monkeypatch.setattr(run, "LOG_PATH", tmp_path / "run.log")
    monkeypatch.setattr(run.report, "OUT_DIR", tmp_path)
    (tmp_path / "2026-12-18.html").write_text("<p>hi</p>", encoding="utf-8")
    run._write_json(run.OUTBOX, {"brief_date": "2026-12-18", "build_id": "b1", "upload": True})
    monkeypatch.setattr(macro, "_load_env", lambda: {"SITE_ADMIN_TOKEN": TOKEN})
    monkeypatch.setattr("time.sleep", lambda s: None)
    alerts = []
    monkeypatch.setattr(run, "_alert_owner", lambda text: alerts.append(text))
    return alerts


def test_upload_alert_flag_success_no_alert(upload_world, monkeypatch):
    _capture(monkeypatch, FakeResp(200, {"ok": True}))
    assert run.upload_only(alert_on_failure=True) == 0
    assert upload_world == []


def test_upload_alert_flag_failure_one_alert_without_url(upload_world, monkeypatch):
    _capture(monkeypatch, FakeResp(500, text="down"))
    assert run.upload_only(alert_on_failure=True) == 1
    assert upload_world == ["리포트 업로드 실패 — 링크가 열리지 않을 수 있어요"]
    assert "http" not in upload_world[0] and "k=" not in upload_world[0]


def test_upload_failure_without_flag_no_alert(upload_world, monkeypatch):
    _capture(monkeypatch, FakeResp(500, text="down"))
    assert run.upload_only() == 1
    assert upload_world == []


def test_upload_alert_flag_unexpected_error_alerts(upload_world, monkeypatch):
    def boom(*a, **k):
        raise OSError("https://secret.example/?k=abc")
    monkeypatch.setattr(sub, "upload_report", boom)
    assert run.upload_only(alert_on_failure=True) == 1
    assert len(upload_world) == 1
    assert "secret" not in run.LOG_PATH.read_text(encoding="utf-8")


def test_upload_alert_flag_upload_false_is_noop(upload_world, monkeypatch):
    run._write_json(run.OUTBOX, {"brief_date": "2026-12-18", "build_id": "b1", "upload": False})
    calls = _capture(monkeypatch, FakeResp(500))
    assert run.upload_only(alert_on_failure=True) == 0
    assert calls == [] and upload_world == []


def test_main_passes_alert_flag(monkeypatch):
    seen = []
    monkeypatch.setattr(run, "upload_only", lambda alert_on_failure=False: seen.append(alert_on_failure) or 0)
    monkeypatch.setattr("sys.argv", ["run.py", "--upload-only", "--alert-on-failure"])
    assert run.main() == 0
    monkeypatch.setattr("sys.argv", ["run.py", "--upload-only"])
    assert run.main() == 0
    assert seen == [True, False]

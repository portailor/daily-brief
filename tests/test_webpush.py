"""웹 푸시 — 네트워크 없이 전송 함수(_push)만 바꿔 끼운다."""
from __future__ import annotations

import json
import types

import pytest

from brief.collect import macro
from brief.deliver import webpush

MSG = ("📊 10/2(금) 경제 브리핑\n\n1. 코스피 +1.95% · 외국인 순매수 · 반도체 강세\n2. 환율 1,380원\n3. 유가 하락")


def test_push_content_regular():
    c = webpush.push_content(MSG, "2026-10-02")
    assert c == {"title": "📊 10/2(금) 경제 브리핑",
                 "body": "1. 코스피 +1.95% · 외국인 순매수 · 반도체 강세",
                 "url": "/r/2026-10-02"}


def test_push_content_no_numbered_line():
    c = webpush.push_content("📰 주간 정리\n\n이번 주는 쉬어갑니다\n다음 주에 만나요", "2026-10-04")
    assert c["title"] == "📰 주간 정리"
    assert c["body"] == "이번 주는 쉬어갑니다"


def test_gone_endpoint_reported_and_others_sent(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {"VAPID_PRIVATE_KEY": "k"})
    seen = []

    def fake(sub, data, key, vsub):
        if sub["endpoint"] == "gone":
            raise webpush.PushGone()
        seen.append(json.loads(data))

    monkeypatch.setattr(webpush, "_push", fake)
    recs = [{"id": f"u{i}", "push": {"endpoint": e, "keys": {}}}
            for i, e in enumerate(["ok1", "gone", "ok2"])]
    recs.append({"id": "mail-only", "push": None})
    out = webpush.send_all(recs, {"title": "t", "body": "b", "url": "/r/x"})
    assert out == (2, ["u1"], [])
    assert seen[0]["title"] == "t"


def test_other_failure_is_problem_not_raise(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {"VAPID_PRIVATE_KEY": "k"})

    def boom(*a):
        raise RuntimeError("HTTP 500 https://secret-endpoint")

    monkeypatch.setattr(webpush, "_push", boom)
    n, gone, probs = webpush.send_all([{"id": "a", "push": {"endpoint": "e"}}], {})
    assert (n, gone) == (0, [])
    assert probs == ["푸시 실패(RuntimeError)"] and "secret" not in probs[0]


# ── 실제 _push: pywebpush 의 webpush 만 바꿔 끼운다 ─────────────
def _real_push_env(monkeypatch, fake):
    import pywebpush
    monkeypatch.setattr(macro, "_load_env", lambda: {"VAPID_PRIVATE_KEY": "k"})
    monkeypatch.setattr(pywebpush, "webpush", fake)


def test_webpush_called_with_timeout_and_ttl(monkeypatch):
    got = {}
    _real_push_env(monkeypatch, lambda **kw: got.update(kw))
    n, _, _ = webpush.send_all([{"id": "a", "push": {"endpoint": "e"}}], {"title": "t"})
    assert n == 1
    assert got["timeout"] == 20 and got["ttl"] == 86400


@pytest.mark.parametrize("status,gone,problem", [(410, True, False), (404, True, False), (500, False, True)])
def test_status_mapping_and_no_endpoint_leak(monkeypatch, status, gone, problem):
    import pywebpush
    endpoint = "https://push.example/SECRET-ENDPOINT"

    def fake(**kw):
        exc = pywebpush.WebPushException(f"fail {endpoint}")
        exc.response = types.SimpleNamespace(status_code=status)
        raise exc

    _real_push_env(monkeypatch, fake)
    n, g, probs = webpush.send_all([{"id": "u1", "push": {"endpoint": endpoint}}], {})
    assert n == 0
    assert (g == ["u1"]) is gone and bool(probs) is problem
    assert endpoint not in "".join(probs) and "SECRET" not in "".join(probs)

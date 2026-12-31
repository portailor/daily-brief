"""구독자 메일 — requests.post 를 바꿔 끼워 네트워크 없이 확인한다."""
from __future__ import annotations

from brief.collect import macro
from brief.deliver import newsletter


class Resp:
    def __init__(self, code=200):
        self.status_code = code


def test_newsletter_has_personal_link_and_unsubscribe(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {"RESEND_API_KEY": "rk"})
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers, timeout))
        return Resp()

    monkeypatch.setattr(newsletter.requests, "post", fake_post)
    recs = [{"id": "1", "key": "KEY-AAA", "email": "a@x.com", "unsubscribe_token": "UT1"},
            {"id": "2", "key": "KEY-BBB", "email": "b@x.com", "unsubscribe_token": "UT2"},
            {"id": "3", "key": "KEY-CCC", "email": None, "unsubscribe_token": None}]
    sent, probs = newsletter.send_all(recs, "📊 10/2 경제 브리핑\n\n1. 코스피", "2026-10-02",
                                      {"dashboard": [], "detail": {}})
    assert (sent, probs) == (2, [])
    assert len(calls) == 2
    url, body, hdrs, timeout = calls[0]
    assert url == "https://api.resend.com/emails" and timeout == 20
    assert hdrs["Authorization"] == "Bearer rk"
    assert body["from"] == "세줄브리프 <contact@sejulbrief.com>"
    assert body["to"] == ["a@x.com"] and body["subject"] == "경제 브리핑 2026-10-02"
    assert "?k=KEY-AAA" in body["html"] and "KEY-BBB" not in body["html"]
    assert "?k=KEY-AAA" in body["text"]
    unsub = "https://sejulbrief.com/unsubscribe?t=UT1"
    assert unsub in body["html"] and unsub in body["text"]
    assert body["headers"]["List-Unsubscribe"] == f"<{unsub}>"
    assert body["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


def test_story_headline_becomes_the_subject(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {"RESEND_API_KEY": "rk"})
    got = []
    monkeypatch.setattr(newsletter.requests, "post", lambda *a, **k: got.append(k["json"]) or Resp(200))
    recs = [{"id": "1", "key": "K", "email": "a@x.com", "unsubscribe_token": "U"}]
    newsletter.send_all(recs, "m", "2026-10-02", {"subject": "배터리주가 뛰었어요"})
    assert got[0]["subject"] == "배터리주가 뛰었어요"


def test_failed_mail_is_problem_and_loop_continues(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {"RESEND_API_KEY": "rk"})
    codes = iter([500, 200])
    monkeypatch.setattr(newsletter.requests, "post",
                        lambda *a, **k: Resp(next(codes)))
    recs = [{"id": str(i), "key": "K", "email": f"{i}@x.com", "unsubscribe_token": "U"} for i in range(2)]
    sent, probs = newsletter.send_all(recs, "m", "2026-10-02", {})
    assert sent == 1 and probs == ["메일 실패(HTTP 500)"]


def test_render_error_for_one_recipient_does_not_stop_loop(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {"RESEND_API_KEY": "rk"})
    from brief.deliver import mailer
    real = mailer.build_html
    n = {"i": 0}

    def flaky(message, link, payload):
        n["i"] += 1
        if n["i"] == 1:
            raise KeyError("dashboard")
        return real(message, link, payload)
    monkeypatch.setattr(mailer, "build_html", flaky)
    monkeypatch.setattr(newsletter.requests, "post", lambda *a, **k: Resp(200))
    recs = [{"id": str(i), "key": "K", "email": f"{i}@x.com", "unsubscribe_token": "U"} for i in range(2)]
    sent, probs = newsletter.send_all(recs, "m", "2026-10-02", {"dashboard": [], "detail": {}})
    assert sent == 1 and probs == ["메일 실패(KeyError)"]

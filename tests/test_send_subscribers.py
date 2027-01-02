"""run.py --send-subscribers — 외부 호출은 전부 바꿔 끼운다."""
from __future__ import annotations

from datetime import date

import pytest

import run
from brief import clock
from brief.collect import macro
from brief.deliver import kakao, newsletter, subscribers, webpush

KEY = "KEYSECRET-0123456789abcdefghijklmnopqrstuv"
EMAIL = "someone@example.com"


class World:
    def __init__(self):
        self.pushed, self.mailed, self.alerts_sent, self.marked, self.gone = [], [], [], [], []
        self.already = False
        self.already_raises = False
        self.mark_raises = False
        self.mail_count = 0
        self.alert_rows = []
        self.alert_days = []
        self.push_sent = 1
        self.push_gone = []
        self.mail_sent = None          # None 이면 mail_count or 1
        self.limit = 100
        self.env = {"VAPID_PRIVATE_KEY": "v", "RESEND_API_KEY": "r"}


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World()
    monkeypatch.setattr(run, "LOG_PATH", tmp_path / "run.log")
    monkeypatch.setattr(run, "OUTBOX", tmp_path / "outbox.json")
    run._write_json(run.OUTBOX, {"message": "📊 10/2 브리핑\n\n1. a", "brief_date": "2026-10-02",
                                 "fetched": True, "dashboard": [], "detail": {}})
    recs = [{"id": "u1", "key": KEY, "email": EMAIL, "push": {"endpoint": "https://ep/secret"},
             "unsubscribe_token": "T"}]
    monkeypatch.setattr(macro, "_load_env", lambda: w.env)
    monkeypatch.setattr(subscribers, "configured", lambda: True)

    def already(day):
        if w.already_raises:
            raise subscribers.SubscriberApiError("boom")
        return w.already
    monkeypatch.setattr(subscribers, "already_sent", already)
    monkeypatch.setattr(subscribers, "recipients", lambda: recs)

    def mark(day):
        if w.mark_raises:
            raise subscribers.SubscriberApiError("boom")
        w.marked.append(day)
    monkeypatch.setattr(subscribers, "mark_sent", mark)
    monkeypatch.setattr(subscribers, "push_gone", lambda ids: w.gone.extend(ids))
    monkeypatch.setattr(subscribers, "alerts", lambda day: w.alert_days.append(day) or w.alert_rows)
    monkeypatch.setattr(clock, "today_kst", lambda: date(2026, 10, 2))
    monkeypatch.setattr(webpush, "send_all",
                        lambda r, c: (w.pushed.append(c) or w.push_sent, list(w.push_gone), []))
    monkeypatch.setattr(newsletter, "send_all",
                        lambda r, m, d, p: (w.mailed.append(d) or
                                            (w.mail_sent if w.mail_sent is not None else (w.mail_count or 1)), []))
    monkeypatch.setattr(kakao, "send_text", lambda text, **k: w.alerts_sent.append(text))
    monkeypatch.setattr(run, "_mail_daily_limit", lambda: w.limit)
    return w


def test_send_subscribers_skips_when_already_sent(world):
    world.already = True
    assert run.send_subscribers() == 0
    assert not world.pushed and not world.mailed and not world.marked


def test_already_sent_error_sends_nothing_exit_1(world):
    world.already_raises = True
    assert run.send_subscribers() == 1
    assert not world.pushed and not world.mailed and not world.marked


def test_happy_path_marks_after_send(world):
    assert run.send_subscribers() == 0
    assert world.pushed and world.mailed and world.marked == ["2026-10-02"]


def test_mark_sent_failure_exit_1(world):
    world.mark_raises = True
    assert run.send_subscribers() == 1


def test_missing_vapid_skips_push_but_mails(world):
    del world.env["VAPID_PRIVATE_KEY"]
    assert run.send_subscribers() == 0
    assert not world.pushed and world.mailed
    assert "푸시 키 없음" in run.LOG_PATH.read_text(encoding="utf-8")


def test_not_configured_returns_zero(world, monkeypatch):
    monkeypatch.setattr(subscribers, "configured", lambda: False)
    assert run.send_subscribers() == 0
    assert not world.pushed and not world.mailed


@pytest.mark.parametrize("count,expected", [(80, 1), (79, 0)])
def test_mail_volume_alert_at_80_percent(world, count, expected):
    world.mail_count = count
    run.send_subscribers()
    assert len(world.alerts_sent) == expected
    if expected:
        assert world.alerts_sent == ["메일 발송량 80/100"]


def test_no_limit_means_no_volume_alert(world):
    world.limit = None
    world.mail_count = 5000
    run.send_subscribers()
    assert world.alerts_sent == []


def test_share_alert_queries_previous_kst_day(world):
    run.send_subscribers()
    assert world.alert_days == ["2026-10-01"]   # 오늘(10/2) 07:30 이 아니라 하루를 다 센 전날


def test_share_alert_private_message_has_ids_and_names(world):
    world.alert_rows = [{"id": "sid-aaa", "name": "친구A", "count": 9}, {"id": "sid-bbb", "name": None, "count": 4}]
    run.send_subscribers()
    assert len(world.alerts_sent) == 1
    msg = world.alerts_sent[0]
    assert msg.startswith("열쇠 공유 의심 2건 (2026-10-01)")
    assert "scripts/subscriber_admin.py revoke <id>" in msg
    assert "sid-aaa 친구A 9회" in msg and "sid-bbb 4회" in msg


def test_share_alert_log_has_counts_only(world, capsys):
    world.alert_rows = [{"id": "sid-aaa", "name": "친구A", "count": 9}, {"id": "sid-bbb", "name": None, "count": 4}]
    run.send_subscribers()
    text = run.LOG_PATH.read_text(encoding="utf-8") + capsys.readouterr().out
    assert "열쇠 공유 의심 2건" in text
    assert "sid-aaa" not in text and "sid-bbb" not in text and "친구A" not in text


def test_share_alert_split_under_kakao_limit(world):
    world.alert_rows = [{"id": f"{i:08d}-0000-0000-0000-000000000000", "name": "가" * 40, "count": 3}
                        for i in range(30)]
    run.send_subscribers()
    assert 1 < len(world.alerts_sent) <= run.SHARE_ALERT_MAX_MESSAGES
    assert all(len(t) <= kakao.TEXT_LIMIT for t in world.alerts_sent)
    assert "나머지: GET /admin/alerts/2026-10-01" in world.alerts_sent[-1]


def test_alert_send_failure_never_aborts(world, monkeypatch):
    world.alert_rows = [{"id": "x", "name": None, "count": 3}]

    def boom(*a, **k):
        raise kakao.KakaoError("nope")
    monkeypatch.setattr(kakao, "send_text", boom)
    assert run.send_subscribers() == 0


def test_logs_contain_no_email_or_key(world, capsys):
    run.send_subscribers()
    text = run.LOG_PATH.read_text(encoding="utf-8") + capsys.readouterr().out
    assert "@" not in text and KEY not in text and "secret" not in text.lower()


# ── 채널 전체 실패 알림 ───────────────────────────────────

def test_mail_total_failure_alerts_owner_and_still_marks(world):
    world.mail_sent = 0
    assert run.send_subscribers() == 0
    assert world.alerts_sent == ["구독자 발송 실패: 푸시 1/1, 메일 0/1"]
    assert world.marked == ["2026-10-02"]   # 두 번 가는 것보다 빠지는 게 낫다 — 기록은 한다


def test_push_total_failure_alerts_owner(world):
    world.push_sent = 0
    run.send_subscribers()
    assert world.alerts_sent == ["구독자 발송 실패: 푸시 0/1, 메일 1/1"]


def test_push_all_gone_is_not_failure(world):
    world.push_sent = 0
    world.push_gone = ["u1"]
    run.send_subscribers()
    assert world.alerts_sent == []


def test_mail_send_all_crash_alerts_owner(world, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("render")
    monkeypatch.setattr(newsletter, "send_all", boom)
    run.send_subscribers()
    assert world.alerts_sent == ["구독자 발송 실패: 푸시 1/1, 메일 0/1"]
    assert world.marked == ["2026-10-02"]


def test_missing_key_with_recipients_alerts_owner(world):
    del world.env["VAPID_PRIVATE_KEY"]
    run.send_subscribers()
    assert world.alerts_sent == ["구독자 발송 실패: 푸시 0/1, 메일 1/1"]


def test_no_recipients_no_failure_alert(world, monkeypatch):
    monkeypatch.setattr(subscribers, "recipients", lambda: [])
    world.push_sent = world.mail_sent = 0
    run.send_subscribers()
    assert world.alerts_sent == []


def test_failure_alert_has_no_email_or_key(world):
    world.mail_sent = 0
    world.push_sent = 0
    run.send_subscribers()
    joined = "".join(world.alerts_sent)
    assert "@" not in joined and KEY not in joined and "secret" not in joined

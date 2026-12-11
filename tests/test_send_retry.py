"""아무에게도 못 보냈을 때만 종료 코드 75 — 워크플로가 이 값을 보고 15분 뒤 한 번 더 보낸다 (12/8 kauth 연결 시간 초과)."""
import json

import run
from brief.deliver import friends, kakao, mailer


def _setup(tmp_path, monkeypatch, friend_result):
    outbox = tmp_path / "outbox.json"
    outbox.write_text(json.dumps({"message": "오늘 브리핑", "brief_date": "2026-12-08"}), encoding="utf-8")
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(run, "OUTBOX", outbox)
    monkeypatch.setattr(run, "STATE", state)
    monkeypatch.setattr(run, "log", lambda msg: None)
    monkeypatch.setattr(run, "step", lambda *a, **k: None)
    monkeypatch.setattr(kakao, "send_text", lambda *a, **k: None)
    monkeypatch.setattr(friends, "load_recipients", lambda: [{"uuid": "u"}])
    monkeypatch.setattr(friends, "send_to_friends", friend_result)
    monkeypatch.setattr(mailer, "recipients", lambda: [])
    return state


def test_nobody_reached_returns_retry_code(tmp_path, monkeypatch):
    def down(*a, **k):
        raise ConnectionError("kauth.kakao.com timed out")
    state = _setup(tmp_path, monkeypatch, down)
    assert run.send() == run.SEND_NOBODY == 75
    assert "sent_date" not in json.loads(state.read_text(encoding="utf-8"))


def test_someone_reached_returns_zero(tmp_path, monkeypatch):
    state = _setup(tmp_path, monkeypatch, lambda *a, **k: (["친구"], []))
    assert run.send() == 0
    assert json.loads(state.read_text(encoding="utf-8"))["sent_date"] == "2026-12-08"

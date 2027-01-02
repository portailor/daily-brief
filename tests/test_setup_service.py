"""비밀값 설정 도구 — 화면에 안 찍고, 다시 돌려도 값이 안 바뀐다."""
import json

from scripts import setup_service as ss
from scripts.subscriber_admin import vapid_keys

KEY = "re_testtesttest123"


def _setup(monkeypatch, tmp_path, text, typed=KEY):
    f = tmp_path / ".env"
    f.write_text(text, encoding="utf-8")
    calls = []
    monkeypatch.setattr(ss, "ENV_FILE", f)
    monkeypatch.setattr(ss.getpass, "getpass", lambda _p: typed)
    monkeypatch.setattr(ss, "_run", lambda cmd, stdin, cwd: calls.append((cmd, stdin)) or True)
    return f, calls


def test_fills_everywhere_without_printing(monkeypatch, tmp_path, capsys):
    f, calls = _setup(monkeypatch, tmp_path, "# 메모\nKRX_ID=me\nRESEND_API_KEY=\n")
    assert ss.main() == 0
    env = ss.read_env(f)
    assert env["KRX_ID"] == "me" and env["RESEND_API_KEY"] == KEY
    assert f.read_text(encoding="utf-8").startswith("# 메모\n")
    worker = json.loads(calls[0][1])
    assert worker["ADMIN_TOKEN"] == env["SITE_ADMIN_TOKEN"]
    assert {c[0][3] for c in calls[1:]} == set(ss.GITHUB_NAMES)
    out = capsys.readouterr().out
    assert worker.pop("TEST_CODE") in out                      # 시험 코드만 보여 준다
    for v in [*worker.values(), env["VAPID_PRIVATE_KEY"]]:
        assert v not in out
        assert not any(v in " ".join(c[0]) for c in calls)      # 명령줄에도 없다


def test_second_run_keeps_values(monkeypatch, tmp_path):
    f, _ = _setup(monkeypatch, tmp_path, "")
    ss.main()
    first = f.read_text(encoding="utf-8")
    ss.main()
    assert f.read_text(encoding="utf-8") == first


def test_wrong_key_saves_nothing(monkeypatch, tmp_path):
    f, calls = _setup(monkeypatch, tmp_path, "A=1\n", typed="hello")
    assert ss.main() == 1
    assert f.read_text(encoding="utf-8") == "A=1\n" and calls == []


def test_public_key_matches_pair():
    priv, pub = vapid_keys()
    assert ss.public_key(priv) == pub

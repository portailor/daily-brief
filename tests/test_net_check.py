"""카카오에 닿는 컴퓨터인지 미리 확인하기 — 안 닿으면 새 컴퓨터로 넘긴다."""
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import net_check  # noqa: E402


def _listen():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(5)
    return s


def test_reachable_when_server_accepts():
    s = _listen()
    assert net_check.reachable("127.0.0.1", s.getsockname()[1], tries=1, timeout=2, pause=0, tls=False)
    s.close()


def test_unreachable_when_nothing_listens_and_gives_up_quickly():
    s = _listen()
    port = s.getsockname()[1]
    s.close()
    t = time.time()
    assert not net_check.reachable("127.0.0.1", port, tries=2, timeout=0.5, pause=0, tls=False)
    assert time.time() - t < 10


def test_server_that_accepts_but_never_answers_is_unreachable():
    s = _listen()
    assert not net_check.reachable("127.0.0.1", s.getsockname()[1], tries=1, timeout=0.5, pause=0, tls=True)
    s.close()


def test_one_hiccup_is_forgiven(monkeypatch):
    calls = []
    def once(host, port, timeout, tls):
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError
    monkeypatch.setattr(net_check, "_connect", once)
    assert net_check.reachable("x", 443, tries=3, timeout=1, pause=0)
    assert len(calls) == 2


def test_main_exit_code(monkeypatch):
    monkeypatch.setattr(net_check, "reachable", lambda host, *a, **k: host != "kapi.kakao.com")
    assert net_check.main() == 1
    monkeypatch.setattr(net_check, "reachable", lambda *a, **k: True)
    assert net_check.main() == 0

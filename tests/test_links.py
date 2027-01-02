"""카톡 링크에 사람별 열쇠 — 친구·동화님은 자기 열쇠 링크, 로그에는 열쇠가 남지 않는다.

네트워크 없이 requests.post / kakao.send_text 를 바꿔 끼운다.
config/friends.json 은 진짜 파일을 건드리지 않고 FRIENDS_PATH 를 tmp 파일로 돌린다.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import requests

import run
from brief.collect import macro
from brief.deliver import friends, kakao, mailer
from brief.deliver import subscribers as sub

DATE = "2026-12-18"
BUILD = "20261218073000"
KEYS = {"친구가": "KEY-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "친구나": "KEY-BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
        "친구다": "KEY-CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC"}
OWNER = "KEY-OWNEROWNEROWNEROWNEROWNEROWNEROWNEROWNER"


class FakeResp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body
        self.text = text

    def json(self):
        return self._body


def _friends_file(tmp_path, monkeypatch, people):
    path = tmp_path / "friends.json"
    path.write_text(json.dumps({"recipients": people}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(friends, "FRIENDS_PATH", path)
    monkeypatch.setattr(friends, "refresh_access_token", lambda: "AT")
    monkeypatch.setattr("time.sleep", lambda s: None)


def _three(with_keys=True):
    return [{"uuid": f"u{i}", "name": n, **({"key": KEYS[n]} if with_keys else {})}
            for i, n in enumerate(KEYS)]


def _kakao_ok(monkeypatch, fail=None):
    """보낸 요청을 모은다. fail 에 든 uuid 는 failure_info 로 돌려준다."""
    calls = []

    def post(url, **kw):
        uuids = json.loads(kw["data"]["receiver_uuids"])
        calls.append({"url": url, "uuids": uuids,
                      "template": json.loads(kw["data"]["template_object"]),
                      "timeout": kw.get("timeout")})
        bad = [u for u in uuids if fail and u in fail]
        return FakeResp(200, {"successful_receiver_uuids": [u for u in uuids if u not in bad],
                              "failure_info": [{"code": -1, "msg": "막힘", "receiver_uuids": bad}]
                              if bad else []})
    monkeypatch.setattr(friends.requests, "post", post)
    return calls


def _key_link(p):
    return run._with_version(sub.report_link(DATE, p.get("key")), BUILD)


# ── friends.send_to_friends ────────────────────────────────────────────

def test_each_friend_gets_own_key_link(tmp_path, monkeypatch):
    _friends_file(tmp_path, monkeypatch, _three())
    calls = _kakao_ok(monkeypatch)
    sent, problems = friends.send_to_friends("오늘 브리핑", link_for=_key_link)

    assert len(calls) == 3                                   # 한 명씩
    for c, (name, key) in zip(calls, KEYS.items()):
        assert len(c["uuids"]) == 1
        url = c["template"]["link"]["web_url"]
        assert url == f"https://sejulbrief.com/r/{DATE}?k={key}&v={BUILD}"
        assert c["template"]["link"]["mobile_web_url"] == url
        assert c["template"]["button_title"] == "전체 브리핑 보기"
        # 다른 친구 열쇠는 섞이지 않는다
        assert all(k not in json.dumps(c["template"]) for k in KEYS.values() if k != key)
        assert c["timeout"] == 20
    assert sent == list(KEYS) and problems == []


def test_friend_without_key_gets_plain_link_and_problem(tmp_path, monkeypatch):
    people = _three()
    del people[1]["key"]                                     # 친구나만 열쇠 없음
    _friends_file(tmp_path, monkeypatch, people)
    calls = _kakao_ok(monkeypatch)
    sent, problems = friends.send_to_friends("오늘 브리핑", link_for=_key_link)

    assert calls[1]["template"]["link"]["web_url"] == f"https://sejulbrief.com/r/{DATE}?v={BUILD}"
    assert sent == list(KEYS)                                # 그래도 보낸다
    assert problems == ["열쇠 없음: 친구나"]


def test_no_link_means_empty_link_object(tmp_path, monkeypatch):
    _friends_file(tmp_path, monkeypatch, _three())
    calls = _kakao_ok(monkeypatch)
    sent, problems = friends.send_to_friends("오늘 브리핑", link_for=lambda p: None)
    assert all(c["template"]["link"] == {} and "button_title" not in c["template"] for c in calls)
    assert sent == list(KEYS) and problems == []             # 링크가 없으면 열쇠도 따지지 않는다


def test_one_failure_does_not_stop_others_and_hides_links(tmp_path, monkeypatch):
    _friends_file(tmp_path, monkeypatch, _three())
    seen = []

    def post(url, **kw):
        uuids = json.loads(kw["data"]["receiver_uuids"])
        seen.append(uuids)
        if uuids == ["u0"]:
            raise requests.exceptions.ReadTimeout(f"timeout {kw['data']['template_object']}")
        if uuids == ["u1"]:
            # 응답 본문이 받은 링크를 되돌려 주는 최악의 경우
            return FakeResp(400, None, f"bad request {kw['data']['template_object']}")
        return FakeResp(200, {"successful_receiver_uuids": [],
                              "failure_info": [{"msg": f"거절 {KEYS['친구다']}",
                                                "receiver_uuids": uuids}]})
    monkeypatch.setattr(friends.requests, "post", post)
    sent, problems = friends.send_to_friends("오늘 브리핑", link_for=_key_link)

    # 친구가은 with_retry 가 지금처럼 다시 시도한다 — 그래도 한 번에 한 명씩, 순서대로
    assert all(len(u) == 1 for u in seen)
    assert [u for i, u in enumerate(seen) if u not in seen[:i]] == [["u0"], ["u1"], ["u2"]]
    assert sent == []
    assert problems[0] == "친구가: ReadTimeout"
    assert problems[1].startswith("친구나: [400]")
    assert problems[2].startswith("친구다: 거절")
    text = " ".join(problems)
    assert all(k not in text for k in KEYS.values())
    assert "sejulbrief.com" not in text


def test_non_json_200_is_problem_and_others_still_sent(tmp_path, monkeypatch):
    _friends_file(tmp_path, monkeypatch, _three())

    class NotJson(FakeResp):
        def json(self):
            raise ValueError("Expecting value")

    def post(url, **kw):
        uuids = json.loads(kw["data"]["receiver_uuids"])
        if uuids == ["u1"]:
            return NotJson(200, None, "<html>주차 페이지</html>")
        return FakeResp(200, {"successful_receiver_uuids": uuids})
    monkeypatch.setattr(friends.requests, "post", post)
    sent, problems = friends.send_to_friends("오늘 브리핑", link_for=_key_link)

    assert sent == ["친구가", "친구다"]
    assert problems == ["친구나: [200] JSON 이 아닌 응답"]


# ── run.send ───────────────────────────────────────────────────────────

def test_with_version_appends_query_safely():
    assert run._with_version("https://sejulbrief.com/r/2026-12-18", "B1") == \
        "https://sejulbrief.com/r/2026-12-18?v=B1"
    assert run._with_version("https://sejulbrief.com/r/2026-12-18?k=abc", "B1") == \
        "https://sejulbrief.com/r/2026-12-18?k=abc&v=B1"


@pytest.fixture
def send_env(tmp_path, monkeypatch):
    """run.send 를 네트워크 없이 돌린다. 로그와 각 경로로 간 링크를 모은다."""
    outbox = tmp_path / "outbox.json"
    outbox.write_text(json.dumps({"message": "오늘 브리핑", "brief_date": DATE, "build_id": BUILD,
                                  "link": sub.report_link(DATE, None)}), encoding="utf-8")
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.yaml").write_text(
        "delivery:\n  send_to_me: true\n", encoding="utf-8")
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "OUTBOX", outbox)
    monkeypatch.setattr(run, "STATE", state)
    logs: list[str] = []
    monkeypatch.setattr(run, "log", logs.append)
    monkeypatch.setattr(run, "step", lambda *a, **k: (None, None))
    monkeypatch.setattr(run, "wait_until_live", lambda d, b: True)

    got = {"me": [], "mail": []}
    monkeypatch.setattr(kakao, "send_text", lambda text, link_url=None, **k: got["me"].append(link_url))
    monkeypatch.setattr(mailer, "recipients", lambda: ["someone@example.com"])

    def mail_send(message, link=None, **k):
        got["mail"].append(link)
        return ["someone@example.com"], None
    monkeypatch.setattr(mailer, "send", mail_send)

    _friends_file(tmp_path, monkeypatch, _three())
    got["friends"] = _kakao_ok(monkeypatch)
    env = {"OWNER_KEY": OWNER}
    monkeypatch.setattr(macro, "_load_env", lambda: env)
    return {"logs": logs, "got": got, "env": env, "state": state}


def test_owner_link_uses_owner_key(send_env):
    assert run.send() == 0
    assert send_env["got"]["me"] == [f"https://sejulbrief.com/r/{DATE}?k={OWNER}&v={BUILD}"]
    links = [c["template"]["link"]["web_url"] for c in send_env["got"]["friends"]]
    assert links == [f"https://sejulbrief.com/r/{DATE}?k={k}&v={BUILD}" for k in KEYS.values()]


def test_missing_owner_key_uses_plain_link_and_logs_once(send_env):
    send_env["env"].pop("OWNER_KEY")
    assert run.send() == 0
    assert send_env["got"]["me"] == [f"https://sejulbrief.com/r/{DATE}?v={BUILD}"]
    assert send_env["logs"].count("동화님 열쇠 없음") == 1


def test_no_key_logged_as_link_notice_not_failure(send_env, tmp_path, monkeypatch):
    people = _three()
    del people[1]["key"]                                     # 친구나만 열쇠 없음
    _friends_file(tmp_path, monkeypatch, people)
    _kakao_ok(monkeypatch, fail={"u2"})                      # 친구다는 진짜 실패
    assert run.send() == 0
    logs = send_env["logs"]
    assert "△ 친구 링크 — 열쇠 없음: 친구나" in logs
    assert not any(line.startswith("△ 친구 발송 실패") and "열쇠 없음" in line for line in logs)
    assert "△ 친구 발송 실패 — 친구다: 막힘" in logs


def test_legacy_mailer_gets_plain_link(send_env):
    assert run.send() == 0
    assert send_env["got"]["mail"] == [f"https://sejulbrief.com/r/{DATE}?v={BUILD}"]


def test_no_key_in_run_logs(send_env):
    assert run.send() == 0
    text = "\n".join(send_env["logs"])
    assert all(k not in text for k in [OWNER, *KEYS.values()])
    assert "k=" not in text
    # 열쇠 없는 링크는 지금처럼 로그에 남는다
    assert f"https://sejulbrief.com/r/{DATE}" in text
    assert json.loads(send_env["state"].read_text(encoding="utf-8"))["sent_date"] == DATE


# ── scripts/subscriber_admin.py ────────────────────────────────────────

def _admin():
    path = Path(__file__).resolve().parent.parent / "scripts" / "subscriber_admin.py"
    spec = importlib.util.spec_from_file_location("subscriber_admin", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def admin_http(monkeypatch):
    monkeypatch.setattr(macro, "_load_env", lambda: {"SITE_ADMIN_TOKEN": "tok-SECRET",
                                                     "SITE_ADMIN_URL": "https://example.test"})
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls, replies = [], []

    def fake(method, url, **kw):
        calls.append({"method": method, "url": url, **kw})
        return replies.pop(0)
    monkeypatch.setattr(requests, "request", fake)
    return calls, replies


def test_admin_vip_prints_key_once(admin_http, capsys):
    calls, replies = admin_http
    replies.append(FakeResp(200, {"id": "id-1", "key": "NEWKEY123"}))
    assert _admin().main(["vip", "친구가"]) == 0
    c = calls[0]
    assert (c["method"], c["url"]) == ("POST", "https://example.test/admin/vip")
    assert c["json"] == {"name": "친구가"}
    assert c["headers"]["Authorization"] == "Bearer tok-SECRET"
    out = capsys.readouterr().out
    assert out.count("NEWKEY123") == 1 and "id-1" in out
    assert "KAKAO_FRIENDS" in out and "OWNER_KEY" in out


def test_admin_revoke_and_missing_id(admin_http, capsys):
    calls, replies = admin_http
    replies += [FakeResp(200, {"key": "ROTATED"}), FakeResp(404, {"ok": False}, '{"ok":false}')]
    adm = _admin()
    assert adm.main(["revoke", "id-1"]) == 0
    assert calls[0]["json"] == {"id": "id-1"} and calls[0]["url"].endswith("/admin/revoke")
    assert capsys.readouterr().out.count("ROTATED") == 1
    assert adm.main(["revoke", "nope"]) == 1
    assert "nope" in capsys.readouterr().err


def test_admin_vapid_pair_usable_by_pywebpush():
    priv, pub = _admin().vapid_keys()
    assert priv and pub
    from py_vapid import Vapid
    Vapid.from_string(private_key=priv)                      # pywebpush 가 읽는 방식 그대로
    assert "=" not in pub and len(pub) == 87                 # 65바이트 비압축 점 → base64url

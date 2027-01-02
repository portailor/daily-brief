"""Worker(sejulbrief.com) 관리 API 클라이언트.

리포트는 공개 저장소(GitHub Pages) 대신 Worker 로 올린다. 구독자 목록·발송 기록·
알림 집계도 같은 API 로 주고받는다.

비밀 취급: 토큰과 열쇠가 든 주소는 예외 메시지·로그에 절대 넣지 않는다.
오류 메시지는 HTTP 상태와 응답 본문 앞 200자까지만.
읽기 전용 호출은 토큰이 없으면 조용히 빈 값을 돌려준다 — 구독자 쪽 문제로
카톡 발송이 멈추면 안 되기 때문이다(계획 Global Constraints).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brief.collect import macro                      # noqa: E402
from brief.retry import with_retry                   # noqa: E402

DEFAULT_URL = "https://sejulbrief.com"
TIMEOUT = 20
_BUILD_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")      # Worker 의 X-Build-Id 규칙과 같다


class SubscriberApiError(RuntimeError):
    """관리 API 호출 실패. 메시지에 토큰·열쇠 주소를 담지 않는다.

    status: 응답을 받았으면 HTTP 상태, 연결 자체가 안 됐거나 요청 전 오류면 None.
    (wait_until_live 가 4xx·연결 실패에서 일찍 멈추는 데 쓴다)
    """

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _env() -> dict[str, str]:
    return macro._load_env()


def _base() -> str:
    return (_env().get("SITE_ADMIN_URL", "").strip() or DEFAULT_URL).rstrip("/")


def _token() -> str:
    return _env().get("SITE_ADMIN_TOKEN", "").strip()


def owner_key() -> str:
    """동화님 열쇠(env OWNER_KEY). 없으면 빈 문자열 — 값은 어디에도 찍지 않는다."""
    return _env().get("OWNER_KEY", "").strip()


def report_link(date: str, key: str | None) -> str:
    """사람이 여는 리포트 주소. key 가 있으면 개인 열쇠 링크."""
    url = f"{DEFAULT_URL}/r/{date}"
    return f"{url}?k={key}" if key else url


def _request(method: str, path: str, *, data: bytes | None = None,
             headers: dict | None = None, json_body: dict | None = None,
             token: str | None = None) -> requests.Response:
    token = _token() if token is None else token
    hdrs = {"Authorization": f"Bearer {token}", **(headers or {})}
    url = f"{_base()}{path}"
    try:
        # 연결 오류만 한 번 더 — 요청이 서버에 닿기 전에 끊긴 경우다
        return with_retry(
            lambda: requests.request(method, url, data=data, json=json_body,
                                     headers=hdrs, timeout=TIMEOUT),
            attempts=2, base_delay=1.0, label="관리 API")
    except requests.RequestException as exc:
        # 예외 문자열에 주소가 들어갈 수 있어 종류만 남긴다
        raise SubscriberApiError(f"{method} {path} 연결 실패 ({type(exc).__name__})") from None


def _check(res: requests.Response, what: str) -> requests.Response:
    if res.status_code >= 400:
        raise SubscriberApiError(f"{what} 실패: HTTP {res.status_code} {(res.text or '')[:200]}",
                                 status=res.status_code)
    return res


def configured() -> bool:
    """관리 토큰이 설정돼 있는가. 없으면 읽기 호출은 늘 빈 값이라 기다릴 이유가 없다."""
    return bool(_token())


def _json(res: requests.Response, what: str, kind: type):
    """응답 본문을 JSON 으로 읽는다. 리다이렉트·주차 페이지처럼 JSON 이 아니거나
    모양이 다르면 SubscriberApiError 로 바꾼다(호출한 쪽이 한 종류만 잡으면 되게)."""
    try:
        body = res.json()
    except ValueError:
        raise SubscriberApiError(f"{what} 실패: HTTP {res.status_code} JSON 이 아닌 응답",
                                 status=res.status_code) from None
    if not isinstance(body, kind):
        raise SubscriberApiError(f"{what} 실패: 예상과 다른 응답 모양", status=res.status_code)
    return body


def _need_token() -> str:
    token = _token()
    if not token:
        raise SubscriberApiError("SITE_ADMIN_TOKEN 이 설정되지 않았습니다")
    return token


def upload_report(date: str, html: str, build_id: str) -> None:
    token = _need_token()
    if not _BUILD_RE.fullmatch(build_id or ""):
        raise SubscriberApiError("build_id 형식이 맞지 않습니다")
    res = _request("PUT", f"/admin/report/{date}", data=html.encode("utf-8"),
                   headers={"X-Build-Id": build_id,
                            "Content-Type": "text/html; charset=utf-8"},
                   token=token)
    _check(res, "리포트 업로드")


def report_build_id(date: str) -> str | None:
    token = _token()
    if not token:
        return None
    res = _request("GET", f"/admin/report/{date}/build", token=token)
    if res.status_code == 404:
        return None
    # 계약: 본문이 이상하면 None 이 아니라 SubscriberApiError (없는 것과 못 읽은 것을 구분)
    bid = _json(_check(res, "리포트 반영 확인"), "리포트 반영 확인", dict).get("build_id")
    return bid if isinstance(bid, str) else None


def recipients() -> list[dict]:
    token = _token()
    if not token:
        return []
    return _json(_check(_request("GET", "/admin/recipients", token=token), "구독자 목록"),
                 "구독자 목록", list)


def push_gone(ids: list[str]) -> None:
    if not ids:
        return
    token = _need_token()
    _check(_request("POST", "/admin/push-gone", json_body={"ids": ids}, token=token),
           "만료 푸시 정리")


def already_sent(day: str) -> bool:
    token = _token()
    if not token:
        return False
    res = _check(_request("GET", f"/admin/sent/{day}", token=token), "발송 기록 조회")
    return bool(_json(res, "발송 기록 조회", dict).get("sent"))


def mark_sent(day: str) -> None:
    token = _need_token()
    _check(_request("POST", f"/admin/sent/{day}", token=token), "발송 기록")


def alerts(day: str) -> list[dict]:
    token = _token()
    if not token:
        return []
    return _json(_check(_request("GET", f"/admin/alerts/{day}", token=token), "거절 집계"),
                 "거절 집계", list)

"""풀어 쓴 세 줄 — 클라우드의 Claude 가 아침마다 기사를 읽고 쓴 글을 검사한다.

글은 사람이 아니라 AI 가 쓰므로 믿지 않고 시작한다(12/30 동화님 결정: AI 가 쓰되 검사를 둔다).
  1. 항목마다 근거 문장(evidence)이 있어야 하고, 그 문장이 실제 기사에 있는지 여기서 기사를 다시 열어 대조한다.
  2. 글에 나온 숫자는 근거 문장에 있는 숫자(또는 그것을 반올림·버림한 값)여야 한다.
  3. 오르고 내린 방향과 기준일이 우리 리포트와 같아야 한다.
하나라도 어긋나면 글 전체를 쓰지 않는다. 문장의 뜻까지 기계가 판정하지는 못한다.
반환하는 문제 설명에는 글 내용을 넣지 않는다 — 공개 저장소의 실행 기록에 남는다.
"""
from __future__ import annotations

import html
import ipaddress
import re
import socket
import time
from urllib.parse import urljoin, urlparse

import requests

HEAD_MAX, TEXT_MIN, TEXT_MAX = 40, 60, 260
TODAY_MIN, TODAY_MAX = 10, 80
QUOTE_MIN = 20
MARKETS = ("KOSPI", "KOSDAQ", "SPX", "NASDAQ")
BANNED = re.compile(r"추천|매수하세요|매도하세요|사세요|파세요|사야 |팔아야 |목표주가|목표가|오를 거예요|내릴 거예요"
                    r"|오를 것입니다|내릴 것입니다|https?:|[<>{}]")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
MAX_PAGE = 3_000_000


def _squash(s: str) -> str:
    """띄어쓰기·따옴표 모양 차이는 무시하고 글자만 비교한다."""
    return re.sub(r"[\s\"'‘’“”·…]+", "", html.unescape(s))


def _public(url: str) -> bool:
    """바깥 인터넷 주소만. 내부 주소를 열게 만드는 글을 막는다."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.port not in (None, 80, 443):
        return False
    try:
        return all(ipaddress.ip_address(i[4][0]).is_global for i in socket.getaddrinfo(u.hostname, None))
    except (OSError, ValueError):
        return False


def fetch_article(url: str) -> str:
    for _ in range(4):
        if not _public(url):
            return ""
        r = requests.get(url, timeout=20, allow_redirects=False, stream=True,
                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        if r.is_redirect:
            url = urljoin(url, r.headers.get("location", ""))
            continue
        if r.status_code != 200:
            raise OSError(f"HTTP {r.status_code}")
        raw = b""
        for part in r.iter_content(65536):
            raw += part
            if len(raw) > MAX_PAGE:
                break
        head = re.search(rb"charset=[\"']?([\w-]+)", raw[:4000])
        enc = head.group(1).decode() if head else (r.encoding or "utf-8")
        try:
            page = raw.decode(enc, "replace")
        except LookupError:
            page = raw.decode("utf-8", "replace")
        page = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I)
        return re.sub(r"<[^>]+>", " ", page)
    return ""


def _open(url: str, fetch) -> tuple[str, str]:
    """(본문, 못 연 이유). 신문사가 잠깐 막거나 느릴 수 있어 세 번까지 해 본다."""
    why = ""
    for wait in (0, 3, 6):
        time.sleep(wait)
        try:
            page = _squash(fetch(url))
        except Exception as exc:                          # noqa: BLE001
            why = str(exc) if str(exc).startswith("HTTP ") else type(exc).__name__
            continue
        if page:
            return page, ""
        why = "빈 화면"
    return "", why


def _numbers(text: str) -> list[str]:
    return [m.group(0).replace(",", "") for m in _NUM.finditer(text)]


def _backed(n: str, evidence: list[str]) -> bool:
    """11.89 → '12', 5238.44 → '5200' 처럼 덜 자세하게 말하는 것까지만 허용한다."""
    if n in evidence:
        return True
    v = float(n)
    digits = len(n.split(".")[1]) if "." in n else -(len(n) - len(n.rstrip("0")))
    step = 10.0 ** -digits
    for e in evidence:
        x = float(e)
        if v >= 2 and (abs(round(x / step) * step - v) < 1e-6 or abs(int(x / step + 1e-9) * step - v) < 1e-6):
            return True
    return False


def check(story: dict, date: str, changes: dict[str, float], kr_date: str = "", us_date: str = "",
          fetch=fetch_article) -> list[str]:
    """문제 목록. 비어 있으면 통과. changes 는 우리 리포트의 등락률 {'KOSPI': 1.93, …}."""
    try:
        return _check(story, date, changes, kr_date, us_date, fetch)
    except Exception as exc:                              # noqa: BLE001
        return [f"형식이 잘못됨({type(exc).__name__})"]


def _check(story, date, changes, kr_date, us_date, fetch) -> list[str]:
    bad: list[str] = []
    if story.get("date") != date:
        bad.append("날짜가 오늘이 아님")
    items = story.get("items")
    if not isinstance(items, list) or len(items) != 3:
        return bad + ["항목이 세 개가 아님"]

    if story.get("mode") != "weekly":
        for key, ours in (("kr_date", kr_date), ("us_date", us_date)):
            if ours and story.get(key) != ours:
                bad.append(f"기준일이 리포트와 다름({key})")
        facts = story.get("facts") or {}
        if not any(k in facts for k in ("KOSPI", "SPX")):
            bad.append("시장 방향이 없음")
        for k, way in facts.items():
            if k not in MARKETS or k not in changes:
                bad.append("리포트로 확인할 수 없는 시장이 있음")
                continue
            c = changes[k]
            ours = "up" if c > 0 else "down" if c < 0 else "flat"
            if way != ours:
                bad.append(f"{k} 방향이 리포트와 다름")

    pages: dict[str, str] = {}

    def verified(evidence) -> tuple[list[tuple[str, str]], bool]:
        """(기사에서 실제로 찾은 문장들, 기사에 없는 문장이 있었는지)"""
        found, missing = [], False
        for ev in evidence or []:
            url, quote = ev["url"], ev["quote"].strip()
            if len(_squash(quote)) < QUOTE_MIN:
                continue
            if url not in pages:
                pages[url], why = _open(url, fetch)
                if why:                                   # 기록용: 신문사 주소와 이유만
                    story.setdefault("unopened", []).append(f"{urlparse(url).hostname} {why}")
            if not pages[url]:
                continue                                  # 못 연 기사는 근거로 치지 않는다
            if _squash(quote) in pages[url]:
                found.append((url, quote))
            else:
                missing = True
        return found, missing

    for i, it in enumerate(items, 1):
        head, text = it["head"].strip(), it["text"].strip()
        if not head or len(head) > HEAD_MAX or not TEXT_MIN <= len(text) <= TEXT_MAX:
            bad.append(f"{i}번 길이가 맞지 않음")
        if BANNED.search(head + " " + text):
            bad.append(f"{i}번에 쓰면 안 되는 표현이 있음")
        quotes, missing = verified(it.get("evidence"))
        if missing:
            bad.append(f"{i}번 근거 문장이 기사에 없음")
        if not quotes:
            bad.append(f"{i}번 근거를 확인하지 못함")
            continue
        nums = _numbers(" ".join(q for _, q in quotes))
        if any(not _backed(n, nums) for n in _numbers(head + " " + text)):
            bad.append(f"{i}번 숫자가 근거에 없음")
        it["checked"] = list(dict.fromkeys(u for u, _ in quotes))

    # '오늘 볼 것'은 덤이다. 문제가 있으면 이 줄만 빼고 세 줄은 그대로 보낸다
    if story.get("today") is not None:
        try:
            why = _today_problem(story["today"], date, verified)
        except Exception as exc:                          # noqa: BLE001
            why = f"형식이 잘못됨({type(exc).__name__})"
        if why:
            story["today"] = None
            story["today_dropped"] = why
    return bad


def _says_day(quote: str, date: str) -> bool:
    """근거 문장에 오늘 날짜가 적혀 있는가. 남의 날 일정을 '오늘'이라고 하는 실수를 막는다."""
    month, day = int(date[5:7]), int(date[8:10])
    if re.search(rf"(?<!\d)0?{month}/0?{day}(?!\d)", quote):
        return True
    return any(m[1] is None or int(m[1]) == month
               for m in re.finditer(rf"(?:(\d+)월\s*)?(?<!\d)0?{day}일", quote))


def _today_problem(today: dict, date: str, verified) -> str:
    text = today["text"].strip()
    if not TODAY_MIN <= len(text) <= TODAY_MAX:
        return "길이가 맞지 않음"
    if BANNED.search(text):
        return "쓰면 안 되는 표현이 있음"
    quotes, missing = verified(today.get("evidence"))
    if missing:
        return "근거 문장이 기사에 없음"
    if not any(_says_day(q, date) for _, q in quotes):
        return "근거에 오늘 날짜가 없음"
    nums = _numbers(" ".join(q for _, q in quotes))
    if any(not _backed(n, nums) for n in _numbers(text)):
        return "숫자가 근거에 없음"
    today["checked"] = list(dict.fromkeys(u for u, _ in quotes))
    return ""


def mail_parts(story: dict) -> dict:
    """검사를 통과한 글에서 메일에 쓸 것: 세 줄, 메일 제목(그날의 가장 큰 이슈), 오늘 볼 것."""
    items = story["items"]
    lead = story.get("lead")
    lead = lead if type(lead) is int and 1 <= lead <= len(items) else 2
    return {"story": items, "subject": " ".join(items[lead - 1]["head"].split()),
            "today": story.get("today") or None}


def sources(item: dict) -> list[tuple[str, str]]:
    """검사에서 실제로 확인된 기사만 메일에 적는다."""
    names = {e["url"]: str(e.get("name") or urlparse(e["url"]).hostname) for e in item.get("evidence") or []}
    return [(names[u], u) for u in item.get("checked") or []][:2]

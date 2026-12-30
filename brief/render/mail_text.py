"""메일 본문 — 꽉 채운 세 문장.

카톡 세 줄은 200자 제한 때문에 짧다. 메일은 제한이 없으니 같은 자리에 더 많은 사실을 담는다.
문장은 전부 계산된 숫자를 틀에 끼운 것이다. 이유·전망·해석은 쓰지 않는다.
기준일이 다른 값은 한 문장에 섞지 않고, 재료가 없으면 그 부분만 빠진다.
"""
from __future__ import annotations

import html
import re
from datetime import date

from brief.interpret.rules import josa as _josa


def _eok(v: float) -> str:
    a = abs(v)
    return f"{a / 10_000:.1f}조 원" if a >= 10_000 else f"{a:,.0f}억 원"


def _j(word: str, pair: str) -> str:
    """조사. 괄호는 읽지 않고, 영문은 끝 글자 l·m·n 만 받침으로 본다(S-Oil, HMM)."""
    w = re.sub(r"\([^)]*\)$", "", word).strip()
    if w[-1:].lower() in ("l", "m", "n"):
        return pair.split("/")[0]
    return _josa(w, pair)


def _ro(num: str) -> str:
    return "으로" if num[-1:] in ("0", "3", "6") else "로"


def _day(iso: str) -> str:
    d = date.fromisoformat(str(iso))
    return f"{d.month}월 {d.day}일"


def _pct(text) -> float | None:
    m = re.fullmatch(r"([+-]?[\d,]*\.?\d+)%", str(text or "").strip().replace("−", "-"))
    return float(m.group(1).replace(",", "")) if m else None


def _moved(chg: float) -> str:
    """'1.95% 오른' / '0.40% 내린' / '변동 없는'"""
    if abs(chg) < 0.005:
        return "변동 없는"
    return f"{abs(chg):.2f}% {'오른' if chg > 0 else '내린'}"


def _closes(items: list[tuple[str, float, str]], pair: str) -> str:
    """'코스피는 1.95% 오른 6,971.35, 코스닥은 4.48% 오른 894.29로'"""
    body = ", ".join(f"{n}{_j(n, pair)} {_moved(c)} {v}" for n, c, v in items)
    return body + _ro(items[-1][2])


def _pick(payload: dict, names: dict[str, str]) -> list[tuple[str, float, str, str]]:
    rows = {r.get("id"): r for r in payload.get("dashboard") or []}
    out = []
    for i, name in names.items():
        r = rows.get(i) or {}
        chg = _pct(r.get("change"))
        if chg is not None and r.get("close"):
            out.append((name, chg, r["close"], r.get("asof") or ""))
    return out


def _spread(rows: list[dict]) -> tuple[str, str] | None:
    """등락률이 가장 높은 것과 가장 낮은 것. '강세·약세'라고 하면 다 내린 날 틀린 말이 된다."""
    if len(rows) < 2:
        return None
    s = sorted(rows, key=lambda r: -r["chg_pct"])
    hi, lo = s[0], s[-1]
    return (f"{hi['name']}({hi['chg_pct']:+.2f}%){_j(hi['name'], '이/가')}",
            f"{lo['name']}({lo['chg_pct']:+.2f}%){_j(lo['name'], '이/가')}")


def _detail(payload: dict, side: str) -> dict:
    """상세 자료는 지수와 기준일이 같을 때만 쓴다."""
    d = (payload.get("detail") or {}).get(side) or {}
    return d if d.get("date") and d["date"] == str(payload.get(f"{side}_date")) else {}


def _korea(payload: dict) -> str:
    idx = _pick(payload, {"KOSPI": "코스피", "KOSDAQ": "코스닥"})
    idx = [x for x in idx if x[3] == idx[0][3]]
    if not idx:
        return ""
    text = f"{_day(payload['kr_date'])} {_closes([x[:3] for x in idx], '은/는')} 마감"
    fx = _pick(payload, {"USDKRW": "원/달러 환율"})
    if fx and fx[0][3] == idx[0][3]:
        return f"{text}했고, 원/달러 환율은 {_moved(fx[0][1])} {fx[0][2]}원을 기록했습니다."
    return text + "했습니다."


def _flows(payload: dict) -> str:
    kr = _detail(payload, "kr")
    f = kr.get("foreign") or {}
    buy = [x for x in f.get("buy") or [] if x["net_eok"] > 0][:2]
    sell = [x for x in f.get("sell") or [] if x["net_eok"] < 0][:2]

    def names(xs: list) -> str:
        parts = [f"{x['name']}({_eok(x['net_eok'])})" for x in xs]
        joined = parts[0] if len(parts) == 1 else f"{parts[0]}{_j(xs[0]['name'], '과/와')} {parts[1]}"
        return joined + _j(xs[-1]["name"], "을/를")

    who = f"외국인은 {names(buy)} 가장 많이 사고 {names(sell)} 가장 많이 팔았" if buy and sell else ""
    sec = _spread(kr.get("sectors") or [])
    what = f"코스피 업종 등락률은 {sec[0]} 가장 높고 {sec[1]} 가장 낮았습니다." if sec else ""
    if who and what:
        return f"{who}으며, {what}"
    return who + "습니다." if who else what


def _us(payload: dict) -> str:
    idx = _pick(payload, {"SPX": "S&P 500", "NASDAQ": "나스닥"})
    idx = [x for x in idx if x[3] == idx[0][3]]
    if not idx:
        return ""
    text = f"미국은 {_day(payload['us_date'])} {_closes([x[:3] for x in idx], '이/가')} 마감했"
    us = _detail(payload, "us")
    big, sec = _spread(us.get("big") or []), _spread(us.get("sectors") or [])
    more = []
    if big:
        more.append(f"대형주 {len(us['big'])}곳 중 {big[0]} 가장 높고 {big[1]} 가장 낮았")
    if sec:
        more.append(f"업종 ETF 중 {sec[0]} 가장 높고 {sec[1]} 가장 낮았")
    if not more:
        return text + "습니다."
    return f"{text}고, 등락률은 {'으며, '.join(more)}습니다."


def _spare(payload: dict) -> str:
    """앞의 문장 하나가 재료 부족으로 빠졌을 때 채우는 문장."""
    got = _pick(payload, {"WTI": "국제유가(WTI)", "GOLD": "금"})
    if len(got) < 2:
        return ""
    unit = {"국제유가(WTI)": "배럴당", "금": "온스당"}
    parts = [f"{n}{_j(n, '은/는')} {unit[n]} {v}달러{f'({a} 기준)' if a else ''}로 {_moved(c)} 값"
             for n, c, v, a in got]
    return f"원자재 선물에서 {', '.join(parts)}입니다."


def build(payload: dict) -> list[str]:
    """새 거래일 데이터가 있는 날."""
    lines = [x for x in (_korea(payload), _flows(payload), _us(payload)) if x]
    if len(lines) < 3 and (extra := _spare(payload)):
        lines.append(extra)
    return lines


def build_weekly(payload: dict) -> list[str]:
    """월요일 — 지난주 국내, 지난주 미국과 환율, 이번 주 일정."""
    week = payload.get("week")
    if not week:
        return []
    moves = {m.id: m for m in week.moves}

    def closes(names: dict[str, str], pair: str) -> str:
        got = [(n, moves[i].change, f"{moves[i].close:,.{moves[i].decimals}f}")
               for i, n in names.items() if i in moves]
        return _closes(got, pair) if got else ""

    lines = []
    span = f"{week.start.month}/{week.start.day}~{week.end.month}/{week.end.day}"
    kr = closes({"KOSPI": "코스피", "KOSDAQ": "코스닥"}, "은/는")
    if kr:
        text = f"지난주({span}) {kr} 한 주를 마쳤"
        market = {"KOSPI": "코스피", "KOSDAQ": "코스닥"}
        fl = [f"{market[f['market']]}에서 {_eok(f['total_eok'])}을 "
              f"{'순매수' if f['total_eok'] > 0 else '순매도'}" for f in week.flows]
        lines.append(f"{text}고, 외국인은 {'하고 '.join(fl)}했습니다." if fl else f"{text}습니다.")

    us = closes({"SPX": "S&P 500", "NASDAQ": "나스닥"}, "이/가")
    if us:
        text = f"미국은 지난주 {us} 마감"
        fx = moves.get("USDKRW")
        lines.append(f"{text}했고, 원/달러 환율은 한 주 동안 {_moved(fx.change)} "
                     f"{fx.close:,.{fx.decimals}f}원이 됐습니다." if fx else f"{text}했습니다.")

    key = sorted((e for e in payload.get("events") or [] if e.importance >= 2),
                 key=lambda e: (-e.importance, e.day))[:3]
    if key:
        key.sort(key=lambda e: e.day)
        names = ", ".join(
            f"{e.when()} {'미국 ' if e.region == 'US' and not e.title.startswith(('미국', 'FOMC')) else ''}"
            f"{e.title}" for e in key)
        lines.append(f"이번 주 주요 일정은 {names}입니다.")
    return lines


def from_message(message: str) -> list[str]:
    """메일용 문장이 없는 날(휴장 안내 등)은 카톡 메시지의 번호 붙은 줄을 그대로 쓴다."""
    return [m.group(1).strip() for x in message.splitlines()
            if (m := re.match(r"\s*\d+\.\s+(.+)", x))]


def colored(line: str, up: str, down: str) -> str:
    """오른 숫자는 빨강, 내린 숫자는 파랑. 문장 안에서 숫자만 눈에 띄게 한다."""
    def paint(m: re.Match) -> str:
        t = m.group(0)
        color = down if t.startswith("-") or "내" in t else up
        return f'<b style="color:{color};white-space:nowrap">{t}</b>'
    return re.sub(r"[+-]\d[\d,.]*%|\d[\d,.]*% (?:오른|내린)", paint,
                  html.escape(line)).replace("억 원", "억&nbsp;원").replace("조 원", "조&nbsp;원")

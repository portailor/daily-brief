"""아침 글을 쓰는 클라우드 작업에 건네는 쪽지 (data/basis.json).

리포트는 구독자만 여는 곳으로 옮겼고, 글 쓰는 작업은 공개 저장소만 읽는다. 그래서 글을 쓰는 데 필요한
것만 남긴다: 기준일, 네 지수의 등락률, 많이 움직인 업종·종목 이름, 기사 주소.
공개 저장소에 커밋되므로 리포트 본문·지수 값·종목 수치·기사 제목·구독 주소는 넣지 않는다.
"""
from __future__ import annotations

from brief.render import mail_text

INDICES = ("KOSPI", "KOSDAQ", "SPX", "NASDAQ")


def _sectors(block: dict, up: bool, n: int = 2) -> list[str]:
    rows = [s for s in block.get("sectors") or [] if isinstance(s.get("chg_pct"), (int, float))]
    rows = [s for s in rows if (s["chg_pct"] > 0) == up and s["chg_pct"] != 0]
    return [s["name"] for s in sorted(rows, key=lambda s: s["chg_pct"], reverse=up)[:n]]


def build(box: dict, themes: dict, mode: str) -> dict:
    detail = box.get("detail") or {}
    kr, us = detail.get("kr") or {}, detail.get("us") or {}
    issue = {side: [i["name"] for i in kr.get("issues") or [] if i.get("side") == side][:5] for side in ("up", "down")}
    changes = {r["id"]: c for r in box.get("dashboard") or []
               if r.get("id") in INDICES and (c := mail_text._pct(r.get("change"))) is not None}
    urls = [n.get("url") for t in themes.get("themes") or [] for n in t.get("news") or []]
    return {"date": box.get("brief_date", ""), "mode": mode, "is_new": bool(box.get("is_new")),
            "kr_date": box.get("kr_date", ""), "us_date": box.get("us_date", ""),
            "changes": changes,
            "movers": {"kr_up": _sectors(kr, True) + issue["up"], "kr_down": _sectors(kr, False) + issue["down"],
                       "us_up": _sectors(us, True), "us_down": _sectors(us, False)},
            "news": list(dict.fromkeys(u for u in urls if u))}

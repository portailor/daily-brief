"""지난 리포트(main 의 docs/)를 새 사이트 보관함(Cloudflare KV)으로 복사한다.

  python scripts/move_reports.py          무엇을 옮길지만 보여 준다
  python scripts/move_reports.py --go     실제로 복사한다

이미 올라가 있는 날은 건드리지 않으므로 몇 번을 돌려도 된다 (합치는 날 빠진 날짜를 채울 때도 쓴다).
한 편씩 /admin/report 로 올리면 목록(index)을 읽고 고쳐 쓰기를 백 번 가까이 하게 되는데, KV 는 방금 쓴 값을
바로 돌려주지 않을 수 있어 날짜가 빠진다. 그래서 목록까지 만들어 한꺼번에 넣는다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parent.parent
WORKER = ROOT / "worker"
SRC = "origin/main"


def report_dates(files: Iterable[str]) -> list[str]:
    hits = (re.fullmatch(r"docs/(\d{4}-\d{2}-\d{2})\.html", f) for f in files)
    return sorted(m[1] for m in hits if m)


def entries(dates: list[str], keys: set[str], index: list[str], read: Callable[[str], str]) -> list[dict]:
    """넣을 것들. 목록은 맨 뒤 — 본문보다 먼저 보이면 빈 링크가 생긴다."""
    out = []
    for d in dates:
        if f"report:{d}" not in keys:
            out += [{"key": f"report:{d}", "value": read(d)}, {"key": f"build:{d}", "value": f"{d}-moved"}]
    merged = sorted(set(index) | set(dates))
    if out or merged != sorted(index):
        out.append({"key": "index", "value": json.dumps(merged)})
    return out


def _git(*a: str) -> bytes:
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, check=True).stdout


def _kv(*a: str) -> str:
    npx = shutil.which("npx") or "npx"
    res = subprocess.run([npx, "wrangler", "kv", *a, "--binding", "REPORTS", "--remote"], cwd=WORKER,
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode:
        raise SystemExit(f"✗ wrangler kv {a[0]} {a[1]} 실패\n{res.stderr[-600:]}")
    return res.stdout


def main() -> int:
    _git("fetch", "-q", "origin", "main")
    dates = report_dates(_git("ls-tree", "--name-only", SRC, "docs/").decode().split())
    keys = {k["name"] for k in json.loads(_kv("key", "list"))}
    # 목록을 못 읽은 것과 비어 있는 것을 섞지 않는다 — 섞으면 덮어써서 날짜를 잃는다
    index = json.loads(_kv("key", "get", "index", "--text")) if "index" in keys else []
    todo = entries(dates, keys, index, lambda d: _git("show", f"{SRC}:docs/{d}.html").decode("utf-8"))
    new = [e["key"][7:] for e in todo if e["key"].startswith("report:")]
    print(f"지난 리포트 {len(dates)}편 · 이미 있음 {len(dates) - len(new)}편 · 옮길 것 {len(new)}편"
          + (f" ({new[0]} ~ {new[-1]})" if new else ""))
    if not todo or "--go" not in sys.argv:
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "bulk.json"
        f.write_text(json.dumps(todo, ensure_ascii=False), encoding="utf-8")
        _kv("bulk", "put", str(f))
    print(f"✓ {len(new)}편 복사")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

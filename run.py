"""매일 아침 실행되는 진입점.

  python run.py                전체: 수집 → 계산 → 채점 → 리포트 → 발행 → 발송
  python run.py --no-send      발송 없이 리포트까지만
  python run.py --send-only    만들어 둔 메시지(outbox)만 발송
  python run.py --upload-only  만들어 둔 리포트(data/site)만 Worker 로 올리기
                 (--alert-on-failure 를 붙이면 실패할 때 동화님께 카톡 한 줄)
  python run.py --no-fetch     수집 없이 기존 데이터로
  python run.py --no-publish   업로드·커밋 없이
  python run.py --weekly       요일과 상관없이 주간 정리로
  python run.py --force        일요일에도 실행

요일별 동작 (한국시간)
  화~토  일일 브리핑 — 전날 한국·미국 마감 반영
  일     쉼 — 새로 마감된 거래가 없다
  월     주간 정리 + 이번 주 일정 — 일요일과 데이터가 같으므로 한 주를 묶어 본다

발송은 반드시 리포트가 웹에 올라간 뒤에 한다.
예전에는 카톡이 먼저 도착하고 리포트는 그 뒤에 올라가서, 곧바로 링크를
누르면 전날 페이지가 보였다. 그래서 생성 단계는 보낼 메시지를 outbox 에
남겨두고, 발송 단계는 링크가 실제로 열리는지 확인한 다음에 보낸다.

설계 원칙: 한 단계가 실패해도 나머지는 진행한다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from brief import clock, db                             # noqa: E402
from brief.collect import results as results_mod  # noqa: E402
from brief.analyze import metrics                       # noqa: E402
from brief.collect import crypto, detail, flows, housing, macro, market, realestate  # noqa: E402
from brief.deliver import subscribers                   # noqa: E402
from brief.render import kakao_text, mail_text, report             # noqa: E402

LOG_PATH = ROOT / "data" / "run.log"
OUTBOX = ROOT / "data" / "outbox.json"
BASIS = ROOT / "data" / "basis.json"      # 커밋된다 — 글 쓰는 작업에 건네는 쪽지
STATE = ROOT / "data" / "state.json"      # 커밋된다 — 마지막으로 보낸 거래일 기록


def log(msg: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] {msg}"
    print(line)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def step(name: str, fn, *args, **kwargs):
    """한 단계 실행. 실패해도 예외를 삼키고 계속 간다."""
    try:
        return fn(*args, **kwargs), None
    except Exception as exc:                              # noqa: BLE001
        log(f"✗ {name} 실패: {type(exc).__name__}: {exc}")
        traceback.print_exc(file=sys.stderr)
        return None, f"{name}({type(exc).__name__})"


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def sync_before_publish() -> bool:
    """발행할 실행이라면, 파일을 새로 만들기 '전에' 원격을 받아 둔다.

    클라우드가 매일 아침 기록 파일을 커밋한다. 로컬에서 먼저 파일을
    다시 만든 뒤에 받으면 같은 파일끼리 충돌한다(2026-09-15 실제로 발생).
    """
    import subprocess
    run_git = lambda *a: subprocess.run(                      # noqa: E731
        ["git", *a], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})

    if run_git("rev-parse", "--git-dir").returncode != 0:
        return True
    tracked = ["data/predictions.csv", "data/state.json", "data/seoul_highs.json"]
    if run_git("status", "--porcelain", "--", *tracked).stdout.strip():
        # 이전 로컬 실행이 남긴 결과물 — 어차피 이번 실행에서 다시 만든다
        run_git("checkout", "--", *tracked)
    res = run_git("pull", "--rebase", "-q", "origin", "main")
    if res.returncode != 0:
        run_git("rebase", "--abort")
        log(f"△ 원격 변경을 받지 못했습니다: {res.stderr.strip()[:160]}")
        return False
    return True


def publish(message: str) -> bool:
    """기록 파일을 커밋·푸시한다 (로컬 실행용 — 클라우드는 워크플로우가 커밋한다).

    리포트 자체는 Worker 로 올린다(upload_only). 공개 저장소에는 더 올리지 않는다.
    """
    import subprocess

    def git(*a, timeout=90):
        # Windows 기본 인코딩(cp949)으로 읽으면 한글 커밋 메시지에서 깨진다.
        return subprocess.run(["git", *a], cwd=ROOT, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})

    if git("rev-parse", "--git-dir").returncode != 0:
        log("△ git 저장소가 아닙니다. 리포트 발행을 건너뜁니다.")
        return False

    # 리베이스·병합이 멈춰 있는 상태에서 커밋하면, 스테이징된 다른 변경까지
    # 엉뚱한 메시지로 함께 커밋된다(2026-09-15 실제로 발생). 그런 때는 발행하지 않는다.
    git_dir = ROOT / git("rev-parse", "--git-dir").stdout.strip()
    if any((git_dir / d).exists() for d in ("rebase-merge", "rebase-apply", "MERGE_HEAD")):
        log("△ git 리베이스/병합이 진행 중이라 발행을 건너뜁니다.")
        return False
    if git("symbolic-ref", "-q", "HEAD").returncode != 0:
        log("△ 브랜치에 있지 않아(detached HEAD) 발행을 건너뜁니다.")
        return False

    git("add", "data/predictions.csv", "data/state.json",
        *(["data/seoul_highs.json"] if (ROOT / "data" / "seoul_highs.json").exists() else []))
    if not git("diff", "--cached", "--quiet").returncode:
        log("  기록 파일 변경 없음 — 커밋 생략")
        return True

    res = git("commit", "-m", message)
    if res.returncode != 0:
        log(f"△ 커밋 실패: {res.stderr.strip()[:120]}")
        return False

    res = git("push", "origin", "HEAD", timeout=120)
    if res.returncode != 0:
        log(f"△ 푸시 실패: {res.stderr.strip()[:160]}")
        return False

    log("✓ 기록 파일 발행 완료")
    return True


def wait_until_live(date: str, build_id: str, timeout_s: int = 300) -> bool:
    """방금 올린 리포트가 Worker 에 반영될 때까지 기다린다.

    같은 날짜 리포트가 이미 올라가 있을 수 있어, 올라가 있다는 것만으로는 안 된다.
    Worker 가 기억하는 빌드 번호가 방금 만든 것과 같은지 본다.
    """
    if not subscribers.configured():
        # 토큰이 없으면 확인이 영원히 불가능하다. 300초를 허비하지 않는다.
        log("△ 관리 토큰(SITE_ADMIN_TOKEN)이 없어 리포트 반영 확인을 건너뜁니다")
        return False
    deadline = time.time() + timeout_s
    conn_fails = 0
    while time.time() < deadline:
        try:
            if subscribers.report_build_id(date) == build_id:
                return True
            conn_fails = 0
        except Exception as exc:                          # noqa: BLE001
            # 확인은 덤이다 — 이상한 응답으로 카톡 발송이 막히면 안 된다.
            # 메시지에 주소가 섞일 수 있어 종류만 남긴다.
            log(f"  반영 확인 응답 이상 ({type(exc).__name__})")
            status = getattr(exc, "status", None)
            # 4xx(토큰 틀림 등)는 기다려도 안 바뀐다. 연결이 두 번 연달아 안 되면 Worker 가 멈춘 것.
            # 어느 쪽이든 5분을 허비하지 말고 바로 보낸다 (친구 카톡이 늦어지는 쪽이 더 나쁘다).
            if isinstance(status, int) and 400 <= status < 500:
                return False
            if isinstance(exc, subscribers.SubscriberApiError) and status is None:
                conn_fails += 1
                if conn_fails >= 2:
                    return False
            else:
                conn_fails = 0
        time.sleep(10)
    return False


UPLOAD_FAILED_ALERT = "리포트 업로드 실패 — 링크가 열리지 않을 수 있어요"


def upload_only(alert_on_failure: bool = False) -> int:
    """data/site 의 리포트를 Worker 로 올린다. 이미 올라가 있어 건너뛰라고 표시됐으면 아무것도 안 한다.

    alert_on_failure: 발송 직전 두 번째 시도용. 그래도 실패하면 동화님께 알린다 —
    친구들 링크가 하루 종일 404 가 되는데 아무도 모르는 일을 막는다. 알림에 주소·열쇠는 넣지 않는다.
    """
    try:
        rc = _upload_only()
    except Exception as exc:                              # noqa: BLE001
        # 예외 문자열에 주소가 들어갈 수 있어 종류만 남긴다
        log(f"✗ 리포트 업로드 실패 ({type(exc).__name__})")
        rc = 1
    if rc and alert_on_failure:
        _alert_owner(UPLOAD_FAILED_ALERT)
    return rc


def _upload_only() -> int:
    box = _read_json(OUTBOX)
    if box.get("skip"):
        log("오늘은 리포트가 없는 날입니다 — 업로드 생략")
        return 0
    date, build_id = box.get("brief_date"), box.get("build_id")
    if not date or not build_id:
        log("✗ 올릴 리포트 정보(outbox)가 없습니다. 먼저 생성 단계를 실행하세요.")
        return 1
    if box.get("upload") is False:
        log(f"  이미 올라가 있는 오늘 리포트를 그대로 둡니다 (빌드 {build_id}) — 업로드 생략")
        return 0
    page = report.OUT_DIR / f"{date}.html"
    if not page.exists():
        log(f"✗ 리포트 파일이 없습니다: {page}")
        return 1
    try:
        subscribers.upload_report(date, page.read_text(encoding="utf-8"), build_id)
    except subscribers.SubscriberApiError as exc:
        log(f"✗ 리포트 업로드 실패: {exc}")
        return 1
    log(f"✓ 리포트 업로드 완료: {date}")
    return 0


# ─────────────────────────────────────────────────────────────
#  생성
# ─────────────────────────────────────────────────────────────

def _git(*a):
    import subprocess
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _published_today(date: str) -> str | None:
    """오늘 리포트가 Worker 에 이미 올라가 있으면 그 빌드 번호. 없거나 확인 불가면 None."""
    try:
        return subscribers.report_build_id(date)
    except Exception as exc:                              # noqa: BLE001
        log(f"△ 올라간 리포트를 확인하지 못했습니다 ({type(exc).__name__})")
        return None


def generate(args) -> int:
    log("=" * 52)
    today = clock.today_kst()

    if today.weekday() == 6 and not (args.force or args.weekly):
        log("일요일 — 새로 마감된 거래가 없어 쉬는 날입니다")
        _write_json(OUTBOX, {"skip": True, "brief_date": today.isoformat()})
        return 0

    mode = "weekly" if (args.weekly or today.weekday() == 0) else "daily"
    log(f"브리핑 생성 시작 ({'주간 정리' if mode == 'weekly' else '일일'})")
    failures: list[str] = []

    db.init()

    # 클라우드에서는 매 실행이 빈 DB로 시작한다. 예측 기록만 되살린다.
    with db.session() as conn:
        restored = db.import_predictions(conn)
    if restored:
        log(f"✓ 예측 기록 {restored}건 복원")

    if not args.no_fetch:
        r, err = step("시세 수집", market.collect)
        if err:
            failures.append(err)
        elif r:
            log(f"✓ 시세: {len(r.ok)}건 / {r.rows_written} rows")
            if r.failed:
                failures.append(f"시세일부({','.join(r.failed)})")

        n, err = step("한국 지수(KRX 공식)", flows.collect_indices)
        if err:
            failures.append(err)
        elif n:
            log(f"✓ 한국 지수 KRX 공식값: {n} rows")

        r, err = step("거시지표 수집", macro.collect)
        if err:
            failures.append(err)
        elif r:
            log(f"✓ 거시: {len(r.ok)}건 / {r.rows} rows")
            if r.failed:
                failures.append(f"거시일부({','.join(r.failed)})")

        r, err = step("수급 수집", flows.collect)
        if err:
            failures.append(err)
        elif r:
            if r.failed:
                log(f"△ 수급: {r.summary()}")
                failures.append(f"수급({','.join(r.failed)})")
            else:
                log(f"✓ 수급: {r.rows} rows")

        with db.session() as conn:
            removed = db.purge_unfinished(conn)
        if removed:
            log(f"  미마감·주말 행 {removed}건 제거")

        n, err = step("파생지표 계산", metrics.run)
        if err:
            failures.append(err)
        else:
            log(f"✓ 지표 계산: {n} rows")

        re_data, err = step("부동산", realestate.collect)
        if err:
            failures.append(err)
        elif re_data:
            if re_data.get("missing"):
                log(f"△ 부동산 일부: {', '.join(re_data['missing'])}")
            else:
                log("✓ 부동산: 주간·월간·미국")

        hs, err = step("청약·실거래", housing.collect)
        if err:
            failures.append(err)
        elif hs:
            if hs.get("missing"):
                log(f"△ 청약·실거래 일부: {', '.join(hs['missing'])}")
            else:
                log(f"✓ 청약·실거래: 일정 {len(hs['upcoming'])} · 결과 {len(hs['results'])}")

        cx, err = step("코인", crypto.collect)
        if err:
            failures.append(err)
        elif cx:
            if cx.get("missing"):
                log(f"△ 코인 일부: {', '.join(cx['missing'])}")
            else:
                log(f"✓ 코인: {cx['asof']} 기준")

        tn, err = step("주제별 뉴스", _theme_news)
        if err:
            failures.append(err)
        elif tn:
            n = sum(len(t["news"]) for t in tn["themes"])
            log(f"✓ 주제별 뉴스: {n}건" + (f" (△ {', '.join(tn['missing'])})" if tn.get("missing") else ""))

        d, err = step("종목·업종 상세", detail.collect)
        if err:
            failures.append(err)
        elif d:
            probs = [x for x in (d.get("kr", {}).get("error"), d.get("us", {}).get("error")) if x]
            probs += d.get("kr", {}).get("errors", [])
            if probs:
                log(f"△ 상세 일부 실패: {', '.join(probs)}")
                failures.append("상세일부")
            else:
                log(f"✓ 종목·업종 상세: 국내 {d.get('kr', {}).get('date')} · 미국 {d.get('us', {}).get('date')}")

    result, err = step("리포트 생성", report.render, mode=mode)
    if err or result is None:
        log("✗ 리포트를 만들지 못했습니다. 중단합니다.")
        return 1

    path, payload = result

    # 오늘 페이지가 이미 게시돼 있는데 이번 실행에서 핵심 수집이 실패했다면,
    # 더 빈약한 페이지로 덮어쓰지 않는다. (9/22 오후 수동 실행에서 KRX 응답이 비어
    # 종목·업종·외국인 매매 칸이 빠진 페이지가 아침 페이지를 덮었다.)
    # 오늘 첫 실행이라 비교할 페이지가 없으면, 빠진 게 있어도 그대로 게시한다.
    # 이제 게시 장소는 Worker 다 — 덮어쓰지 않으려면 업로드를 건너뛰고, 발송 단계가
    # 올라가 있는 빌드 번호로 반영을 확인하게 한다.
    critical = [f for f in failures if any(k in f for k in ("한국 지수", "수급", "상세", "시세"))]
    upload = True
    build_id = payload["build_id"]
    remote = _published_today(today.isoformat()) if critical else None
    if remote:
        upload, build_id = False, remote
        log(f"△ 핵심 수집 실패({', '.join(critical)}) — 이미 게시된 오늘 페이지를 그대로 둡니다")
    log(f"✓ 리포트: {path.parent / payload['page_name']}")
    log(f"  {payload['basis']}")

    card = payload["score"]
    if card.hit + card.miss:
        log(f"✓ 채점: {card.hit}/{card.hit + card.miss} 적중")

    with db.session() as conn:
        saved = db.export_predictions(conn)
    log(f"✓ 예측 기록 {saved}건 저장")

    # ── 새 거래일 데이터가 있는가 ───────────────────────────
    # 한국·미국 대표 지수의 기준일이 지난번 브리핑과 같으면 주말·휴장이다.
    # 같은 날 다시 돌린 경우(수동 재실행)는 새 브리핑으로 취급한다.
    state = _read_json(STATE)
    is_new = (payload["market_key"] != state.get("market_key")
              or state.get("brief_date") == today.isoformat())

    if mode == "weekly":
        # 주간 정리는 새 거래가 없어도 보낸다 — 원래 그런 날을 위한 메시지다
        is_new = True
        message = kakao_text.build_weekly(payload)
        _write_json(STATE, results_mod.mark_shown(
            {**state, "market_key": payload["market_key"], "brief_date": today.isoformat()},
            payload.get("results", []), today))
        log(f"  주간 정리: {payload['week'].period if payload['week'] else '-'}")
    elif is_new:
        message = kakao_text.build(payload)
        _write_json(STATE, results_mod.mark_shown(
            {**state, "market_key": payload["market_key"], "brief_date": today.isoformat()},
            payload.get("results", []), today))
        log(f"  결론: {payload['verdict']['headline']}")
    else:
        message = kakao_text.build_no_new_data(payload, today.weekday())
        log(f"  새 거래 데이터 없음 (지난 브리핑 {state.get('brief_date')}) — 안내만 보냅니다")

    # 메일은 카톡보다 길게 쓴다. 휴장 안내만 하는 날은 비워 두어 카톡 문장을 그대로 쓴다.
    mail_lines = None
    if is_new:
        make = mail_text.build_weekly if mode == "weekly" else mail_text.build
        mail_lines, err = step("메일 문장", make, payload)
        if err:
            failures.append("메일 문장")

    # 열쇠 없는 주소. 사람별 열쇠 링크는 발송할 때 붙인다.
    link = subscribers.report_link(today.isoformat(), None)

    # 쇼츠 — 카톡과 같은 내용을 캐릭터가 읽는 영상. 올리기는 발송 단계에서 한다.
    # 새 거래가 없는 날(안내만 보내는 날)은 만들지 않는다.
    shorts = None
    if is_new and not cfg_shorts().get("make", True):
        log("  쇼츠 만들기 꺼짐 (settings.yaml shorts.make)")
    elif is_new:
        shorts, err = step("쇼츠 영상", _make_shorts, payload, message,
                           weekly=(mode == "weekly"), link=link)
        if err:
            failures.append("쇼츠 영상")
        elif shorts:
            log(f"✓ 쇼츠 영상: {shorts['path']}")

    # 잠깐! 경제 용어 — 공개하는 요일(settings.yaml shorts.term_days)의 아침 실행에서 만들어
    # 그날 저녁에 예약 공개. 일요일 것은 브리핑이 없으니 토요일 실행에서 미리 (10/5 동화님: 주 4회)
    term_shorts = None
    slot = term_slot(today, cfg_shorts())
    if slot:
        term_shorts, err = step("경제 용어 쇼츠", _make_term, payload,
                                _read_json(STATE).get("terms_done", []))
        if err:
            failures.append("경제 용어 쇼츠")
        elif term_shorts:
            term_shorts["slot"] = slot
            log(f"✓ 경제 용어 쇼츠: {term_shorts['path']} ({slot} 공개 예정)")

    box = {"message": message, "link": link,
           "build_id": build_id, "upload": upload,
           "brief_date": today.isoformat(), "is_new": is_new,
           # 수집 없이(--no-fetch) 만든 것은 옛 데이터일 수 있는 미리보기다.
           # 9/21, 로컬 미리보기를 오늘 것으로 알고 친구에게 보냈다가 숫자가
           # 전부 틀렸다(코스피 주간 -3.26% → 실제 -0.23%). 보내지 못하게 막는다.
           "fetched": not args.no_fetch,
           "mail_lines": mail_lines,
           "kr_date": str(payload.get("kr_date") or ""),
           "us_date": str(payload.get("us_date") or ""),
           "dashboard": payload.get("dashboard", []),
           "detail": payload.get("detail", {}),
           "shorts": shorts, "term_shorts": term_shorts}
    _write_json(OUTBOX, box)
    step("글쓰기 쪽지", _write_basis, box, mode)
    log(f"✓ 발송 대기 메시지 준비 ({len(message)}자)")

    if failures:
        log("⚠ 일부 단계 실패: " + ", ".join(failures))
    return 0


# ─────────────────────────────────────────────────────────────
#  발송
# ─────────────────────────────────────────────────────────────

def _write_basis(box: dict, mode: str) -> None:
    from brief.render import writer_note                  # noqa: PLC0415
    _write_json(BASIS, writer_note.build(box, mode))


def _theme_news():
    from brief.collect import theme_news                  # noqa: PLC0415
    return theme_news.collect()


def cfg_shorts() -> dict:
    import yaml                                           # noqa: PLC0415
    return (yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
            .get("shorts") or {})


def term_slot(today, sc: dict) -> str | None:
    """오늘 실행에서 만들 경제 용어 쇼츠의 공개 시각(ISO) — 없으면 None.
    term_days: 0=월 … 6=일. 일요일 것은 토요일에 만든다 (일요일엔 실행이 없다)."""
    from datetime import timedelta                        # noqa: PLC0415
    days = sc.get("term_days", [0, 2, 4, 6])
    at = sc.get("term_time", "19:00")
    if today.weekday() in days and today.weekday() != 6:
        day = today
    elif today.weekday() == 5 and 6 in days:
        day = today + timedelta(days=1)
    else:
        return None
    return f"{day.isoformat()}T{at}:00+09:00"


def _make_term(payload, done):
    from brief.shorts import render as shorts_render      # noqa: PLC0415
    return shorts_render.make_term(payload, done)


def _playlist(url: str, sc: dict, kind: str) -> None:
    """올린 영상을 재생목록에 — 실패해도 영상은 이미 올라가 있다."""
    from brief.deliver import youtube                     # noqa: PLC0415
    pid = (sc.get("playlists") or {}).get(kind)
    if pid:
        _, err = step(f"재생목록({kind})", youtube.add_to_playlist, youtube.video_id(url), pid)
        if not err:
            log(f"✓ 재생목록 추가 ({kind})")


def upload_term(box: dict, cfg: dict) -> None:
    """경제 용어 쇼츠 — term_slot 시각에 예약 공개. 올린 용어는 terms_done 에 남긴다."""
    from brief.deliver import youtube                     # noqa: PLC0415
    ts = box.get("term_shorts")
    sc = cfg.get("shorts") or {}
    if not ts or not sc.get("upload", False) or not Path(ts["path"]).exists():
        return
    done = _read_json(STATE).get("terms_done", [])
    if ts["id"] in done:
        log(f"  경제 용어 '{ts['id']}' 은 이미 올렸습니다")
        return
    url, status = youtube.upload(ts["path"], ts["title"], ts["description"],
                                 privacy=sc.get("privacy", "public"),
                                 tags=["경제용어", "경제공부", "재테크", "하차니", "쇼츠"], category="27",
                                 publish_at=ts["slot"])
    _write_json(STATE, {**_read_json(STATE), "terms_done": [*done, ts["id"]]})
    log(f"✓ 경제 용어 쇼츠 업로드 ({ts['id']}): {url} ({status}, {ts['slot']} 공개)")
    _playlist(url, sc, "terms")
    thumb = ts.get("thumb")
    if thumb and Path(thumb).exists():
        step("경제 용어 썸네일", youtube.set_thumbnail, youtube.video_id(url), thumb)


def _make_shorts(payload, message, weekly, link):
    # 가져오기도 단계 안에서 — 영상 도구가 없어도 브리핑 생성은 멈추지 않게
    from brief.shorts import render as shorts_render      # noqa: PLC0415
    return shorts_render.make(payload, message, weekly=weekly, link=link)


def upload_shorts(box: dict, cfg: dict) -> None:
    from brief.deliver import youtube                     # noqa: PLC0415
    sc = cfg.get("shorts") or {}
    shorts = box.get("shorts")
    if not sc.get("upload", False):
        log("  쇼츠 올리기 꺼짐 (settings.yaml shorts.upload)")
        return
    if not shorts or not Path(shorts["path"]).exists():
        log("  올릴 쇼츠 영상이 없습니다")
        return
    if not youtube.configured():
        log("  유튜브 자격증명 없음 — 쇼츠 올리기 생략 (scripts/youtube_auth.py)")
        return
    # 대기열 영상(애니메이션 등)이 오늘 조건에 맞으면 브리핑보다 먼저. 실패해도 브리핑은 올린다.
    step("대기열 영상 올리기", upload_queued, box, shorts, sc)
    url, status = youtube.upload(shorts["path"], shorts["title"], shorts["description"],
                                 privacy=sc.get("privacy", "public"))
    log(f"✓ 쇼츠 업로드: {url} ({status})")
    _playlist(url, sc, "brief")
    # 썸네일 — 첫 장면(날짜·오늘 이야기할 것·웃는 하차니). 실패해도 영상은 이미 올라가 있다.
    thumb = shorts.get("thumb")
    if thumb and Path(thumb).exists():
        _, err = step("쇼츠 썸네일", youtube.set_thumbnail, youtube.video_id(url), thumb)
        if not err:
            log("✓ 쇼츠 썸네일 설정")


def upload_queued(box: dict, shorts: dict, sc: dict) -> None:
    from brief.deliver import queue, youtube              # noqa: PLC0415
    state = _read_json(STATE)
    done = state.get("queue_done", [])
    item = queue.due(queue.load(), box.get("brief_date", ""), shorts.get("mood", ""), done)
    if not item:
        return
    url, status = youtube.upload(ROOT / item["file"], item["title"], item["description"],
                                 privacy=sc.get("privacy", "public"), tags=item.get("tags"),
                                 category=item.get("category", "25"))
    _write_json(STATE, {**_read_json(STATE), "queue_done": [*done, item["id"]]})
    log(f"✓ 대기열 영상 업로드 ({item['id']}): {url} ({status})")
    _playlist(url, sc, "episodes")


SEND_NOBODY = 75   # 아무에게도 못 보냄 — 한 곳이라도 갔으면 0 이라 다시 보낼 일이 없다


def _with_version(url: str, build_id: str) -> str:
    """주소 끝에 v=빌드번호. 이미 ?k= 가 있으면 & 로 잇는다(? 가 두 번 생기지 않게).
    폰 브라우저가 예전에 연 페이지를 캐시해 둔 경우를 피하려는 값이다."""
    parts = urlsplit(url)
    v = f"v={quote(build_id or '', safe='')}"
    return urlunsplit(parts._replace(query=f"{parts.query}&{v}" if parts.query else v))


def send() -> int:
    box = _read_json(OUTBOX)
    if box.get("skip"):
        log("오늘은 발송하지 않는 날입니다")
        return 0
    if not box.get("message"):
        log("✗ 보낼 메시지가 없습니다. 먼저 생성 단계를 실행하세요.")
        return 1
    if box.get("fetched") is False:
        log("✗ 이 메시지는 데이터를 새로 받지 않고(--no-fetch) 만든 미리보기라 보내지 않습니다. "
            "옛 숫자일 수 있습니다. 수집부터 다시 돌리세요.")
        return 1

    # 링크는 받는 곳마다 다르다. 로그에는 열쇠 없는 link 만 남긴다 — 열쇠 링크는 절대 찍지 않는다.
    date, build_id = box.get("brief_date", ""), box.get("build_id", "")
    link = box.get("link")                                # 열쇠 없는 주소
    plain = None                                          # 열쇠 없는 주소 + v= (옛 메일 수신자용)
    if link:
        if wait_until_live(date, build_id):
            log(f"✓ 새 리포트 반영 확인: {link}")
        else:
            # 반영이 늦어도 본문은 보낸다. 몇 분 뒤면 새 내용으로 열린다.
            log(f"△ 새 리포트가 아직 반영되지 않았지만 발송합니다: {link}")
        plain = _with_version(link, build_id)

    def keyed(key: str | None) -> str | None:
        """사람별 열쇠 링크. 열쇠가 없으면 열쇠 없는 링크(소개 화면)."""
        if not link:
            return None
        key = (key or "").strip() or None
        return _with_version(subscribers.report_link(date, key), build_id) if key else plain

    # 누구에게 보내나. '나에게 보내기'는 끌 수 있다 — 동화님이 친구들에게 보낸 메시지를
    # 자기 카톡에서 그대로 보게 되어, 같은 브리핑이 두 번 오는 셈이라 9/22 에 껐다.
    import yaml                                           # noqa: PLC0415
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    to_me = (cfg.get("delivery") or {}).get("send_to_me", True)

    from brief.deliver import friends, kakao, mailer      # noqa: PLC0415
    delivered = 0      # 한 곳이라도 가면 '오늘 보냄'으로 기록한다

    if to_me:
        owner_key = subscribers.owner_key()
        if link and not owner_key:
            log("동화님 열쇠 없음")                        # 값은 찍지 않는다
        try:
            kakao.send_text(box["message"], link_url=keyed(owner_key),
                            button_title="전체 브리핑 보기")
            log("✓ 카카오톡 1건 발송 (나에게)")
            delivered += 1
        except Exception as exc:                          # noqa: BLE001
            why = str(exc).replace(owner_key, "(열쇠)") if owner_key else str(exc)
            log(f"✗ 카카오 발송 실패 (나에게): {why}")
    else:
        log("  나에게 보내기 꺼짐 (settings.yaml delivery.send_to_me)")

    # 친구·메일은 서로 떼어 둔다. 한쪽이 막혀도 다른 쪽은 간다.
    if friends.load_recipients():
        try:
            sent, problems = friends.send_to_friends(
                box["message"], link_for=lambda p: keyed(p.get("key")),
                button_title="전체 브리핑 보기")
            if sent:
                log(f"✓ 카카오톡 {len(sent)}건 발송 (친구: {', '.join(sent)})")
                delivered += len(sent)
            for why in problems:
                # 열쇠 없음은 실패가 아니다 — 메시지는 열쇠 없는 링크로 이미 갔다
                if why.startswith(friends.NO_KEY):
                    log(f"△ 친구 링크 — {why}")
                else:
                    log(f"△ 친구 발송 실패 — {why}")
        except Exception as exc:                          # noqa: BLE001
            log(f"✗ 친구 발송 실패: {exc}")

    # 이메일 — 카카오 친구 발송은 받는 사람이 카카오디벨로퍼스 가입과 팀원 수락을
    # 해야 해서, 그게 어려운 사람에게는 메일로 보낸다.
    # 받는 사람이 누군지 모르는 옛 경로라 열쇠 없는 링크만 — 동화님 열쇠가 남에게 가면 안 된다.
    if mailer.recipients():
        sent, problem = mailer.send(box["message"], link=plain,
                                    payload={"mail_lines": box.get("mail_lines")},
                                    subject=f"경제 브리핑 {box.get('brief_date', '')}")
        if sent:
            log(f"✓ 이메일 발송: {', '.join(sent)}")
            delivered += len(sent)
        if problem:
            log(f"△ 이메일 발송 실패 — {problem}")

    if not delivered:
        log("✗ 아무에게도 보내지 못했습니다")
        # 75 = 나중에 다시 해 볼 만한 실패. 워크플로가 이 값을 보고 15분 뒤 한 번 더 보낸다.
        # 12/8 아침 kauth.kakao.com 연결 시간 초과로 친구 발송이 막혀, 그날 브리핑이 15:48 에야 나갔다.
        return SEND_NOBODY

    # 오늘 보냈다는 기록. 예약 실행을 두 번 걸어 두었기 때문에(정시 보장이 안 돼서)
    # 앞의 실행이 이미 보냈으면 뒤의 실행은 이 값을 보고 아무것도 하지 않는다.
    _write_json(STATE, {**_read_json(STATE), "sent_date": box.get("brief_date", "")})

    # 쇼츠 — 카톡이 나간 뒤에 올린다. 실패해도 카톡 발송은 이미 끝났으니 성공으로 친다.
    step("쇼츠 올리기", upload_shorts, box, cfg)
    step("경제 용어 쇼츠 올리기", upload_term, box, cfg)

    log("완료")
    return 0


def _mail_daily_limit() -> int | None:
    import yaml                                           # noqa: PLC0415
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")) or {}
    limit = (cfg.get("subscribers") or {}).get("mail_daily_limit")
    return limit if isinstance(limit, int) and limit > 0 else None


def _alert_owner(text: str) -> None:
    """동화님께 한 줄. delivery.send_to_me 와 무관 — 그 값은 브리핑 사본만 정한다."""
    from brief.deliver import kakao                       # noqa: PLC0415
    try:
        kakao.send_text(text)
    except Exception as exc:                              # noqa: BLE001
        log(f"△ 알림 전송 실패 ({type(exc).__name__})")


SHARE_ALERT_MAX_MESSAGES = 3


def _share_alert_texts(day: str, rows: list[dict]) -> list[str]:
    """열쇠 공유 의심 알림. 카톡 한 통 200자 제한에 맞춰 나누고, 너무 많으면 앞의 몇 통만."""
    from brief.deliver import kakao                       # noqa: PLC0415
    limit = kakao.TEXT_LIMIT
    lines = []
    for r in rows:
        name = str(r.get("name") or "")[:20]
        lines.append(f"{r.get('id', '?')}{' ' + name if name else ''} {r.get('count', '?')}회")
    head = (f"열쇠 공유 의심 {len(rows)}건 ({day})\n"
            f"끊기: python scripts/subscriber_admin.py revoke <id>")
    texts, cur = [], head
    for line in lines:
        if len(cur) + 1 + len(line) > limit:
            texts.append(cur)
            cur = line[:limit]
        else:
            cur = f"{cur}\n{line}"
    texts.append(cur)
    if len(texts) > SHARE_ALERT_MAX_MESSAGES:
        texts = texts[:SHARE_ALERT_MAX_MESSAGES]
        texts[-1] = texts[-1][:limit - 40] + f"\n… 나머지: GET /admin/alerts/{day}"
    return texts


def _story_parts(box: dict) -> dict:
    """클라우드의 Claude 가 쓴 세 줄과 메일 제목. 없거나 검사에 걸리면 {} — 숫자 요약이 대신 나간다."""
    from brief.render import mail_text, story             # noqa: PLC0415
    date = box.get("brief_date", "")
    data = _read_json(ROOT / "story" / "세줄브리프" / "stories" / f"{date}.json")
    if not data:
        log("풀어 쓴 글 없음 — 숫자 요약으로 보냅니다")
        return {}
    changes = {r["id"]: c for r in box.get("dashboard") or []
               if (c := mail_text._pct(r.get("change"))) is not None}
    bad = story.check(data, date, changes, box.get("kr_date", ""), box.get("us_date", ""))
    if bad:
        log("△ 풀어 쓴 글이 검사에 걸림 — 숫자 요약으로 보냅니다: " + ", ".join(bad))
        return {}
    if data.get("today_dropped"):
        log(f"△ '오늘 볼 것'은 뺍니다: {data['today_dropped']}")
    return story.mail_parts(data)


def _mail_news() -> dict:
    """풀어 쓴 글이 없는 날 숫자 요약만으로는 짧아서 소식 세 개를 덧붙인다. 못 모아도 메일은 나간다."""
    try:
        import yaml                                       # noqa: PLC0415
        from brief.collect import policy_news, top_news   # noqa: PLC0415
        conf = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
        kind = (conf.get("subscribers") or {}).get("mail_news", "press")
        news = (policy_news if kind == "policy" else top_news).collect()
    except Exception as exc:                              # noqa: BLE001
        log(f"△ 메일에 붙일 소식을 못 모음 ({type(exc).__name__}) — 숫자 요약만 보냅니다")
        return {}
    log(f"소식 {len(news)}건을 메일에 덧붙입니다 ({kind})")
    return {"news": news, "news_kind": kind}


def send_subscribers() -> int:
    """구독자(웹 푸시·메일) 발송. 친구 카톡 발송(send)과 완전히 별개다.
    로그에는 숫자만 — 주소·열쇠·이름을 남기지 않는다."""
    box = _read_json(OUTBOX)
    if box.get("skip"):
        log("오늘은 발송하지 않는 날입니다")
        return 0
    if not box.get("message"):
        log("✗ 보낼 메시지가 없습니다. 먼저 생성 단계를 실행하세요.")
        return 1
    if box.get("fetched") is False:
        log("✗ 데이터를 새로 받지 않은(--no-fetch) 미리보기라 구독자에게 보내지 않습니다.")
        return 1
    if not subscribers.configured():
        log("구독자 발송 설정 없음 — 건너뜁니다")
        return 0

    from brief.deliver import newsletter, webpush         # noqa: PLC0415
    date = box.get("brief_date", "")
    # 확인이 안 되면 보내지 않는다: 두 번 가는 것이 한 번 빠지는 것보다 나쁘고, 빠진 건 재실행으로 메운다
    try:
        if subscribers.already_sent(date):
            log("구독자 발송은 이미 끝났습니다")
            return 0
        recs = subscribers.recipients()
    except Exception as exc:                              # noqa: BLE001
        log(f"✗ 구독자 확인 실패 ({type(exc).__name__}) — 발송하지 않습니다")
        return 1

    problems = 0
    attempted = False
    push_sent = mail_sent = 0
    push_gone_n = 0
    push_total = sum(1 for r in recs if r.get("push"))
    mail_total = sum(1 for r in recs if r.get("email"))

    if webpush.configured():
        attempted = True
        try:
            push_sent, gone, probs = webpush.send_all(recs, webpush.push_content(box["message"], date))
            push_gone_n = len(gone)
            problems += len(probs)
            if gone:
                try:
                    subscribers.push_gone(gone)
                except Exception as exc:                  # noqa: BLE001
                    problems += 1
                    log(f"△ 만료 푸시 정리 실패 ({type(exc).__name__})")
        except Exception as exc:                          # noqa: BLE001
            problems += 1
            log(f"△ 푸시 발송 중단 ({type(exc).__name__})")
    else:
        log("푸시 키 없음 — 푸시는 건너뜁니다")

    if newsletter.configured():
        attempted = True
        try:
            mail_sent, probs = newsletter.send_all(
                recs, box["message"], date,
                {"mail_lines": box.get("mail_lines"), **(_story_parts(box) or _mail_news())})
            problems += len(probs)
        except Exception as exc:                          # noqa: BLE001
            problems += 1
            log(f"△ 메일 발송 중단 ({type(exc).__name__})")
    else:
        log("메일 키 없음 — 메일은 건너뜁니다")

    log(f"구독자 발송: 푸시 {push_sent}명, 메일 {mail_sent}명, 문제 {problems}건")

    # 받을 사람이 있는데 한 통도 못 보낸 채널(키 틀림·429·렌더 오류·전부 실패·키 없음)은
    # 동화님께 숫자만 알린다. 만료(410)로 빠진 푸시는 정상 정리라 받을 사람에서 뺀다.
    push_failed = push_total - push_gone_n > 0 and push_sent == 0
    mail_failed = mail_total > 0 and mail_sent == 0
    if push_failed or mail_failed:
        log("✗ 구독자 발송 실패 채널 있음 — 동화님께 알립니다")
        _alert_owner(f"구독자 발송 실패: 푸시 {push_sent}/{push_total}, 메일 {mail_sent}/{mail_total}")

    if attempted:
        # 보낸 뒤에만 기록 — 기록이 먼저면 발송이 실패해도 재시도가 막힌다.
        # 한 채널이 통째로 실패해도 기록한다: 다시 돌리면 성공한 채널이 두 번 가는데, 두 번 가는 것이
        # 한 번 빠지는 것보다 나쁘다. 그날은 재실행으로 메울 수 없고 위 알림이 대책이다.
        # 손으로 메우는 법: 원인(키 등)을 고친 뒤
        #   1) cd worker && npx wrangler d1 execute sejulbrief --remote --command "DELETE FROM sends WHERE day='<날짜>'"
        #   2) 실패한 채널의 키만 넣은 config/.env 로(다른 채널 키는 빼서 건너뛰게) python run.py --send-subscribers
        try:
            subscribers.mark_sent(date)
        except Exception as exc:                          # noqa: BLE001
            log(f"✗ 발송 기록 실패 ({type(exc).__name__})")
            return 1

    # 거절은 한국 날짜별로 센다. 07:30 에는 오늘 것이 거의 비어 있으니(링크는 보낸 뒤에 눌린다)
    # 하루를 다 센 전날 것을 본다 (R29).
    day = (clock.today_kst() - timedelta(days=1)).isoformat()
    try:
        rows = subscribers.alerts(day)
    except Exception as exc:                              # noqa: BLE001
        rows = []
        log(f"△ 열쇠 공유 집계 실패 ({type(exc).__name__})")
    if rows:
        # 공개 로그에는 숫자만. id·이름은 동화님 카톡에만 (revoke 에 쓰도록).
        log(f"열쇠 공유 의심 {len(rows)}건 ({day}) — 동화님께 알립니다")
        for text in _share_alert_texts(day, rows):
            _alert_owner(text)

    limit = _mail_daily_limit()
    if limit is None:
        log("메일 일 한도 미설정 — 80% 점검 생략")
    elif mail_sent * 5 >= limit * 4:
        _alert_owner(f"메일 발송량 {mail_sent}/{limit}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="매일 경제 브리핑")
    ap.add_argument("--no-send", action="store_true", help="카카오 발송 생략")
    ap.add_argument("--send-only", action="store_true", help="만들어 둔 메시지만 발송")
    ap.add_argument("--send-subscribers", action="store_true", help="구독자(웹 푸시·메일)에게만 발송")
    ap.add_argument("--upload-only", action="store_true", help="만들어 둔 리포트만 Worker 로 올리기")
    ap.add_argument("--alert-on-failure", action="store_true",
                    help="--upload-only 가 실패하면 동화님께 카톡 알림")
    ap.add_argument("--no-fetch", action="store_true", help="수집 생략")
    ap.add_argument("--no-publish", action="store_true", help="GitHub 발행 생략")
    ap.add_argument("--weekly", action="store_true", help="요일과 상관없이 주간 정리")
    ap.add_argument("--force", action="store_true", help="일요일에도 실행")
    args = ap.parse_args()

    if args.send_only:
        return send()
    if args.send_subscribers:
        return send_subscribers()
    if args.upload_only:
        return upload_only(alert_on_failure=args.alert_on_failure)

    if not args.no_publish and not sync_before_publish():
        log("원격과 맞추지 못해 이번 실행은 발행하지 않습니다.")
        args.no_publish = True

    code = generate(args)
    if code != 0:
        return code
    if _read_json(OUTBOX).get("skip"):
        return 0

    if not args.no_publish:
        # 리포트는 Worker 로, 기록 파일은 git 으로. 클라우드는 워크플로우가 따로 한다.
        step("리포트 업로드", upload_only)
        step("기록 발행", publish, f"브리핑 {clock.today_kst().isoformat()}")

    if args.no_send:
        log("발송 생략 (--no-send)")
        return 0

    return send()


if __name__ == "__main__":
    raise SystemExit(main())

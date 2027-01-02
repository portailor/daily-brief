"""글이 늦은 날 메일이 기다려 주는지 — 진짜 git 저장소로 시험한다."""
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BASH = next((b for b in (r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash")) if b and os.path.exists(b)), None)
pytestmark = pytest.mark.skipif(not BASH, reason="bash 없음")
DAY = "2027-01-04"


def _git(cwd, *a):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True, text=True,
                   encoding="utf-8", errors="replace")


def _setup(tmp_path, is_new=True):
    src = tmp_path / "src"
    (src / "세줄브리프/stories").mkdir(parents=True)
    (src / "세줄브리프/stories/old.json").write_text("{}")
    _git(src, "init", "-q", "-b", "main"); _git(src, "add", "."); _git(src, "commit", "-qm", "a")
    job = tmp_path / "job"
    (job / "data").mkdir(parents=True)
    (job / "data/outbox.json").write_text(json.dumps({"is_new": is_new}))
    _git(job, "clone", "-q", "--depth", "1", src.as_uri(), "story")
    return src, job


def _run(job, until):
    return subprocess.run([BASH, (ROOT / "scripts/wait_story.sh").as_posix(), until], cwd=job, capture_output=True,
                          text=True, encoding="utf-8", timeout=40,
                          env={**os.environ, "STORY_DAY": DAY, "STORY_PAUSE": "0.3", "PYTHONUTF8": "1"}).stdout


def test_late_story_is_picked_up(tmp_path):
    src, job = _setup(tmp_path)

    def later():
        time.sleep(1.5)
        (src / f"세줄브리프/stories/{DAY}.json").write_text("{}")
        _git(src, "add", "."); _git(src, "commit", "-qm", "b")
    t = threading.Thread(target=later); t.start()
    out = _run(job, "2400"); t.join()
    assert "글 있음" in out and (job / f"story/세줄브리프/stories/{DAY}.json").exists()


def test_gives_up_when_time_is_over(tmp_path):
    _, job = _setup(tmp_path)
    assert "숫자 요약" in _run(job, "0000")


def test_quiet_day_does_not_wait(tmp_path):
    _, job = _setup(tmp_path, is_new=False)
    assert "기다리지 않음" in _run(job, "2400")

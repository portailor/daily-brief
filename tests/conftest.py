"""테스트 공용 설정.

이 저장소의 테스트는 네트워크를 쓰지 않는다. yfinance·FRED·ECOS·KRX·카카오는
전부 바깥 세상이라 CI 에서 느리고, 무엇보다 시장이 움직이면 결과가 바뀐다.
채점·계산·날짜 판정처럼 '입력이 같으면 답이 같아야 하는' 부분만 검사한다.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_news_sites(monkeypatch):
    """발송 시험이 공공데이터포털에 접속하지 않게. 고르는 규칙은 test_policy_news 가 따로 본다."""
    from brief.collect import policy_news, top_news
    monkeypatch.setattr(policy_news, "_pages", lambda today: [])
    monkeypatch.setattr(top_news, "_feed", lambda src: [])

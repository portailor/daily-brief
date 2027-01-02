"""예전 주소(GitHub Pages)에는 리포트가 남지 않고, 옛 링크는 새 주소로 보낸다."""
import re
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"


def test_no_reports_left_in_public_folder():
    assert [p.name for p in DOCS.glob("20*.html")] == []
    for f in ("index.html", "404.html"):
        assert "brief-build" not in (DOCS / f).read_text(encoding="utf-8")


def test_old_links_are_forwarded():
    page = (DOCS / "404.html").read_text(encoding="utf-8")
    assert "https://sejulbrief.com/r/" in page and re.search(r"location\.replace\(u\)", page)
    assert page == (DOCS / "index.html").read_text(encoding="utf-8")


def test_pages_still_in_use_remain():
    for f in ("invite.html", "privacy.html", "robots.txt"):      # 카카오 로그인 · 유튜브 권한 · 검색 차단
        assert (DOCS / f).exists()

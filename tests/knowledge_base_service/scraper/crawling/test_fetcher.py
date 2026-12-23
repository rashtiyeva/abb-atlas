from datetime import UTC, datetime

import pytest

from knowledge_base_service.scraper.crawling.fetcher import load_snapshot
from knowledge_base_service.scraper.models import DiscoveredPage, Language


def make_page() -> DiscoveredPage:
    return DiscoveredPage(
        url="https://abb-bank.az/az/page",
        language=Language.AZ,
        page_key="/page",
    )


def test_load_snapshot_reads_utf8(tmp_path):
    snapshot_path = tmp_path / "page.html"
    snapshot_path.write_text("<body>Salam</body>", encoding="utf-8")
    captured_at = datetime(2026, 1, 2, tzinfo=UTC)

    snapshot = load_snapshot(make_page(), snapshot_path, captured_at)

    assert snapshot.html == "<body>Salam</body>"
    assert snapshot.captured_at == captured_at
    assert snapshot.page == make_page()


def test_load_snapshot_accepts_utf8_bom(tmp_path):
    snapshot_path = tmp_path / "page.html"
    snapshot_path.write_bytes(b"\xef\xbb\xbf<body>\xc3\xa7</body>")

    snapshot = load_snapshot(make_page(), snapshot_path)

    assert snapshot.html == "<body>\u00e7</body>"


def test_load_snapshot_rejects_empty_file(tmp_path):
    snapshot_path = tmp_path / "empty.html"
    snapshot_path.write_text(" \n\t", encoding="utf-8")

    with pytest.raises(ValueError, match="Empty HTML snapshot"):
        load_snapshot(make_page(), snapshot_path)


def test_load_snapshot_reports_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_snapshot(make_page(), tmp_path / "missing.html")

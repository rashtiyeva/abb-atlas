from pathlib import Path
from xml.etree import ElementTree

import pytest

from scraper.config import ScraperConfig
from scraper.pipeline import build_dataset_from_snapshots

NAMESPACE = "http://www.sitemaps.org/schemas/sitemap/0.9"


def write_sitemap(path: Path, urls: list[str]) -> None:
    root = ElementTree.Element(f"{{{NAMESPACE}}}urlset")

    for url in urls:
        entry = ElementTree.SubElement(root, f"{{{NAMESPACE}}}url")
        ElementTree.SubElement(entry, f"{{{NAMESPACE}}}loc").text = url

    ElementTree.ElementTree(root).write(path, encoding="utf-8")


def test_builds_dataset_end_to_end_from_synthetic_snapshots(tmp_path):
    first_url = "https://abb-bank.az/az/ferdi/kreditler/nagd-kredit"
    duplicate_url = "https://abb-bank.az/az/ferdi/kreditler/cash-loan"
    sitemap_path = tmp_path / "sitemap.xml"
    write_sitemap(sitemap_path, [first_url, duplicate_url])

    html = (
        "<html><body><nav aria-label='breadcrumb'><ol>"
        "<li>Ana səhifə</li><li>Kreditlər</li><li>Nəğd kredit</li>"
        "</ol></nav><h1>Cafe&#769; kredit</h1>"
        "<script>tracking()</script><div id='rate-this-page'>Feedback</div>"
        "<div class='lg:hidden'><p>Əlverişli şərtlər</p></div>"
        "<div class='hidden lg:block'><p>Əlverişli şərtlər</p></div>"
        "<p>Aylıq ödəniş: 3.5&nbsp;%</p>"
        "<table><tr><th>Müddət</th><th>Məbləğ</th></tr>"
        "<tr><td>12 ay</td><td>1 000 AZN</td></tr></table>"
        "<a href='/docs/terms.pdf#page=1'>Şərtlər</a>"
        "<button role='tab' aria-selected='false'>Əlavə məlumat</button>"
        "</body></html>"
    )
    first_snapshot = tmp_path / "first.html"
    duplicate_snapshot = tmp_path / "duplicate.html"
    first_snapshot.write_text(html, encoding="utf-8")
    duplicate_snapshot.write_text(html, encoding="utf-8")
    output_path = tmp_path / "processed" / "dataset.jsonl"

    count = build_dataset_from_snapshots(
        sitemap_path=sitemap_path,
        snapshot_paths={
            first_url: first_snapshot,
            duplicate_url: duplicate_snapshot,
        },
        output_path=output_path,
        config=ScraperConfig(),
    )

    import json

    records = [
        json.loads(line)
        for line in output_path.read_text(encoding="utf-8").splitlines()
    ]
    assert count == 1
    assert len(records) == 1
    record = records[0]
    assert record["title"] == "Caf\u00e9 kredit"
    assert record["breadcrumbs"] == [
        "Ana s\u0259hif\u0259",
        "Kreditl\u0259r",
        "N\u0259\u011fd kredit",
    ]
    assert "tracking" not in record["content_markdown"]
    assert "Feedback" not in record["content_markdown"]
    assert "| M\u00fcdd\u0259t | M\u0259bl\u0259\u011f |" in record[
        "content_markdown"
    ]
    assert "3.5 %" in record["content_markdown"]
    assert record["pdf_links"] == ["https://abb-bank.az/docs/terms.pdf"]
    assert record["potentially_missing_sections"] == 1
    assert record["duplicate_urls"] == [duplicate_url]


def test_pipeline_rejects_empty_snapshot_mapping(tmp_path):
    with pytest.raises(ValueError, match="No HTML snapshots provided"):
        build_dataset_from_snapshots(
            sitemap_path=tmp_path / "unused.xml",
            snapshot_paths={},
            output_path=tmp_path / "output.jsonl",
            config=ScraperConfig(),
        )


def test_pipeline_rejects_snapshot_url_missing_from_sitemap(tmp_path):
    sitemap_path = tmp_path / "sitemap.xml"
    write_sitemap(sitemap_path, ["https://abb-bank.az/az/known"])

    with pytest.raises(ValueError, match="URL not found in sitemap"):
        build_dataset_from_snapshots(
            sitemap_path=sitemap_path,
            snapshot_paths={
                "https://abb-bank.az/az/unknown": tmp_path / "unused.html"
            },
            output_path=tmp_path / "output.jsonl",
            config=ScraperConfig(),
        )


def test_pipeline_propagates_malformed_sitemap_and_empty_snapshot_errors(
    tmp_path,
):
    malformed_sitemap = tmp_path / "malformed.xml"
    malformed_sitemap.write_text("<urlset>", encoding="utf-8")

    with pytest.raises(ElementTree.ParseError):
        build_dataset_from_snapshots(
            sitemap_path=malformed_sitemap,
            snapshot_paths={"https://abb-bank.az/az/page": tmp_path / "page"},
            output_path=tmp_path / "output.jsonl",
            config=ScraperConfig(),
        )

    page_url = "https://abb-bank.az/az/page"
    sitemap_path = tmp_path / "valid.xml"
    write_sitemap(sitemap_path, [page_url])
    empty_snapshot = tmp_path / "empty.html"
    empty_snapshot.write_text("  ", encoding="utf-8")

    with pytest.raises(ValueError, match="Empty HTML snapshot"):
        build_dataset_from_snapshots(
            sitemap_path=sitemap_path,
            snapshot_paths={page_url: empty_snapshot},
            output_path=tmp_path / "output.jsonl",
            config=ScraperConfig(),
        )
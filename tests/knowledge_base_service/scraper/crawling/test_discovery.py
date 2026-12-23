from pathlib import Path
from xml.etree import ElementTree

import pytest

from knowledge_base_service.scraper.config import ScraperConfig
from knowledge_base_service.scraper.crawling.discovery import (
    discover_pages,
    get_language_and_page_key,
)
from knowledge_base_service.scraper.models import Language

NAMESPACE = "http://www.sitemaps.org/schemas/sitemap/0.9"


def write_sitemap(path: Path, entries: list[dict[str, str]]) -> None:
    root = ElementTree.Element(f"{{{NAMESPACE}}}urlset")

    for entry in entries:
        url_element = ElementTree.SubElement(root, f"{{{NAMESPACE}}}url")

        if "loc" in entry:
            ElementTree.SubElement(
                url_element,
                f"{{{NAMESPACE}}}loc",
            ).text = entry["loc"]

        if "lastmod" in entry:
            ElementTree.SubElement(
                url_element,
                f"{{{NAMESPACE}}}lastmod",
            ).text = entry["lastmod"]

    ElementTree.ElementTree(root).write(path, encoding="utf-8")


@pytest.mark.parametrize(
    ("path", "expected_language", "expected_key"),
    [
        ("/az/ferdi/kreditler", Language.AZ, "/ferdi/kreditler"),
        ("/en/individual/loans/", Language.EN, "/individual/loans"),
        ("/ru/chastnym/", Language.RU, "/chastnym"),
        ("/ferdi", Language.EN, "/ferdi"),
        ("/", Language.EN, "/"),
    ],
)
def test_get_language_and_page_key(path, expected_language, expected_key):
    assert get_language_and_page_key(path) == (
        expected_language,
        expected_key,
    )


def test_discover_pages_filters_invalid_urls_and_duplicate_urls(tmp_path):
    sitemap_path = tmp_path / "sitemap.xml"
    page_url = "https://abb-bank.az/az/ferdi/kreditler"
    write_sitemap(
        sitemap_path,
        [
            {"loc": page_url, "lastmod": "2026-01-02"},
            {"loc": page_url},
            {"loc": "https://other.example/page"},
            {"loc": "http://abb-bank.az/insecure"},
            {"loc": "https://abb-bank.az/page?campaign=x"},
            {"loc": "https://abb-bank.az/page#section"},
            {"loc": "not a URL"},
            {"loc": "https://[::1"},
        ],
    )

    pages = discover_pages(sitemap_path, ScraperConfig())

    assert len(pages) == 1
    assert pages[0].url == page_url
    assert pages[0].language is Language.AZ
    assert pages[0].page_key == "/ferdi/kreditler"
    assert pages[0].sitemap_lastmod == "2026-01-02"


def test_discover_pages_ignores_missing_and_blank_locations(tmp_path):
    sitemap_path = tmp_path / "sitemap.xml"
    write_sitemap(
        sitemap_path,
        [
            {},
            {"loc": "  "},
            {"loc": "https://abb-bank.az/en/cards"},
        ],
    )

    pages = discover_pages(sitemap_path, ScraperConfig())

    assert [page.url for page in pages] == ["https://abb-bank.az/en/cards"]
    assert pages[0].language is Language.EN


def test_discover_pages_rejects_wrong_root_and_malformed_xml(tmp_path):
    wrong_root = tmp_path / "wrong.xml"
    wrong_root.write_text("<not-a-sitemap />", encoding="utf-8")
    malformed = tmp_path / "malformed.xml"
    malformed.write_text("<urlset>", encoding="utf-8")

    with pytest.raises(ValueError, match="Expected a sitemap urlset"):
        discover_pages(wrong_root, ScraperConfig())

    with pytest.raises(ElementTree.ParseError):
        discover_pages(malformed, ScraperConfig())

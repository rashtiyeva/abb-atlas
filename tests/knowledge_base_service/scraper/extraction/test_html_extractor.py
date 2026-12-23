import pytest
from bs4 import BeautifulSoup

from knowledge_base_service.scraper.extraction.html_extractor import (
    count_potentially_missing_sections,
    extract_breadcrumbs,
    extract_html,
    extract_pdf_links,
)
from knowledge_base_service.scraper.models import DiscoveredPage, Language, PageSnapshot


def make_snapshot(html: str) -> PageSnapshot:
    page = DiscoveredPage(
        url="https://abb-bank.az/az/ferdi/kreditler",
        language=Language.AZ,
        page_key="/ferdi/kreditler",
    )
    return PageSnapshot(page=page, html=html)


def test_extracts_title_and_falls_back_to_breadcrumb_then_page_key():
    with_heading = extract_html(
        make_snapshot(
            "<body><nav aria-label='breadcrumb'><ul>"
            "<li>Home</li><li>Cash loans</li></ul></nav>"
            "<h1>  Cash  loan </h1><p>Details</p></body>"
        )
    )
    with_breadcrumb = extract_html(
        make_snapshot(
            "<body><nav aria-label='breadcrumb'><ul>"
            "<li>Cash loans</li></ul></nav><p>Details</p></body>"
        )
    )
    with_page_key = extract_html(make_snapshot("<body><p>Details</p></body>"))

    assert with_heading.title == "Cash loan"
    assert with_breadcrumb.title == "Cash loans"
    assert with_page_key.title == "/ferdi/kreditler"


def test_extracts_breadcrumbs_and_normalizes_whitespace():
    soup = BeautifulSoup(
        "<body><nav aria-label='breadcrumb'><ol>"
        "<li> Home   page </li><li aria-hidden='true'>/</li>"
        "<li>Cash\n loans</li></ol></nav></body>",
        "html.parser",
    )

    assert extract_breadcrumbs(soup.body) == ("Home page", "Cash loans")


def test_preserves_heading_hierarchy_and_tables_in_markdown():
    extracted = extract_html(
        make_snapshot(
            "<body><h1>Rates</h1><h2>Cash loans</h2>"
            "<table><tr><th>Product</th><th>Rate</th></tr>"
            "<tr><td>Standard</td><td>3.5%</td></tr></table></body>"
        )
    )

    assert "# Rates" in extracted.content_markdown
    assert "## Cash loans" in extracted.content_markdown
    assert "| Product | Rate |" in extracted.content_markdown
    assert "| Standard | 3.5% |" in extracted.content_markdown


def test_extracts_resolved_pdf_links_filters_hosts_and_deduplicates():
    soup = BeautifulSoup(
        "<body>"
        "<a href='/docs/terms.PDF#page=2'>Terms</a>"
        "<a href='https://abb-bank.az/docs/terms.PDF'>Duplicate</a>"
        "<a href='https://cdn.abb-bank.az/files/form.pdf'>Form</a>"
        "<a href='https://example.com/foreign.pdf'>External</a>"
        "<a href='http://abb-bank.az/insecure.pdf'>Insecure</a>"
        "<a href='/image.png'>Image</a>"
        "</body>",
        "html.parser",
    )

    assert extract_pdf_links(soup.body, "https://abb-bank.az/az/page") == (
        "https://abb-bank.az/docs/terms.PDF",
        "https://cdn.abb-bank.az/files/form.pdf",
    )


def test_preserves_word_boundaries_between_inline_content():
    extracted = extract_html(
        make_snapshot(
            "<body><p><a href='/one'>Credit</a><a href='/two'>card</a></p>"
            "<p>Pay<strong> </strong>now</p></body>"
        )
    )

    assert "](/one) [card](/two)" in extracted.content_markdown
    assert "Pay now" in extracted.content_markdown


def test_counts_potentially_missing_dynamic_sections():
    soup = BeautifulSoup(
        "<body><button role='tab' aria-selected='false' "
        "aria-controls='missing'>Tab</button>"
        "<button aria-expanded='false'>Unresolved</button>"
        "<button role='tab' aria-selected='false' "
        "aria-controls='present'>Available</button>"
        "<div id='present'>Panel content</div></body>",
        "html.parser",
    )

    assert count_potentially_missing_sections(soup.body) == 2
    extracted = extract_html(make_snapshot(str(soup.body)))
    assert extracted.potentially_missing_sections == 2


def test_rejects_missing_body_and_empty_extracted_content():
    with pytest.raises(ValueError, match="Missing HTML body"):
        extract_html(make_snapshot("<html><p>No body element</p></html>"))

    with pytest.raises(ValueError, match="Empty page content"):
        extract_html(make_snapshot("<body><script>hidden()</script></body>"))


@pytest.mark.parametrize(
    ("path", "lang", "expected"),
    [
        ("/page", "", Language.EN),
        ("/page", "az-AZ", Language.AZ),
        ("/page", "ru", Language.RU),
        ("/en/page", "az", Language.EN),
    ],
)
def test_html_language_priority(path, lang, expected):
    page = DiscoveredPage("https://abb-bank.az" + path, Language.EN, "/page")
    html = f'<html lang="{lang}"><body><p>Details</p></body></html>'
    assert extract_html(PageSnapshot(page, html)).page.language == expected

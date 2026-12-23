from dataclasses import replace

import pytest
from bs4 import BeautifulSoup

from knowledge_base_service.scraper.models import (
    DiscoveredPage,
    ExtractedPage,
    Language,
)
from knowledge_base_service.scraper.processing.deduplicator import (
    calculate_content_hash,
    deduplicate_documents,
    deduplicate_dom,
)


def make_document(
    url: str = "https://abb-bank.az/az/page",
    *,
    language: Language = Language.AZ,
    title: str = "Title",
    breadcrumbs: tuple[str, ...] = ("Home", "Title"),
    pdf_links: tuple[str, ...] = (),
    missing_sections: int = 0,
    content: str = "Same document content",
) -> ExtractedPage:
    page = DiscoveredPage(
        url=url,
        language=language,
        page_key="/page",
    )
    return ExtractedPage(
        page=page,
        title=title,
        content_markdown=content,
        breadcrumbs=breadcrumbs,
        pdf_links=pdf_links,
        potentially_missing_sections=missing_sections,
    )


def test_removes_exact_responsive_desktop_mobile_duplicate():
    soup = BeautifulSoup(
        '<main><div class="lg:hidden"><p>Cash loan details</p></div>'
        '<div class="hidden lg:block"><p>Cash loan details</p></div></main>',
        "html.parser",
    )

    deduplicate_dom(soup.main)

    assert len(soup.main.select("p")) == 1
    assert soup.main.get_text(" ", strip=True) == "Cash loan details"


def test_preserves_similar_but_non_identical_responsive_content():
    soup = BeautifulSoup(
        '<main><div class="lg:hidden"><p>Cash loan details</p></div>'
        '<div class="hidden lg:block"><p>Cash loan details, updated</p></div>'
        "</main>",
        "html.parser",
    )

    deduplicate_dom(soup.main)

    assert len(soup.main.select("p")) == 2


@pytest.mark.parametrize(
    "protected_html",
    [
        "<table><tr><td>Cash loan details</td></tr></table>",
        '<button role="tab">Cash loan details</button>',
        '<div role="tabpanel">Cash loan details</div>',
        '<button aria-expanded="false">Cash loan details</button>',
    ],
)
def test_responsive_deduplication_does_not_remove_interactive_content(
    protected_html,
):
    soup = BeautifulSoup(
        '<main><div class="lg:hidden">'
        f"{protected_html}</div>"
        '<div class="hidden lg:block"><p>Cash loan details</p></div>'
        "</main>",
        "html.parser",
    )

    deduplicate_dom(soup.main)

    assert soup.main.select_one(".lg\\:hidden") is not None


def test_stepper_duplicate_removal_protects_tables_and_tabs():
    duplicate_text = "Important account application instructions"
    soup = BeautifulSoup(
        '<div id="stepper"><div>'
        f"<p>{duplicate_text}</p><p>{duplicate_text}</p>"
        f"<table><tr><td>{duplicate_text}</td></tr></table>"
        f'<button role="tab">{duplicate_text}</button>'
        "</div></div>",
        "html.parser",
    )

    deduplicate_dom(soup)

    assert len(soup.select("p")) == 1
    assert soup.find("table") is not None
    assert soup.find(attrs={"role": "tab"}) is not None


def test_document_deduplication_tracks_duplicate_urls_and_hashes_content():
    first = make_document()
    duplicate = make_document(url="https://abb-bank.az/en/another")

    result = deduplicate_documents([first, duplicate])

    assert len(result) == 1
    assert result[0].document is first
    assert result[0].duplicate_urls == (duplicate.page.url,)
    assert result[0].content_hash == calculate_content_hash(first.content_markdown)


@pytest.mark.parametrize(
    "changed_fields",
    [
        {"language": Language.EN},
        {"title": "Different title"},
        {"breadcrumbs": ("Different",)},
        {"pdf_links": ("https://abb-bank.az/doc.pdf",)},
        {"missing_sections": 1},
    ],
)
def test_documents_with_distinct_metadata_remain_separate(changed_fields):
    first = make_document()
    second = make_document(url="https://abb-bank.az/second")

    if "language" in changed_fields:
        second = replace(
            second,
            page=replace(second.page, language=changed_fields["language"]),
        )
    else:
        changes = {
            "potentially_missing_sections" if key == "missing_sections" else key: value
            for key, value in changed_fields.items()
        }
        second = replace(second, **changes)

    assert len(deduplicate_documents([first, second])) == 2


def test_documents_with_distinct_content_remain_separate():
    documents = [
        make_document(),
        make_document(
            url="https://abb-bank.az/second",
            content="Similar but not identical content",
        ),
    ]

    assert len(deduplicate_documents(documents)) == 2

import logging
from dataclasses import replace
from urllib.parse import urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
from markdownify import markdownify

from knowledge_base_service.scraper.crawling.discovery import get_language_and_page_key
from knowledge_base_service.scraper.extraction.nextjs_extractor import (
    extract_nextjs,
    merge_nextjs,
)
from knowledge_base_service.scraper.models import ExtractedPage, PageSnapshot
from knowledge_base_service.scraper.processing.cleaner import clean_dom
from knowledge_base_service.scraper.processing.deduplicator import deduplicate_dom

logger = logging.getLogger(__name__)

INACTIVE_CONTROL_SELECTOR = (
    '[role="tab"][aria-selected="false"], button[aria-expanded="false"]'
)

BREADCRUMB_SELECTOR = 'nav[aria-label="breadcrumb"]'

BREADCRUMB_ITEM_SELECTOR = 'li:not([role="presentation"]):not([aria-hidden="true"])'

INLINE_FORMATTING_TAGS = ("strong", "b", "em", "i", "u")

ALLOWED_PDF_HOSTS = frozenset(
    {
        "abb-bank.az",
        "cdn.abb-bank.az",
    }
)


class EmptyPageError(ValueError):
    pass


def extract_breadcrumbs(body: Tag) -> tuple[str, ...]:
    navigation = body.select_one(BREADCRUMB_SELECTOR)

    if navigation is None:
        return ()

    breadcrumbs: list[str] = []

    for item in navigation.select(BREADCRUMB_ITEM_SELECTOR):
        text = " ".join(item.get_text(" ", strip=True).split())

        if text:
            breadcrumbs.append(text)

    return tuple(breadcrumbs)


def extract_title(
    body: Tag,
    breadcrumbs: tuple[str, ...],
    page_key: str,
) -> str:
    heading = body.find("h1")

    if heading is not None:
        title = " ".join(heading.get_text(" ", strip=True).split())

        if title:
            return title

    if breadcrumbs:
        return breadcrumbs[-1]

    page_title = body.find_previous("title")
    if page_title:
        title = " ".join(page_title.get_text(" ", strip=True).split())
        if title and title not in {"ABB", "ABB - Müasir, Faydalı, Universal"}:
            return title

    return page_key


def extract_pdf_links(
    body: Tag,
    page_url: str,
) -> tuple[str, ...]:
    pdf_links: list[str] = []
    seen_urls: set[str] = set()

    for link in body.select("a[href]"):
        href = link.get("href")

        if not isinstance(href, str) or not href.strip():
            continue

        try:
            absolute_url = urljoin(page_url, href.strip())
            absolute_url = urldefrag(absolute_url).url
            parsed_url = urlsplit(absolute_url)
        except ValueError:
            continue

        if (
            parsed_url.scheme != "https"
            or parsed_url.netloc.lower() not in ALLOWED_PDF_HOSTS
            or not parsed_url.path.lower().endswith(".pdf")
            or absolute_url in seen_urls
        ):
            continue

        pdf_links.append(absolute_url)
        seen_urls.add(absolute_url)

    return tuple(pdf_links)


def count_potentially_missing_sections(root: Tag) -> int:
    count = 0

    for control in root.select(INACTIVE_CONTROL_SELECTOR):
        target_ids = control.get("aria-controls")

        if not isinstance(target_ids, str) or not target_ids.strip():
            count += 1
            continue

        for target_id in target_ids.split():
            target = root.find(id=target_id)

            if target is None or not target.get_text(" ", strip=True):
                count += 1
                break

    return count


def preserve_word_boundaries(root: Tag) -> None:
    for element in root.find_all(INLINE_FORMATTING_TAGS):
        if element.decomposed:
            continue

        text = element.get_text()

        if text and not text.strip():
            element.replace_with(" ")

    for element in root.find_all(["a", "button"]):
        sibling = element.next_sibling

        if not isinstance(sibling, Tag):
            continue

        if sibling.name not in {"a", "button"}:
            continue

        left = element.get_text()
        right = sibling.get_text()

        if left and right and left[-1].isalnum() and right[0].isalnum():
            element.insert_after(" ")


def extract_html(snapshot: PageSnapshot) -> ExtractedPage:
    soup = BeautifulSoup(snapshot.html, "html.parser")

    body = soup.body

    if body is None:
        raise ValueError(f"Missing HTML body: {snapshot.page.url}")

    breadcrumbs = extract_breadcrumbs(body)
    pdf_links = extract_pdf_links(body, snapshot.page.url)

    blocks = extract_nextjs(soup, snapshot.page.page_key)
    clean_dom(body)
    merge_nextjs(body, blocks)

    potentially_missing_sections = count_potentially_missing_sections(body)

    if potentially_missing_sections:
        logger.warning(
            "Potentially incomplete snapshot: %s (%d unresolved controls)",
            snapshot.page.url,
            potentially_missing_sections,
        )

    deduplicate_dom(body)

    title = extract_title(
        body,
        breadcrumbs,
        snapshot.page.page_key,
    )

    preserve_word_boundaries(body)

    content_markdown = markdownify(
        str(body),
        heading_style="ATX",
        table_infer_header=True,
    ).strip()

    if not content_markdown:
        raise EmptyPageError(f"Empty page content: {snapshot.page.url}")

    language, _ = get_language_and_page_key(
        urlsplit(snapshot.page.url).path, soup.html.get("lang", "") if soup.html else ""
    )
    return ExtractedPage(
        page=replace(snapshot.page, language=language),
        title=title,
        content_markdown=content_markdown,
        captured_at=snapshot.captured_at,
        breadcrumbs=breadcrumbs,
        pdf_links=pdf_links,
        potentially_missing_sections=potentially_missing_sections,
    )

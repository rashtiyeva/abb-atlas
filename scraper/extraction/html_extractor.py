from urllib.parse import urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
from markdownify import markdownify

from scraper.models import ExtractedPage, PageSnapshot
from scraper.processing.cleaner import clean_dom
from scraper.processing.deduplicator import deduplicate_dom

BREADCRUMB_SELECTOR = 'nav[aria-label="breadcrumb"]'

BREADCRUMB_ITEM_SELECTOR = (
    'li:not([role="presentation"]):not([aria-hidden="true"])'
)

INLINE_FORMATTING_TAGS = ("strong", "b", "em", "i", "u")

ALLOWED_PDF_HOSTS = frozenset({
    "abb-bank.az",
    "cdn.abb-bank.az",
})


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

        if (
            left
            and right
            and left[-1].isalnum()
            and right[0].isalnum()
        ):
            element.insert_after(" ")


def extract_html(snapshot: PageSnapshot) -> ExtractedPage:
    soup = BeautifulSoup(snapshot.html, "html.parser")

    body = soup.body

    if body is None:
        raise ValueError(f"Missing HTML body: {snapshot.page.url}")

    breadcrumbs = extract_breadcrumbs(body)
    pdf_links = extract_pdf_links(body, snapshot.page.url)

    clean_dom(body)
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
    ).strip()

    if not content_markdown:
        raise ValueError(f"Empty page content: {snapshot.page.url}")

    return ExtractedPage(
        page=snapshot.page,
        title=title,
        content_markdown=content_markdown,
        captured_at=snapshot.captured_at,
        breadcrumbs=breadcrumbs,
        pdf_links=pdf_links,
    )
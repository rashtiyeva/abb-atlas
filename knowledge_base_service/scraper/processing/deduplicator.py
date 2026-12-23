from collections.abc import Iterable
from dataclasses import replace
from hashlib import sha256

from bs4 import Tag

from knowledge_base_service.scraper.models import (
    DeduplicatedPage,
    ExtractedPage,
    Language,
)

MOBILE_VARIANT_SELECTOR = '[class~="lg:hidden"]'

DESKTOP_DISPLAY_CLASSES = frozenset(
    {
        "lg:block",
        "lg:flex",
        "lg:grid",
        "lg:inline-flex",
    }
)

PROTECTED_TAGS = frozenset(
    {
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "td",
        "th",
        "form",
    }
)

PROTECTED_ROLES = frozenset(
    {
        "tab",
        "tablist",
        "tabpanel",
        "slider",
    }
)

PROTECTED_SELECTOR = (
    'table, form, [role="tab"], [role="tablist"], '
    '[role="tabpanel"], [role="slider"], [aria-expanded]'
)

MIN_STEPPER_TEXT_LENGTH = 20


type DeduplicationKey = tuple[
    str,
    Language,
    str,
    tuple[str, ...],
    frozenset[str],
    int,
]


def _content_signature(
    element: Tag,
) -> tuple[str, str, tuple[str, ...]]:
    text = " ".join(element.get_text(" ", strip=True).split())

    links = []

    if element.name == "a" and element.has_attr("href"):
        links.append(str(element["href"]))

    links.extend(str(link["href"]) for link in element.select("a[href]"))

    return element.name, text, tuple(links)


def _has_protected_content(element: Tag) -> bool:
    return (
        element.name in PROTECTED_TAGS
        or element.get("role") in PROTECTED_ROLES
        or element.has_attr("aria-expanded")
        or element.select_one(PROTECTED_SELECTOR) is not None
    )


def _is_desktop_variant(element: Tag) -> bool:
    classes = set(element.get("class", []))

    return "hidden" in classes and bool(classes & DESKTOP_DISPLAY_CLASSES)


def remove_responsive_duplicates(root: Tag) -> None:
    for mobile in root.select(MOBILE_VARIANT_SELECTOR):
        if mobile.decomposed or mobile.parent is None:
            continue

        if _has_protected_content(mobile):
            continue

        mobile_signature = _content_signature(mobile)

        if not mobile_signature[1]:
            continue

        for sibling in mobile.parent.find_all(recursive=False):
            if sibling is mobile:
                continue

            if not _is_desktop_variant(sibling):
                continue

            if _has_protected_content(sibling):
                continue

            if _content_signature(sibling) == mobile_signature:
                mobile.decompose()
                break


def remove_stepper_duplicates(root: Tag) -> None:
    for stepper in root.select("#stepper"):
        parents = [stepper, *stepper.find_all(True)]

        for parent in parents:
            if parent.decomposed:
                continue

            seen: set[tuple[str, str, tuple[str, ...]]] = set()

            for child in parent.find_all(recursive=False):
                if _has_protected_content(child):
                    continue

                signature = _content_signature(child)

                if len(signature[1]) < MIN_STEPPER_TEXT_LENGTH:
                    continue

                if signature in seen:
                    child.decompose()
                else:
                    seen.add(signature)


def deduplicate_dom(root: Tag) -> None:
    remove_responsive_duplicates(root)
    remove_stepper_duplicates(root)


def calculate_content_hash(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


def deduplicate_documents(
    documents: Iterable[ExtractedPage],
) -> list[DeduplicatedPage]:
    unique: dict[DeduplicationKey, DeduplicatedPage] = {}

    for document in documents:
        content_hash = calculate_content_hash(document.content_markdown)

        key = (
            content_hash,
            document.page.language,
            document.title,
            document.breadcrumbs,
            frozenset(document.pdf_links),
            document.potentially_missing_sections,
        )

        existing = unique.get(key)

        if existing is None:
            unique[key] = DeduplicatedPage(
                document=document,
                content_hash=content_hash,
            )
            continue

        url = document.page.url

        if url != existing.document.page.url and url not in existing.duplicate_urls:
            unique[key] = replace(
                existing,
                duplicate_urls=(*existing.duplicate_urls, url),
            )

    return list(unique.values())

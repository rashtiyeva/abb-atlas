import unicodedata
from dataclasses import replace

from scraper.models import ExtractedPage


def normalize_markdown(text: str) -> str:
    text = unicodedata.normalize("NFC", text)

    text = text.replace("\r\n", "\n").replace("\r", "\n")

    text = text.replace("\u00a0", " ").replace("\u202f", " ")

    return text.lstrip("\ufeff").strip("\n")


def normalize_inline_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)

    return " ".join(text.split())


def normalize_page(page: ExtractedPage) -> ExtractedPage:
    return replace(
        page,
        title=normalize_inline_text(page.title),
        content_markdown=normalize_markdown(
            page.content_markdown
        ),
        breadcrumbs=tuple(
            normalize_inline_text(item)
            for item in page.breadcrumbs
        ),
    )
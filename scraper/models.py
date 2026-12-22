from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Language(StrEnum):
    AZ = "az"
    EN = "en"
    RU = "ru"


@dataclass(frozen=True, slots=True)
class DiscoveredPage:
    url: str
    language: Language
    page_key: str
    sitemap_lastmod: str | None = None


@dataclass(frozen=True, slots=True)
class PageSnapshot:
    page: DiscoveredPage
    html: str
    captured_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    page: DiscoveredPage
    title: str
    content_markdown: str
    captured_at: datetime | None = None
    breadcrumbs: tuple[str, ...] = ()
    pdf_links: tuple[str, ...] = ()
    potentially_missing_sections: int = 0


@dataclass(frozen=True, slots=True)
class DeduplicatedPage:
    document: ExtractedPage
    content_hash: str
    duplicate_urls: tuple[str, ...] = ()

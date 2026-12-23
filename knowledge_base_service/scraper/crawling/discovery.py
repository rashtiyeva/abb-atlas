from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

from knowledge_base_service.scraper.config import ScraperConfig
from knowledge_base_service.scraper.models import DiscoveredPage, Language

SITEMAP_NAMESPACE = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def get_language_and_page_key(path: str, html_lang: str = "") -> tuple[Language, str]:
    normalized_path = path.strip("/")
    segments = normalized_path.split("/") if normalized_path else []

    if segments and segments[0] in Language:
        language = Language(segments.pop(0))
    else:
        code = html_lang.strip().lower().split("-")[0]
        language = Language(code) if code in Language else Language.EN

    page_key = "/" + "/".join(segments)

    return language, page_key


def discover_pages(
    sitemap_path: Path,
    config: ScraperConfig,
) -> list[DiscoveredPage]:
    root = ElementTree.parse(sitemap_path).getroot()

    if root.tag != f"{{{SITEMAP_NAMESPACE['sm']}}}urlset":
        raise ValueError("Expected a sitemap urlset")

    allowed_host = urlsplit(config.base_url).hostname

    pages: list[DiscoveredPage] = []
    seen_urls: set[str] = set()

    for entry in root.findall("sm:url", SITEMAP_NAMESPACE):
        url = entry.findtext("sm:loc", "", SITEMAP_NAMESPACE).strip()

        if not url or url in seen_urls:
            continue

        try:
            parsed_url = urlsplit(url)
        except ValueError:
            continue

        if (
            parsed_url.scheme != "https"
            or parsed_url.netloc.lower() != allowed_host
            or parsed_url.query
            or parsed_url.fragment
        ):
            continue

        language, page_key = get_language_and_page_key(parsed_url.path)

        pages.append(
            DiscoveredPage(
                url=url,
                language=language,
                page_key=page_key,
                sitemap_lastmod=entry.findtext(
                    "sm:lastmod",
                    namespaces=SITEMAP_NAMESPACE,
                ),
            )
        )

        seen_urls.add(url)

    return pages

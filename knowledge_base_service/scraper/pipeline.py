import logging
import re
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from knowledge_base_service.scraper.config import ScraperConfig
from knowledge_base_service.scraper.crawling.discovery import discover_pages
from knowledge_base_service.scraper.crawling.fetcher import load_snapshot
from knowledge_base_service.scraper.extraction.html_extractor import (
    EmptyPageError,
    extract_html,
)
from knowledge_base_service.scraper.models import ExtractedPage
from knowledge_base_service.scraper.processing.deduplicator import deduplicate_documents
from knowledge_base_service.scraper.processing.normalizer import normalize_page
from knowledge_base_service.scraper.storage.dataset_writer import write_dataset

logger = logging.getLogger(__name__)


def build_dataset_from_snapshots(
    sitemap_path: Path,
    snapshot_paths: Mapping[str, Path],
    output_path: Path,
    config: ScraperConfig,
    capture_dates: Mapping[str, datetime] | None = None,
) -> int:
    if not snapshot_paths:
        raise ValueError("No HTML snapshots provided")

    discovered_pages = discover_pages(sitemap_path, config)

    pages_by_url = {page.url: page for page in discovered_pages}

    normalized_documents: list[ExtractedPage] = []

    for url, snapshot_path in snapshot_paths.items():
        page = pages_by_url.get(url)

        if page is None:
            raise ValueError(f"URL not found in sitemap: {url}")

        captured_at = capture_dates.get(url) if capture_dates else None
        snapshot = load_snapshot(page, snapshot_path, captured_at)

        try:
            document = extract_html(snapshot)
        except EmptyPageError as error:
            logger.warning("%s", error)
            continue

        normalized_document = normalize_page(document)

        if page.page_key.startswith("/xeberler/") and re.fullmatch(
            r"# [^\n]+\s+\d{2}\.\d{2}\.\d{4}",
            normalized_document.content_markdown,
        ):
            logger.info("Skipping news without article text: %s", url)
            continue

        normalized_documents.append(normalized_document)

    if not normalized_documents:
        raise ValueError("No pages with content after cleaning")

    unique_documents = deduplicate_documents(normalized_documents)

    return write_dataset(unique_documents, output_path)

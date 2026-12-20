from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from scraper.config import ScraperConfig
from scraper.crawling.discovery import discover_pages
from scraper.crawling.fetcher import load_snapshot
from scraper.extraction.html_extractor import extract_html
from scraper.models import ExtractedPage
from scraper.processing.deduplicator import deduplicate_documents
from scraper.processing.normalizer import normalize_page
from scraper.storage.dataset_writer import write_dataset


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

    pages_by_url = {
        page.url: page
        for page in discovered_pages
    }

    normalized_documents: list[ExtractedPage] = []

    for url, snapshot_path in snapshot_paths.items():
        page = pages_by_url.get(url)

        if page is None:
            raise ValueError(f"URL not found in sitemap: {url}")

        captured_at = capture_dates.get(url) if capture_dates else None
        snapshot = load_snapshot(page, snapshot_path, captured_at)

        document = extract_html(snapshot)

        normalized_document = normalize_page(document)

        normalized_documents.append(normalized_document)

    unique_documents = deduplicate_documents(
        normalized_documents
    )

    return write_dataset(unique_documents, output_path)
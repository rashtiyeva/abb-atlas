import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from xml.etree.ElementTree import ParseError

from knowledge_base_service.scraper.config import ScraperConfig
from knowledge_base_service.scraper.crawling.acquisition import acquire
from knowledge_base_service.scraper.crawling.archives import build_index
from knowledge_base_service.scraper.crawling.discovery import discover_pages
from knowledge_base_service.scraper.pipeline import build_dataset_from_snapshots


def load_manifest(
    manifest_path: Path, dates: dict[str, datetime] | None = None
) -> dict[str, Path]:
    data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))

    if not isinstance(data, dict) or not data:
        raise ValueError("Manifest must be a non-empty JSON object")

    snapshot_paths: dict[str, Path] = {}

    for url, filename in data.items():
        if isinstance(filename, dict):
            if dates is not None and filename.get("captured_at"):
                dates[url] = datetime.fromisoformat(filename["captured_at"])
            filename = filename.get("file")
        if (
            not isinstance(url, str)
            or not url.strip()
            or not isinstance(filename, str)
            or not filename.strip()
        ):
            raise ValueError("Invalid manifest entry")

        snapshot_paths[url] = manifest_path.parent / filename

    return snapshot_paths


def main() -> int:
    config = ScraperConfig()

    parser = argparse.ArgumentParser(
        description="ABB Atlas scraper",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    discovery_parser = subparsers.add_parser(
        "discover",
        help="Discover URLs from a local sitemap",
    )

    discovery_parser.add_argument(
        "--sitemap",
        type=Path,
        default=config.raw_dir / "sitemap.xml",
    )

    index_parser = subparsers.add_parser(
        "index",
        help="Match sitemap URLs to public archive captures",
    )
    index_parser.add_argument(
        "--sitemap",
        type=Path,
        default=config.raw_dir / "sitemap.xml",
    )
    index_parser.add_argument(
        "--refresh",
        action="store_true",
        help="Refresh cached archive indexes",
    )

    acquire_parser = subparsers.add_parser(
        "acquire",
        help="Download archived HTML from the local candidate index",
    )
    acquire_parser.add_argument(
        "--limit", type=int, help="Process the first N matched URLs"
    )

    pdfs = subparsers.add_parser(
        "pdfs", help="Find and extract archived PDFs linked by saved HTML"
    )
    pdfs.add_argument("--limit", type=int, help="Maximum new PDF URLs to process")
    mode = pdfs.add_mutually_exclusive_group()
    mode.add_argument(
        "--cached-indexes", action="store_true", help="Use existing indexes only"
    )
    mode.add_argument("--refresh", action="store_true", help="Refresh PDF indexes")

    pdf_parser = subparsers.add_parser("pdf", help="Extract a local PDF to JSONL")
    pdf_parser.add_argument("path", type=Path)
    pdf_parser.add_argument("--url", help="Original PDF URL for citations")
    pdf_parser.add_argument("--output", type=Path)

    build_parser = subparsers.add_parser(
        "build",
        help="Build a JSONL dataset from HTML snapshots",
    )

    build_parser.add_argument(
        "--sitemap",
        type=Path,
        default=config.raw_dir / "sitemap.xml",
    )

    build_parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
    )

    build_parser.add_argument(
        "--output",
        type=Path,
        default=config.processed_dir / "abb_pages.jsonl",
    )

    args = parser.parse_args()

    try:
        if args.command == "discover":
            pages = discover_pages(args.sitemap, config)

            languages = Counter(page.language.value for page in pages)

            print(f"Total pages: {len(pages)}")
            print(f"Languages: {dict(languages)}")

        elif args.command == "index":
            report = build_index(args.sitemap, config, args.refresh)
            print(f"URLs: {report['matched_urls']}/{report['total_urls']}")
            print(
                f"Page keys: {report['matched_page_keys']}/{report['total_page_keys']}"
            )
            print(f"Languages: {dict(report['languages'])}")
            print(f"Output: {config.raw_dir / 'indexes'}")
            if report["errors"]:
                print(
                    "Incomplete refresh. See coverage.json and retry.", file=sys.stderr
                )
                return 1

        elif args.command == "acquire":
            return int(acquire(config, args.limit) > 0)

        elif args.command == "pdfs":
            from knowledge_base_service.scraper.crawling.pdfs import process_pdfs

            return process_pdfs(config, args.limit, args.refresh, args.cached_indexes)

        elif args.command == "pdf":
            from knowledge_base_service.scraper.extraction.pdf_extractor import (
                extract_pdf,
            )

            output = (
                args.output or config.processed_dir / "pdfs" / f"{args.path.stem}.jsonl"
            )
            count = extract_pdf(args.path, output, args.url)
            print(f"Extracted {count} PDF pages to {output}")

        elif args.command == "build":
            dates = {}
            snapshot_paths = load_manifest(args.manifest, dates)

            count = build_dataset_from_snapshots(
                sitemap_path=args.sitemap,
                snapshot_paths=snapshot_paths,
                output_path=args.output,
                config=config,
                capture_dates=dates,
            )

            print(f"Dataset created: {count} documents")
            print(f"Output: {args.output}")

    except (OSError, ValueError, ParseError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

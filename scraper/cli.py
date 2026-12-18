import argparse
import json
import sys

from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import ParseError

from scraper.config import ScraperConfig
from scraper.crawling.discovery import discover_pages
from scraper.pipeline import build_dataset_from_snapshots


def load_manifest(manifest_path: Path) -> dict[str, Path]:
    data = json.loads(
        manifest_path.read_text(encoding="utf-8-sig")
    )

    if not isinstance(data, dict) or not data:
        raise ValueError("Manifest must be a non-empty JSON object")

    snapshot_paths: dict[str, Path] = {}

    for url, filename in data.items():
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

            languages = Counter(
                page.language.value for page in pages
            )

            print(f"Total pages: {len(pages)}")
            print(f"Languages: {dict(languages)}")

        elif args.command == "build":
            snapshot_paths = load_manifest(args.manifest)

            count = build_dataset_from_snapshots(
                sitemap_path=args.sitemap,
                snapshot_paths=snapshot_paths,
                output_path=args.output,
                config=config,
            )

            print(f"Dataset created: {count} documents")
            print(f"Output: {args.output}")

    except (OSError, ValueError, ParseError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
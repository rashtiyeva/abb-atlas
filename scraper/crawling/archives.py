import json
import logging
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx

from scraper.config import ScraperConfig
from scraper.crawling.discovery import discover_pages

logger = logging.getLogger(__name__)
WAYBACK = "https://web.archive.org/cdx/search/cdx"


def _request(client, url, params):
    for attempt in range(3):
        try:
            query = urlencode(params, doseq=True, safe="/*:")
            response = client.get(f"{url}?{query}")
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as error:
            if (
                error.response.status_code not in (429, 500, 502, 503, 504)
                or attempt == 2
            ):
                raise
            delay = error.response.headers.get("Retry-After", "")
            if delay:
                if not delay.isdigit() or int(delay) > 120:
                    raise
                time.sleep(int(delay))
                continue
        except httpx.TransportError:
            if attempt == 2:
                raise
        time.sleep(5 * (attempt + 1))


def common_crawl(client, host, collection, mime="text/html"):
    url = f"https://index.commoncrawl.org/{collection}-index"
    params = {"url": f"{host}/*", "output": "json"}
    info = _request(client, url, {**params, "showNumPages": "true"}).json()
    for page in range(int(info["pages"])):
        time.sleep(1)
        response = _request(client, url, {**params, "page": page} if page else params)
        for line in response.text.splitlines():
            row = json.loads(line)
            if row.get("status") == "200" and row.get("mime") == mime:
                yield {
                    "url": row["url"],
                    "timestamp": row["timestamp"],
                    "source": "common_crawl",
                    "collection": collection,
                    "filename": row["filename"],
                    "offset": int(row["offset"]),
                    "length": int(row["length"]),
                }


def wayback(client, host, mime="text/html"):
    params = {
        "url": f"{host}/*",
        "filter": ["statuscode:200", f"mimetype:{mime}"],
        "fl": "original,timestamp",
        "output": "json",
        "showResumeKey": "true",
        "limit": "50000",
    }
    while True:
        rows = _request(client, WAYBACK, params).json()
        if rows == []:
            return
        if not isinstance(rows, list) or rows[0] != ["original", "timestamp"]:
            raise ValueError("Unexpected Wayback CDX response")
        resume = None
        if len(rows[-1]) == 1:
            resume = rows.pop()[0]
        for row in rows[1:]:
            if row:
                url, timestamp = row
                yield {"url": url, "timestamp": timestamp, "source": "wayback"}
        if not resume:
            return
        if resume == params.get("resumeKey"):
            raise ValueError("Repeated Wayback resume key")
        params["resumeKey"] = resume
        time.sleep(1)


def _write_jsonl(path, records):
    temp = path.with_suffix(".jsonl.tmp")
    try:
        with temp.open("w", encoding="utf-8") as file:
            for record in records:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def build_index(sitemap: Path, config: ScraperConfig, refresh=False):
    pages = discover_pages(sitemap, config)
    if not pages:
        raise ValueError("No pages in sitemap")
    directory = config.raw_dir / "indexes"
    directory.mkdir(parents=True, exist_ok=True)
    host = urlsplit(config.base_url).hostname
    candidates = {page.url: [] for page in pages}
    errors = {}
    counts = {}

    with httpx.Client(timeout=max(60, config.request_timeout)) as client:
        sources = {
            name: common_crawl(client, host, name) for name in config.crawl_collections
        }
        sources["wayback"] = wayback(client, host)
        for name, records in sources.items():
            path = directory / f"{name}.jsonl"
            if refresh or not path.exists():
                print(f"Fetching {name}...", flush=True)
                try:
                    _write_jsonl(path, records)
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                    errors[name] = str(error)
                    logger.warning("%s: %s", name, error)
                    if not path.exists():
                        continue
                    logger.warning("Using previous cache for %s", name)

            urls = set()
            with path.open(encoding="utf-8") as file:
                for line in file:
                    record = json.loads(line)
                    url = record.pop("url")
                    if url in candidates:
                        urls.add(url)
                        candidates[url].append(record)
            counts[name] = len(urls)
            print(f"{name}: {len(urls)} matched URLs", flush=True)

    if not counts:
        raise ValueError("No archive indexes available")

    for records in candidates.values():
        # CDX timestamps are zero-padded UTC strings (YYYYMMDDhhmmss).
        records.sort(key=lambda item: item["timestamp"], reverse=True)

    _write_jsonl(
        directory / "candidates.jsonl",
        (
            {
                "url": page.url,
                "language": page.language.value,
                "page_key": page.page_key,
                "candidates": candidates[page.url],
            }
            for page in pages
        ),
    )
    matched = [page for page in pages if candidates[page.url]]
    summary = {
        "errors": errors,
        "sources": counts,
        "total_urls": len(pages),
        "matched_urls": len(matched),
        "unmatched_urls": len(pages) - len(matched),
        "total_page_keys": len({page.page_key for page in pages}),
        "matched_page_keys": len({page.page_key for page in matched}),
        "languages": Counter(page.language.value for page in matched),
        "sections": Counter(
            page.page_key.split("/")[1] if "/" in page.page_key[1:] else "standalone"
            for page in matched
        ),
        "latest_by_month": Counter(
            candidates[page.url][0]["timestamp"][:6] for page in matched
        ),
    }
    (directory / "coverage.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    return summary

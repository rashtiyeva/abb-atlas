import json
import time
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
from bs4 import BeautifulSoup
from warcio.archiveiterator import ArchiveIterator
from warcio.exceptions import ArchiveLoadFailed

from knowledge_base_service.scraper.config import ScraperConfig
from knowledge_base_service.scraper.processing.cleaner import clean_dom


def _save(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(content)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _validate(html: str):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True).lower() if soup.title else ""
    if soup.body:
        clean_dom(soup.body)
    if not soup.body or not soup.body.get_text(" ", strip=True):
        raise ValueError("Empty or incomplete HTML")
    if any(
        msg in title
        for msg in (
            "just a moment",
            "access denied",
            "403 forbidden",
            "wayback machine",
            "temporarily offline",
            "404 not found",
        )
    ):
        raise ValueError("Archive error or blocked page")


def download_bytes(client, url, record, mime):
    if record["source"] == "wayback":
        endpoint = f"https://web.archive.org/web/{record['timestamp']}id_/{url}"
        response = client.get(endpoint)
        response.raise_for_status()
        if mime not in response.headers.get("content-type", "").lower():
            raise ValueError(f"Expected {mime}")
        return response.content

    if record["source"] != "common_crawl":
        raise ValueError("Unexpected archive")
    start = record["offset"]
    end = start + record["length"] - 1
    headers = {"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
    endpoint = "https://data.commoncrawl.org/" + record["filename"]
    with client.stream("GET", endpoint, headers=headers) as response:
        response.raise_for_status()
        if response.status_code != 206 or not response.headers.get(
            "Content-Range", ""
        ).startswith(f"bytes {start}-{end}/"):
            raise ValueError("Missing WARC byte range")
        data = response.read()
    if len(data) != record["length"]:
        raise ValueError("Truncated WARC")
    for item in ArchiveIterator(BytesIO(data)):
        if (
            item.rec_type == "response"
            and item.rec_headers.get_header("WARC-Target-URI") == url
            and item.http_headers
            and item.http_headers.get_statuscode() == "200"
        ):
            return item.content_stream().read()
    raise ValueError("No matching response in WARC")


def _acquire_page(client, directory, row, cached):
    url = row["url"]
    if cached:
        try:
            _validate((directory / cached["file"]).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            cached = None

    error = "No valid snapshot"
    for record in row["candidates"]:
        captured = datetime.strptime(record["timestamp"], "%Y%m%d%H%M%S").replace(
            tzinfo=UTC
        )
        if cached and datetime.fromisoformat(cached["captured_at"]) >= captured:
            return cached, "cached"
        time.sleep(2)
        try:
            html = download_bytes(client, url, record, "text/html").decode("utf-8-sig")
            _validate(html)
        except (httpx.HTTPError, ValueError, ArchiveLoadFailed, EOFError) as exc:
            error = str(exc)
            if (
                isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code == 429
            ):
                raise ValueError(
                    "Archive rate limit reached. Resume later with acquire."
                ) from exc
            continue

        name = sha256(url.encode()).hexdigest()[:16]
        path = directory / row["language"] / f"{name}-{record['timestamp']}.html"
        _save(path, html)
        return {
            "file": path.relative_to(directory).as_posix(),
            "source": record["source"],
            "captured_at": captured.isoformat(),
            "downloaded_at": datetime.now(UTC).isoformat(),
        }, "downloaded"
    if cached:
        return cached, "cached"
    return None, error


def acquire(config: ScraperConfig, limit: int | None = None):
    if limit is not None and limit < 1:
        raise ValueError("--limit must be positive")
    index = config.raw_dir / "indexes" / "candidates.jsonl"
    directory = config.raw_dir / "snapshots"
    manifest = directory / "archive.json"
    local = {}
    entries = {}
    for source in (directory / "manifest.json", manifest):
        if source.exists():
            for url, item in json.loads(source.read_text(encoding="utf-8-sig")).items():
                if isinstance(item, dict) and item.get("captured_at"):
                    target = entries if source == manifest else local
                    target[url] = item

    with index.open(encoding="utf-8") as file:
        rows = [row for row in map(json.loads, file) if row["candidates"]][:limit]
    if not rows:
        raise ValueError("No archive candidates. Run index first.")
    counts = Counter()
    with httpx.Client(timeout=config.request_timeout) as client:
        for number, row in enumerate(rows, 1):
            url = row["url"]
            entry, status = _acquire_page(
                client, directory, row, entries.get(url) or local.get(url)
            )
            changed = entries.get(url) != entry
            if entry:
                entries[url] = entry
            else:
                entries.pop(url, None)
            if changed:
                _save(manifest, json.dumps(entries, indent=2))
            counts[status if entry else "failed"] += 1
            print(f"[{number}/{len(rows)}] {url} {status}", flush=True)
    print(dict(counts))
    if manifest.exists():
        print(f"Manifest: {manifest}")
    return counts["failed"]

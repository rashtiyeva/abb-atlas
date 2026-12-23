import json
import re
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from hashlib import sha256
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup

from knowledge_base_service.scraper.crawling.acquisition import _save, download_bytes
from knowledge_base_service.scraper.crawling.archives import (
    _write_jsonl,
    common_crawl,
    wayback,
)
from knowledge_base_service.scraper.crawling.discovery import get_language_and_page_key
from knowledge_base_service.scraper.extraction.html_extractor import (
    ALLOWED_PDF_HOSTS,
    extract_pdf_links,
)
from knowledge_base_service.scraper.extraction.pdf_extractor import extract_pdf

PDF_LINK = re.compile(
    r'https://(?:cdn\.)?abb-bank\.az/[^"\\<>\s?#]+?\.pdf(?=["\\<>\s?#]|$)',
    re.IGNORECASE,
)
MIME = "application/pdf"


def discover_pdfs(directory):
    manifest = {}
    for name in ("manifest.json", "archive.json"):
        path = directory / name
        if path.exists():
            manifest.update(json.loads(path.read_text(encoding="utf-8-sig")))
    links = defaultdict(list)
    for url, item in manifest.items():
        filename = item["file"] if isinstance(item, dict) else item
        html = (directory / filename).read_text(encoding="utf-8-sig")
        if ".pdf" not in html.lower():
            continue
        soup = BeautifulSoup(html, "html.parser")
        visible = set(extract_pdf_links(soup, url))
        embedded = set()
        for script in soup.find_all("script"):
            content = script.string or ""
            if "self.__next_f.push" in content:
                embedded.update(PDF_LINK.findall(content.replace(r"\/", "/")))
        language, key = get_language_and_page_key(
            urlsplit(url).path, soup.html.get("lang", "") if soup.html else ""
        )
        for link in sorted(visible | embedded):
            links[link].append(
                {
                    "url": url,
                    "page_key": key,
                    "language": language.value,
                    "found_in": "link" if link in visible else "script",
                }
            )
    print(f"{len(manifest)} HTML files, {len(links)} unique PDF links", flush=True)
    return links


def pdf_index(client, config, links, refresh, cached_only):
    directory = config.raw_dir / "indexes"
    directory.mkdir(parents=True, exist_ok=True)
    errors = {}
    matches = defaultdict(list)
    for host in sorted({urlsplit(url).hostname for url in links} & ALLOWED_PDF_HOSTS):
        unavailable = False
        for name in ("wayback", *config.crawl_collections):
            path = directory / f"pdf-{name}-{host}.jsonl"
            if cached_only and not path.exists():
                errors[path.name] = "Index not cached"
                continue
            if refresh or not path.exists():
                if unavailable and name != "wayback":
                    errors[path.name] = "Deferred after Common Crawl error"
                else:
                    print(f"Fetching PDF index: {name} {host}", flush=True)
                    try:
                        rows = (
                            wayback(client, host, MIME)
                            if name == "wayback"
                            else common_crawl(client, host, name, MIME)
                        )
                        _write_jsonl(path, rows)
                    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                        errors[path.name] = str(error)
                        unavailable = name != "wayback"
            if path.exists():
                with path.open(encoding="utf-8") as file:
                    for row in map(json.loads, file):
                        if row["url"] in links:
                            matches[row["url"]].append(row)
    for records in matches.values():
        records.sort(key=lambda r: r["timestamp"], reverse=True)
    return matches, errors


def process_pdfs(config, limit=None, refresh=False, cached_only=False):
    if limit is not None and limit < 1:
        raise ValueError("--limit must be positive")
    links = discover_pdfs(config.raw_dir / "snapshots")
    raw = config.raw_dir / "pdfs"
    raw.mkdir(parents=True, exist_ok=True)
    output = config.processed_dir / "pdfs"
    report = raw / "manifest.json"
    previous = {}
    if report.exists() and not refresh:
        previous = json.loads(report.read_text(encoding="utf-8"))["documents"]
    results = {}
    with httpx.Client(timeout=config.request_timeout) as client:
        matches, errors = pdf_index(client, config, links, refresh, cached_only)
        print(f"{len(matches)} URLs with archived PDFs", flush=True)
        attempts = 0
        for url, parents in links.items():
            info = results[url] = {"parents": parents, "status": "missing"}
            for record in matches.get(url, []):
                timestamp = record["timestamp"]
                captured = datetime.strptime(timestamp, "%Y%m%d%H%M%S").replace(
                    tzinfo=UTC
                )
                stem = sha256(url.encode()).hexdigest()[:16] + "-" + timestamp
                path = raw / f"{stem}.pdf"
                target = output / f"{stem}.jsonl"
                cached = previous.get(url, {})
                if (
                    cached.get("file") == path.name
                    and cached.get("parents") == parents
                    and path.exists()
                    and target.exists()
                    and cached.get("format") == "markdown"
                ):
                    results[url] = cached
                    break
                if not path.exists() and info["status"] == "missing":
                    if limit is not None and attempts >= limit:
                        info["status"] = "pending"
                        break
                    attempts += 1
                try:
                    if not path.exists():
                        time.sleep(2)
                        data = download_bytes(client, url, record, MIME)
                        if b"%PDF-" not in data[:1024]:
                            raise ValueError("Missing PDF header")
                        temp = path.with_suffix(".part")
                        temp.write_bytes(data)
                        temp.replace(path)
                    count = extract_pdf(
                        path,
                        target,
                        url,
                        captured_at=captured.isoformat(),
                        parents=parents,
                    )
                    with target.open(encoding="utf-8") as file:
                        no_text = [
                            r["page_number"]
                            for r in map(json.loads, file)
                            if r["status"] == "no_text"
                        ]
                except Exception as exc:
                    if (
                        isinstance(exc, httpx.HTTPStatusError)
                        and exc.response.status_code == 429
                    ):
                        raise ValueError(
                            "Archive rate limit reached. Resume later with pdfs."
                        ) from exc
                    info.update(status="failed", error=str(exc))
                    continue
                info.pop("error", None)
                info.update(
                    status="ok" if not no_text else "review",
                    pages=count,
                    format="markdown",
                    no_text_pages=no_text,
                    source=record["source"],
                    captured_at=captured.isoformat(),
                    file=path.name,
                    output=target.name,
                )
                print(f"{count} pages: {url}", flush=True)
                break
    totals = Counter(item["status"] for item in results.values())
    _save(
        report,
        json.dumps(
            {"errors": errors, "counts": totals, "documents": results},
            ensure_ascii=False,
            indent=2,
        ),
    )
    print(dict(totals), report)
    if errors:
        print("Incomplete archive coverage. See errors in manifest.")
    return int(bool((errors and not cached_only) or totals["failed"]))

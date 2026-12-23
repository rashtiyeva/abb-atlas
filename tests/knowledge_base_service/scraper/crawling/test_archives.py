import json

import httpx

from knowledge_base_service.scraper.config import ScraperConfig
from knowledge_base_service.scraper.crawling import archives


def test_archive_index(tmp_path, monkeypatch):
    config = ScraperConfig(data_dir=tmp_path, crawl_collections=("CC-test",))
    sitemap = tmp_path / "sitemap.xml"
    url = "https://abb-bank.az/ferdi/card"
    sitemap.write_text(f"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
        <url><loc>{url}</loc></url>
        <url><loc>https://abb-bank.az/ru/ferdi/card</loc></url>
    </urlset>""")
    calls = []

    def respond(_client, endpoint):
        request = httpx.Request("GET", endpoint)
        params = request.url.params
        calls.append(endpoint)
        if endpoint.startswith(archives.WAYBACK):
            rows = [["original", "timestamp"]]
            if "resumeKey" in params:
                rows.append([url, "20261201000000"])
            else:
                rows.extend([[url, "20261001000000"], [], ["next"]])
            return httpx.Response(200, request=request, json=rows)
        if "showNumPages" in params:
            return httpx.Response(200, request=request, json={"pages": 2})
        record = {
            "url": url if params.get("page") else url + "-old",
            "timestamp": "20261101000000",
            "status": "200",
            "mime": "text/html",
            "filename": "file.warc.gz",
            "offset": "10",
            "length": "99",
        }
        return httpx.Response(200, request=request, json=record)

    monkeypatch.setattr(archives.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(httpx.Client, "get", respond)
    report = archives.build_index(sitemap, config)
    assert not report["errors"]
    assert report["matched_urls"] == report["unmatched_urls"] == 1
    assert report["matched_page_keys"] == report["total_page_keys"] == 1
    assert report["languages"] == {"en": 1}
    directory = config.raw_dir / "indexes"
    output = directory / "candidates.jsonl"
    first, second = map(json.loads, output.read_text().splitlines())
    assert second["candidates"] == []
    assert [row["timestamp"] for row in first["candidates"]] == [
        "20261201000000",
        "20261101000000",
        "20261001000000",
    ]
    assert first["candidates"][1]["offset"] == 10
    assert archives.build_index(sitemap, config) == report
    assert len(calls) == 5

    original = output.read_bytes()

    def fail(*_args, **_kwargs):
        raise httpx.ReadTimeout("offline")

    monkeypatch.setattr(httpx.Client, "get", fail)
    partial = archives.build_index(sitemap, config, refresh=True)
    assert set(partial["errors"]) == {"CC-test", "wayback"}
    assert output.read_bytes() == original

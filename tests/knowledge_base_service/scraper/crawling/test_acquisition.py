import httpx

from knowledge_base_service.scraper.crawling import acquisition


def test_acquire_skips_blocked_snapshot_and_reuses_valid_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(acquisition.time, "sleep", lambda _seconds: None)
    newest = "20260501000000"
    older = "20260401000000"
    row = {
        "url": "https://abb-bank.az/en/cards",
        "language": "en",
        "candidates": [
            {"source": "wayback", "timestamp": stamp} for stamp in (newest, older)
        ],
    }
    calls = []

    def respond(request):
        calls.append(request.url.path)
        html = (
            "<title>Access denied</title><body>Blocked</body>"
            if newest in request.url.path
            else "<body><main>Card terms</main></body>"
        )
        return httpx.Response(200, html=html)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        saved, status = acquisition._acquire_page(client, tmp_path, row, None)
        assert status == "downloaded"
        assert len(calls) == 2
        assert newest in calls[0] and older in calls[1]
        assert "Card terms" in (tmp_path / saved["file"]).read_text(encoding="utf8")

        row["candidates"] = row["candidates"][1:]
        assert acquisition._acquire_page(client, tmp_path, row, saved) == (
            saved,
            "cached",
        )
        assert len(calls) == 2

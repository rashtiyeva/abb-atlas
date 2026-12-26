import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import APITimeoutError

from knowledge_base_service import api
from knowledge_base_service.web_search import provider as web_search


def provider_output(rows):
    text = ""
    annotations = []
    for finding, url in rows:
        text += (finding + " ") if finding else ""
        start = len(text)
        text += "[source]"
        annotations.append(
            {
                "type": "url_citation",
                "start_index": start,
                "end_index": len(text),
                "url": url,
                "title": "Official page",
            }
        )
        text += "\n"
    return [
        {
            "type": "message",
            "content": [
                {"type": "output_text", "text": text, "annotations": annotations}
            ],
        }
    ]


@pytest.mark.parametrize(
    ("question", "domains"),
    [
        ("What are ABB card options?", ("abb-bank.az",)),
        ("What is ABB Invest?", ("abb-bank.az", "abbinvest.az")),
        ("What is ABB Innovation?", ("abb-bank.az", "abbinnovation.az")),
    ],
)
def test_affiliate_domains_expand_only_for_relevant_questions(question, domains):
    assert web_search.domains_for(question) == domains


def test_web_evidence_filters_and_deduplicates_before_limit():
    output = provider_output(
        [
            ("Wrong host", "https://abb-bank.az.example.test/a"),
            ("Wrong scheme", "http://abb-bank.az/a"),
            ("Wrong affiliate", "https://abbinvest.az/a"),
            ("Cited fee is 25 AZN.", "https://abb-bank.az/a"),
            ("The fee applies to digital cards.", "https://www.abb-bank.az/a"),
            ("Other official page", "https://cdn.abb-bank.az/b"),
            ("Another official page", "https://abb-bank.az/c"),
            ("Fourth official page", "https://abb-bank.az/d"),
            ("Fifth official page", "https://abb-bank.az/e"),
        ]
    )
    hits = web_search.extract_hits(output, ("abb-bank.az",))
    assert [hit["metadata"]["url"] for hit in hits] == [
        "https://abb-bank.az/a",
        "https://cdn.abb-bank.az/b",
        "https://abb-bank.az/c",
    ]
    assert len({hit["chunk_id"] for hit in hits}) == 3
    assert all(hit["metadata"]["source_type"] == "web" for hit in hits)
    assert hits[0]["text"] == "Cited fee is 25 AZN.\nThe fee applies to digital cards."


def test_no_web_evidence_without_a_usable_attribution():
    assert (
        web_search.extract_hits(
            provider_output(
                [
                    ("", "https://abb-bank.az/a"),
                    ("Off-domain", "https://elsewhere.test"),
                ]
            ),
            ("abb-bank.az",),
        )
        == []
    )


async def request_web(question):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://kb"
    ) as client:
        return await client.post("/internal/web-search", json={"question": question})


def test_web_search_endpoint_calls_provider_with_domain_filter(monkeypatch, caplog):
    caplog.set_level("INFO", logger="uvicorn.error")
    output = [{"type": "web_search_call", "action": {"type": "search"}}]
    output.extend(provider_output([("Official finding", "https://abbinvest.az/a")]))
    create = AsyncMock(
        return_value=SimpleNamespace(
            status="completed", model_dump=lambda: {"output": output}
        )
    )

    monkeypatch.setattr(
        api.app.state,
        "web_client",
        SimpleNamespace(responses=SimpleNamespace(create=create)),
        raising=False,
    )
    response = asyncio.run(request_web("What does ABB Invest offer?"))
    assert response.status_code == 200
    assert response.json()["hits"][0]["text"] == "Official finding"
    args = create.await_args.kwargs
    assert args["input"] == "What does ABB Invest offer?"
    assert args["tools"] == [
        {
            "type": "web_search",
            "filters": {"allowed_domains": ["abb-bank.az", "abbinvest.az"]},
        }
    ]
    assert args["instructions"] == web_search.SYSTEM_PROMPT
    assert "## Findings and citations" in args["instructions"]
    assert args["tool_choice"] == "required"
    assert args["service_tier"] == "fast"
    assert args["store"] is False
    assert "tool_calls=1" in caplog.text


def test_web_search_endpoint_maps_timeout(monkeypatch):
    monkeypatch.setattr(api.app.state, "web_client", AsyncMock(), raising=False)
    timeout = APITimeoutError(request=httpx.Request("POST", "https://example.test"))
    monkeypatch.setattr(api, "web_search", AsyncMock(side_effect=timeout))
    response = asyncio.run(request_web("Which ABB cards are available?"))
    assert response.status_code == 504
    assert response.json() == {"detail": "Web search timed out"}


def test_web_evidence_preserves_distinct_pdf_locations_with_one_document_key():
    urls = [
        "https://abb-bank.az/tariffs.pdf#page=1",
        "https://abb-bank.az/tariffs.pdf#page=2",
    ]
    lines = [
        (
            "EFFECTIVE 2026-01-01 TO 2026-12-31 | The digital card fee is 25 AZN.",
            urls[0],
        ),
        ("EFFECTIVE 2026-01-01 TO ONGOING | The physical card fee is 50 AZN.", urls[1]),
        ("Supporting official page", "https://abb-bank.az/b"),
        ("Another official page", "https://abb-bank.az/c"),
        ("Fourth document", "https://abb-bank.az/d"),
    ]
    first, second, *others = web_search.extract_hits(
        provider_output(lines), ("abb-bank.az",)
    )
    assert len(others) == 2
    assert [first["metadata"]["url"], second["metadata"]["url"]] == urls
    assert first["metadata"]["document_url"] == second["metadata"]["document_url"]
    assert first["chunk_id"] != second["chunk_id"]
    assert first["text"] == "The digital card fee is 25 AZN."
    assert second["text"] == "The physical card fee is 50 AZN."
    assert first["metadata"]["effective_to"] == "2026-12-31"
    assert second["metadata"]["effective_to"] == "ongoing"


@pytest.mark.parametrize(
    ("status", "output", "expected_status"),
    [
        ("completed", [], 200),
        ("incomplete", [], 502),
        ("completed", [{"type": "message", "content": [{"type": "refusal"}]}], 502),
    ],
)
def test_endpoint_distinguishes_empty_incomplete_and_refused(
    monkeypatch, status, output, expected_status
):
    create = AsyncMock(
        return_value=SimpleNamespace(
            status=status, model_dump=lambda: {"output": output}
        )
    )
    monkeypatch.setattr(
        api.app.state,
        "web_client",
        SimpleNamespace(responses=SimpleNamespace(create=create)),
        raising=False,
    )
    response = asyncio.run(request_web("What cards does ABB Bank offer?"))

    assert response.status_code == expected_status
    if expected_status == 200:
        assert response.json() == {"hits": []}


def test_published_and_unknown_periods_remain_separate():
    url = "https://abb-bank.az/card"
    hits = web_search.extract_hits(
        provider_output(
            [("PUBLISHED | Standard fee: 10 AZN.", url), ("Promotion fee: 1 AZN.", url)]
        ),
        ("abb-bank.az",),
    )
    assert len(hits) == 2
    assert hits[0]["metadata"]["published_only"] is True
    assert hits[0]["text"] == "Standard fee: 10 AZN."
    assert "published_only" not in hits[1]["metadata"]


def test_missing_web_client_does_not_trigger_provider(monkeypatch):
    monkeypatch.setattr(api.app.state, "web_client", None, raising=False)
    assert asyncio.run(request_web("ABB contact center")).status_code == 503


def test_lifespan_shares_and_closes_web_client(monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setattr(api, "load_settings", lambda: None)
    monkeypatch.setattr(api, "load_corpus", lambda _: ("test", []))
    monkeypatch.setattr(api, "qdrant_client", lambda: nullcontext())
    monkeypatch.setattr(api, "point_count", lambda *_: 0)
    monkeypatch.setattr(api, "HybridRetriever", lambda *_: None)
    monkeypatch.setattr(api, "bge_model", lambda: None)
    monkeypatch.setattr(api, "load_model", lambda: None)
    client = AsyncMock()
    monkeypatch.setattr(api, "AsyncOpenAI", lambda **_: client)
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(api, "web_search", search)

    async def check():
        async with api.lifespan(api.app):
            for _ in range(2):
                response = await request_web("ABB contact center")
                assert response.status_code == 200
                assert search.await_args.args[1] is client.__aenter__.return_value
        client.__aenter__.assert_awaited_once()
        client.__aexit__.assert_awaited_once()

    asyncio.run(check())

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from langchain_openai.chat_models.base import OpenAIRefusalError

from knowledge_base_service import api as kb
from qa_service import api as qa
from qa_service import generation


async def post_question(question, transport):
    async with httpx.AsyncClient(transport=transport, base_url="http://kb") as client:
        qa.app.state.knowledge_base = client
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=qa.app), base_url="http://qa"
        ) as browser:
            return await browser.post("/api/chat", json={"question": question})


@pytest.mark.parametrize(
    ("question", "status", "answer"),
    [
        ("What is Tam Visa?", "answered", "A debit card [1]."),
        ("What is the weather?", "out_of_scope", "I can help with ABB questions."),
        (
            "What is the current fee?",
            "insufficient_evidence",
            "I couldn't verify the fee.",
        ),
    ],
)
def test_chat_through_both_services(monkeypatch, question, status, answer):
    hit = {
        "chunk_id": "card",
        "text": "Tam Visa is a debit card.",
        "metadata": {"url": "https://abb-bank.az/tam-visa"},
    }

    def rankings(query, vector, limit, depth):
        assert (query, vector, limit, depth) == (question, [0.1], 10, 30)
        return {"hybrid": [hit]}

    monkeypatch.setattr(
        kb.app.state, "retriever", SimpleNamespace(rankings=rankings), raising=False
    )
    monkeypatch.setattr(kb, "encode", lambda texts: [[0.1]])
    monkeypatch.setattr(kb, "rerank", lambda query, hits, limit: hits[:limit])
    ids = [1] if status == "answered" else []
    model = AsyncMock(
        return_value=generation.GeneratedAnswer(
            status=status, answer=answer, cited_source_ids=ids
        )
    )
    monkeypatch.setattr(
        generation, "answer_generator", lambda: SimpleNamespace(ainvoke=model)
    )

    response = asyncio.run(post_question(question, httpx.ASGITransport(app=kb.app)))
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == status
    assert body["answer"] == answer
    assert body["answer_id"]
    assert [item["id"] for item in body["citations"]] == ids
    assert "hits" not in body
    for name in ("retrieval_ms", "reranking_ms", "generation_ms", "total_ms"):
        assert body[name] >= 0
    model.assert_awaited_once()


def test_chat_rejects_blank_question():
    response = asyncio.run(post_question("   ", httpx.ASGITransport(app=kb.app)))
    assert response.status_code == 422


@pytest.mark.parametrize("status", [502, 503, 504])
def test_chat_handles_search_errors(status):
    def fail(request):
        assert request.headers["X-Request-ID"]
        if status == 504:
            raise httpx.ReadTimeout("Internal timeout")
        if status == 503:
            raise httpx.ConnectError("Internal error")
        return httpx.Response(
            200, json={"hits": [{}], "retrieval_ms": 1, "reranking_ms": 2}
        )

    response = asyncio.run(post_question("Tam Visa?", httpx.MockTransport(fail)))
    assert response.status_code == status
    assert "Internal" not in response.text


def test_chat_handles_model_refusal_without_exposing_provider_message(monkeypatch):
    model = AsyncMock(side_effect=OpenAIRefusalError("Provider-only refusal text"))
    monkeypatch.setattr(
        generation, "answer_generator", lambda: SimpleNamespace(ainvoke=model)
    )

    def search_result(request):
        return httpx.Response(
            200, json={"hits": [], "retrieval_ms": 1, "reranking_ms": 2}
        )

    response = asyncio.run(
        post_question("What is Tam Visa?", httpx.MockTransport(search_result))
    )

    assert response.status_code == 502
    assert response.json() == {"detail": "The model declined to answer this request"}
    model.assert_awaited_once()

import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from langchain_openai.chat_models.base import OpenAIRefusalError

from knowledge_base_service import api as kb
from qa_service import api as qa
from qa_service import generation, storage


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    path = tmp_path / "data" / "qa.sqlite3"
    monkeypatch.setattr(storage, "DATABASE", path)
    storage.initialize_database()
    with closing(sqlite3.connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        yield connection


async def post_question(question, transport, **fields):
    async with httpx.AsyncClient(transport=transport, base_url="http://kb") as client:
        qa.app.state.knowledge_base = client
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=qa.app), base_url="http://qa"
        ) as browser:
            return await browser.post(
                "/api/chat", json={"question": question, **fields}
            )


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
def test_chat_through_both_services(database, monkeypatch, question, status, answer):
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
    (row,) = database.execute("SELECT * FROM interactions")
    assert row["interaction_id"] == body["answer_id"]
    assert row["conversation_id"] == body["conversation_id"]
    assert datetime.fromisoformat(row["received_at"]).utcoffset() == timedelta(0)
    assert row["question"] == question
    assert row["answer"] == answer
    assert row["status"] == status
    assert row["answer_source"] == ("rag" if ids else None)
    assert json.loads(row["citations_json"]) == body["citations"]
    for name in ("retrieval_ms", "reranking_ms", "generation_ms", "total_ms"):
        assert body[name] >= 0
        assert row[name] == body[name]
    model.assert_awaited_once()


def test_chat_rejects_blank_question(database):
    response = asyncio.run(post_question("   ", httpx.ASGITransport(app=kb.app)))
    assert response.status_code == 422
    assert database.execute("SELECT COUNT(*) FROM interactions").fetchone()[0] == 0


@pytest.mark.parametrize("status", [502, 503, 504])
def test_chat_handles_search_errors(status, database):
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
    (row,) = database.execute("SELECT * FROM interactions")
    assert row["status"] == "error"
    assert row["answer"] is None
    assert row["answer_source"] is None
    assert row["retrieval_ms"] is row["reranking_ms"] is row["generation_ms"] is None
    assert row["total_ms"] >= 0


def test_chat_handles_model_refusal_without_exposing_provider_message(
    monkeypatch, database
):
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
    (row,) = database.execute("SELECT * FROM interactions")
    assert row["status"] == "error"
    assert row["answer"] is None
    assert row["retrieval_ms"] == 1
    assert row["reranking_ms"] == 2
    assert row["generation_ms"] >= 0


def test_chat_groups_questions_by_conversation(database, monkeypatch):
    def search_result(request):
        return httpx.Response(
            200, json={"hits": [], "retrieval_ms": 1, "reranking_ms": 2}
        )

    transport = httpx.MockTransport(search_result)
    result = generation.GenerationResult(
        status="insufficient_evidence", answer="No evidence.", has_enough_evidence=False
    )
    monkeypatch.setattr(qa, "generate_answer", AsyncMock(return_value=result))
    first = asyncio.run(post_question("Tam Visa?", transport)).json()
    second = asyncio.run(
        post_question("Fees?", transport, conversation_id=first["conversation_id"])
    ).json()
    third = asyncio.run(post_question("Loans?", transport)).json()
    assert (
        first["conversation_id"]
        == second["conversation_id"]
        != third["conversation_id"]
    )
    assert first["answer_id"] != second["answer_id"]
    storage.initialize_database()
    rows = database.execute(
        "SELECT interaction_id FROM interactions WHERE conversation_id = ?",
        (first["conversation_id"],),
    )
    assert {row["interaction_id"] for row in rows} == {
        first["answer_id"],
        second["answer_id"],
    }


def test_chat_rejects_invalid_conversation_id():
    response = asyncio.run(
        post_question("Fees?", httpx.ASGITransport(app=kb.app), conversation_id="bad")
    )
    assert response.status_code == 422


def test_storage_failure_preserves_search_timeout(monkeypatch):
    def fail(request):
        raise httpx.ReadTimeout("Timeout")

    monkeypatch.setattr(storage, "DATABASE", storage.DATABASE.parent)
    response = asyncio.run(post_question("Fees?", httpx.MockTransport(fail)))
    assert response.status_code == 504
    assert response.json() == {"detail": "Knowledge Base timed out"}


def test_storage_failure_returns_safe_error(monkeypatch):
    monkeypatch.setattr(storage, "DATABASE", storage.DATABASE.parent)
    monkeypatch.setattr(
        qa,
        "search",
        AsyncMock(
            return_value=qa.SearchResult(hits=[], retrieval_ms=1, reranking_ms=2)
        ),
    )
    result = generation.GenerationResult(
        status="insufficient_evidence", answer="No evidence.", has_enough_evidence=False
    )
    monkeypatch.setattr(qa, "generate_answer", AsyncMock(return_value=result))
    response = asyncio.run(post_question("Fees?", httpx.ASGITransport(app=kb.app)))
    assert response.status_code == 503
    assert response.json() == {"detail": "Chat storage unavailable"}

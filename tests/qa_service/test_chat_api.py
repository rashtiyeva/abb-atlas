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
from qa_service import generation, query, storage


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
    assert body["query_preparation_ms"] == 0
    assert body["total_ms"] >= row["total_ms"] >= 0
    for name in ("retrieval_ms", "reranking_ms", "generation_ms"):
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
    monkeypatch.setattr(
        query,
        "query_model",
        lambda: SimpleNamespace(
            ainvoke=AsyncMock(
                return_value=query.QueryDecision(action="search_original", text=None)
            )
        ),
    )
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


@pytest.mark.parametrize(
    ("question", "follow_up", "standalone"),
    [
        ("What is Tam Visa?", "What is its fee?", "What is the fee for Tam Visa?"),
        ("Что такое Tam Visa?", "Какая у неё комиссия?", "Какая комиссия у Tam Visa?"),
        (
            "Tam Visa nədir?",
            "Onun komissiyası nə qədərdir?",
            "Tam Visa komissiyası nə qədərdir?",
        ),
    ],
)
def test_chat_routes_follow_up_and_topic_change(
    monkeypatch, question, follow_up, standalone
):
    queries = []

    def search_result(request):
        queries.append(json.loads(request.content)["question"])
        return httpx.Response(
            200, json={"hits": [], "retrieval_ms": 1, "reranking_ms": 2}
        )

    transport = httpx.MockTransport(search_result)
    planner = AsyncMock(
        side_effect=[
            query.QueryDecision(action="search_rewritten", text=standalone),
            query.QueryDecision(action="search_original", text="Do not use this."),
        ]
    )
    monkeypatch.setattr(query, "query_model", lambda: SimpleNamespace(ainvoke=planner))
    generator = AsyncMock(
        return_value=generation.GenerationResult(
            status="insufficient_evidence",
            answer="Terms are unavailable.",
            has_enough_evidence=False,
        )
    )
    monkeypatch.setattr(qa, "generate_answer", generator)

    first = asyncio.run(post_question(question, transport))
    assert first.status_code == 200
    planner.assert_not_awaited()
    session = {"conversation_id": first.json()["conversation_id"]}
    assert (
        asyncio.run(post_question(follow_up, transport, **session)).status_code == 200
    )
    assert (
        asyncio.run(
            post_question(
                "Which mortgage products does ABB offer?", transport, **session
            )
        ).status_code
        == 200
    )

    assert queries == [question, standalone, "Which mortgage products does ABB offer?"]
    assert generator.await_args_list[1].args[0] == follow_up
    assert generator.await_args_list[1].kwargs["search_question"] == standalone
    first_input = json.loads(planner.await_args_list[0].args[0][1].content)
    assert first_input["history"] == [
        {"question": question, "answer": "Terms are unavailable."}
    ]


def test_chat_persists_clarification_and_uses_it_for_next_turn(monkeypatch, database):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json={"hits": [], "retrieval_ms": 1, "reranking_ms": 2}
        )
    )
    generator = AsyncMock(
        return_value=generation.GenerationResult(
            status="answered",
            answer="ABB offers Tam Visa and Tam DigiCard.",
            has_enough_evidence=True,
        )
    )
    monkeypatch.setattr(qa, "generate_answer", generator)
    search = AsyncMock(wraps=qa.search)
    monkeypatch.setattr(qa, "search", search)
    planner = AsyncMock(
        side_effect=[
            query.QueryDecision(action="clarify", text="Which card do you mean?"),
            query.QueryDecision(
                action="search_rewritten", text="What are the Tam Visa annual fees?"
            ),
        ]
    )
    monkeypatch.setattr(query, "query_model", lambda: SimpleNamespace(ainvoke=planner))

    first = asyncio.run(post_question("Which cards are available?", transport))
    session = {"conversation_id": first.json()["conversation_id"]}
    second = asyncio.run(
        post_question("What are its annual fees?", transport, **session)
    )
    assert second.status_code == 200
    assert second.json()["status"] == "needs_clarification"
    assert second.json()["citations"] == []
    assert second.json()["has_enough_evidence"] is False
    assert (
        second.json()["retrieval_ms"]
        == second.json()["reranking_ms"]
        == second.json()["generation_ms"]
        == 0
    )
    search.assert_awaited_once()
    generator.assert_awaited_once()
    row = database.execute(
        "SELECT answer, status, retrieval_ms, generation_ms FROM interactions WHERE interaction_id = ?",
        (second.json()["answer_id"],),
    ).fetchone()
    assert tuple(row) == ("Which card do you mean?", "needs_clarification", None, None)

    third = asyncio.run(post_question("Tam Visa.", transport, **session))
    assert third.status_code == 200
    payload = json.loads(planner.await_args.args[0][1].content)
    assert payload["history"][-1]["answer"] == "Which card do you mean?"
    assert search.await_args.args[1] == "What are the Tam Visa annual fees?"


def test_recent_turns_excludes_failed_and_other_conversation_rows(database):
    database.executemany(
        """
        INSERT INTO interactions (
            interaction_id, conversation_id, received_at, question, answer, status,
            citations_json, total_ms
        ) VALUES (?, ?, ?, ?, ?, ?, '[]', 0)
        """,
        [
            ("1", "ours", "2026-01-01", "First", "First answer", "answered"),
            ("2", "other", "2026-01-02", "Other", "Other answer", "answered"),
            ("3", "ours", "2026-01-03", "Failed", None, "error"),
            ("4", "ours", "2026-01-04", "Weather", "Out of scope", "out_of_scope"),
            (
                "5",
                "ours",
                "2026-01-05",
                "Second",
                "Please clarify",
                "needs_clarification",
            ),
        ],
    )
    database.commit()
    assert storage.recent_turns("ours", 3) == [
        ("First", "First answer"),
        ("Second", "Please clarify"),
    ]
    assert storage.recent_turns("ours", 1) == [("Second", "Please clarify")]


def test_chat_latency_includes_save_and_reports_query_preparation(
    monkeypatch, database
):
    clock = iter([10, 10.01, 10.04, 10.05, 10.09, 10.12])
    monkeypatch.setattr(qa, "perf_counter", lambda: next(clock))
    monkeypatch.setattr(storage, "recent_turns", lambda *_: [("Question", "Answer")])
    monkeypatch.setattr(
        query,
        "prepare_query",
        AsyncMock(
            return_value=query.QueryDecision(action="search_original", text=None)
        ),
    )
    monkeypatch.setattr(
        qa,
        "search",
        AsyncMock(
            return_value=qa.SearchResult(hits=[], retrieval_ms=1, reranking_ms=2)
        ),
    )
    monkeypatch.setattr(
        qa,
        "generate_answer",
        AsyncMock(
            return_value=generation.GenerationResult(
                status="insufficient_evidence",
                answer="No evidence.",
                has_enough_evidence=False,
            )
        ),
    )
    response = asyncio.run(
        post_question(
            "Fees?",
            httpx.ASGITransport(app=kb.app),
            conversation_id="17727839-6bb4-43a5-8f73-46ad90c67948",
        )
    )
    body = response.json()
    assert response.status_code == 200
    assert body["query_preparation_ms"] == 30
    assert body["generation_ms"] == 40
    assert body["total_ms"] == 120
    stored = database.execute("SELECT total_ms FROM interactions").fetchone()
    assert stored[0] == 90


def test_qa_warms_history_tokenizer_during_startup(monkeypatch):
    warmed = []
    monkeypatch.setattr(qa, "answer_generator", lambda: None)
    monkeypatch.setattr(query, "history_encoding", lambda: warmed.append(True))

    async def start():
        async with qa.lifespan(qa.app):
            assert warmed == [True]

    asyncio.run(start())

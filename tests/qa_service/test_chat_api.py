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
from openai import RateLimitError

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
            "What was the archived fee?",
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
            status=status, answer=answer, cited_source_ids=ids, web_lookup=None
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
    response = asyncio.run(
        post_question("What were the archived fees?", httpx.ASGITransport(app=kb.app))
    )
    assert response.status_code == 503
    assert response.json() == {"detail": "Chat storage unavailable"}


@pytest.mark.parametrize(
    ("question", "follow_up", "standalone"),
    [
        (
            "What is Tam Visa?",
            "What is its fee?",
            "What was the archived fee for Tam Visa?",
        ),
        (
            "Что такое Tam Visa?",
            "Какая у неё комиссия?",
            "Какая комиссия у Tam Visa в архиве?",
        ),
        (
            "Tam Visa nədir?",
            "Onun komissiyası nə qədərdir?",
            "Arxivdə Tam Visa komissiyası nə qədər idi?",
        ),
    ],
)
def test_chat_routes_follow_up_and_topic_change(
    monkeypatch, question, follow_up, standalone
):
    queries = []

    def search_result(request):
        if request.url.path == "/internal/web-search":
            return httpx.Response(200, json={"hits": []})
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
                action="search_rewritten",
                text="What were the archived Tam Visa annual fees?",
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
    assert search.await_args.args[1] == "What were the archived Tam Visa annual fees?"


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
            "What were the archived fees?",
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


def suggested_web_lookup(
    *, combine=False, current=False, phrase="public support contacts"
):
    return generation.WebLookup(
        entity="ABB Bank",
        query=phrase,
        requires_current_terms=current,
        include_indexed_evidence=combine,
    )


@pytest.mark.parametrize(
    ("web_count", "proposal", "expected_counts", "source"),
    [
        (3, None, (5, 0), "rag"),
        (4, suggested_web_lookup(current=True), (0, 3), "web"),
        (4, suggested_web_lookup(combine=True, current=True), (3, 2), "hybrid"),
        (1, suggested_web_lookup(combine=True, current=True), (4, 1), "hybrid"),
    ],
)
def test_chat_routes_and_limits_evidence(
    monkeypatch, database, web_count, proposal, expected_counts, source
):
    calls = []
    question = "Could you look up the public terms?"

    def lookup(request):
        action = request.url.path.rsplit("/", 1)[1]
        calls.append(action)
        kind = "web" if action == "web-search" else "rag"
        if kind == "web":
            assert (
                json.loads(request.content)["question"]
                == "ABB Bank public support contacts"
            )
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "chunk_id": f"{kind}-{index}",
                        "text": f"Evidence {kind} {index}",
                        "metadata": {
                            "url": f"https://abb-bank.az/{kind}/{index}",
                            "effective_from": "2000-01-01",
                            "effective_to": "ongoing",
                        },
                    }
                    for index in range(web_count if kind == "web" else 5)
                ],
                "retrieval_ms": 1,
                "reranking_ms": 2,
            },
        )

    async def answer(messages):
        data = json.loads(messages[1][1])
        if proposal and data["allow_web_lookup"]:
            assert len(data["sources"]) == 5
            return generation.GeneratedAnswer(
                status="insufficient_evidence",
                answer="No evidence.",
                cited_source_ids=[],
                web_lookup=proposal,
            )
        sources = data["sources"]
        counts = tuple(
            sum(item["source_type"] == kind for item in sources)
            for kind in ("rag", "web")
        )
        assert counts == expected_counts
        ids = [
            next(item["id"] for item in sources if item["source_type"] == kind)
            for kind, count in zip(("rag", "web"), counts, strict=True)
            if count
        ]
        return generation.GeneratedAnswer(
            status="answered",
            answer="Supported " + " ".join(f"[{item}]" for item in ids),
            cited_source_ids=ids,
            web_lookup=None,
        )

    model = AsyncMock(side_effect=answer)
    monkeypatch.setattr(
        generation, "answer_generator", lambda: SimpleNamespace(ainvoke=model)
    )
    response = asyncio.run(post_question(question, httpx.MockTransport(lookup)))
    assert response.status_code == 200
    body = response.json()
    assert "web_lookup" not in body
    assert body["answer_source"] == source
    assert body["web_search_status"] == ("completed" if proposal else None)
    assert len(body["citations"]) == sum(count > 0 for count in expected_counts)
    assert calls == (["search", "web-search"] if proposal else ["search"])
    row = database.execute(
        "SELECT answer_source, web_search_status FROM interactions"
    ).fetchone()
    assert tuple(row) == (source, body["web_search_status"])


@pytest.mark.parametrize(
    ("web_available", "cited_kind", "expected_source"),
    [(True, "web", "web"), (True, "rag", "rag"), (False, None, None)],
)
def test_chat_falls_back_once_after_rag_reports_insufficient(
    monkeypatch, web_available, cited_kind, expected_source
):
    calls = []

    def lookup(request):
        action = request.url.path.rsplit("/", 1)[1]
        calls.append(action)
        if action == "web-search" and not web_available:
            return httpx.Response(504)
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "chunk_id": action,
                        "text": action,
                        "metadata": {"url": f"https://abb-bank.az/{action}"},
                    }
                ],
                "retrieval_ms": 1,
                "reranking_ms": 2,
            },
        )

    async def answer(messages):
        data = json.loads(messages[1][1])
        if data["allow_web_lookup"]:
            return generation.GeneratedAnswer(
                status="insufficient_evidence",
                answer="No evidence.",
                cited_source_ids=[],
                web_lookup=suggested_web_lookup(combine=True),
            )
        picked = next(
            item for item in data["sources"] if item["source_type"] == cited_kind
        )
        return generation.GeneratedAnswer(
            status="answered",
            answer=f"Supported [{picked['id']}].",
            cited_source_ids=[picked["id"]],
            web_lookup=suggested_web_lookup(),
        )

    model = AsyncMock(side_effect=answer)
    monkeypatch.setattr(
        generation, "answer_generator", lambda: SimpleNamespace(ainvoke=model)
    )
    response = asyncio.run(
        post_question("How do I contact support?", httpx.MockTransport(lookup))
    )
    assert response.status_code == 200
    assert calls == ["search", "web-search"]
    assert response.json()["web_search_status"] == (
        "completed" if web_available else "timed_out"
    )
    assert response.json()["answer_source"] == expected_source
    assert response.json()["status"] == (
        "answered" if web_available else "insufficient_evidence"
    )
    assert model.await_count == (2 if web_available else 1)


def test_storage_adds_web_status_to_existing_database(database):
    database.execute("ALTER TABLE interactions DROP COLUMN web_search_status")
    database.execute(
        """
        INSERT INTO interactions (
            interaction_id, conversation_id, received_at, question, answer, status,
            citations_json, total_ms
        ) VALUES ('old', 'session', '2026-01-01', 'Question', 'Answer', 'answered', '[]', 0)
        """
    )
    database.commit()
    storage.initialize_database()
    storage.initialize_database()
    row = database.execute(
        "SELECT answer, web_search_status FROM interactions WHERE interaction_id = 'old'"
    ).fetchone()
    assert tuple(row) == ("Answer", None)


@pytest.mark.parametrize(
    ("question", "status", "proposal"),
    [
        (
            "What is the current US inflation rate?",
            "out_of_scope",
            suggested_web_lookup(),
        ),
        ("What is my current ABB account balance?", "insufficient_evidence", None),
        (
            "What is the Tam Visa fee for card 1234 5678 9012 3456?",
            "insufficient_evidence",
            suggested_web_lookup(),
        ),
        (
            "What is the Tam Visa fee?",
            "insufficient_evidence",
            suggested_web_lookup(phrase="fee for card 1234 5678 9012 3456"),
        ),
    ],
)
def test_chat_rejects_disallowed_web_proposals(monkeypatch, question, status, proposal):
    def lookup(request):
        assert request.url.path == "/internal/search"
        return httpx.Response(
            200, json={"hits": [], "retrieval_ms": 1, "reranking_ms": 2}
        )

    monkeypatch.setattr(
        qa,
        "generate_answer",
        AsyncMock(
            return_value=generation.GenerationResult(
                status=status,
                answer="No evidence.",
                has_enough_evidence=False,
                web_lookup=proposal,
            )
        ),
    )
    response = asyncio.run(post_question(question, httpx.MockTransport(lookup)))
    assert response.status_code == 200
    assert response.json()["web_search_status"] is None


@pytest.mark.parametrize(
    ("metadata", "expected_count"),
    [
        ({}, 0),
        ({"published_only": True}, 1),
        (
            {
                "published_only": True,
                "effective_from": "2000-01-01",
                "effective_to": "2001-01-01",
            },
            0,
        ),
        ({"effective_from": "2000-01-01", "effective_to": "2001-01-01"}, 0),
        ({"effective_from": "2100-01-01", "effective_to": "ongoing"}, 0),
        ({"effective_from": "2000-01-01", "effective_to": "ongoing"}, 1),
    ],
)
def test_current_tariff_waits_for_applicable_web_evidence(
    monkeypatch, metadata, expected_count
):
    def lookup(request):
        if request.url.path == "/internal/search":
            return httpx.Response(
                200, json={"hits": [], "retrieval_ms": 1, "reranking_ms": 2}
            )
        assert request.url.path == "/internal/web-search"
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "chunk_id": "tariff",
                        "text": "Annual fee: 25 AZN.",
                        "metadata": {"url": "https://abb-bank.az/tariff", **metadata},
                    }
                ]
            },
        )

    answer = AsyncMock(
        return_value=generation.GenerationResult(
            status="insufficient_evidence",
            answer="No confirmed current terms.",
            has_enough_evidence=False,
            web_lookup=suggested_web_lookup(current=True),
        )
    )
    monkeypatch.setattr(qa, "generate_answer", answer)
    response = asyncio.run(
        post_question("What is the Tam Visa fee today?", httpx.MockTransport(lookup))
    )
    assert response.status_code == 200
    assert answer.await_count == 1 + expected_count
    assert len(answer.await_args.args[1]) == expected_count


@pytest.mark.parametrize("web_status", [200, 504])
def test_partial_answer_keeps_archive_citation(monkeypatch, web_status):
    def lookup(request):
        web = request.url.path.endswith("web-search")
        if web and web_status != 200:
            return httpx.Response(web_status)
        hit = {
            "chunk_id": "new" if web else "old",
            "text": "Unrelated rate" if web else "Fee in 2024: 12 AZN",
            "metadata": {"url": "https://abb-bank.az/" + ("new" if web else "old")},
        }
        return httpx.Response(
            200, json={"hits": [hit], "retrieval_ms": 1, "reranking_ms": 2}
        )

    model = AsyncMock(
        side_effect=[
            generation.GeneratedAnswer(
                status="answered",
                answer="In 2024 it was 12 AZN [1]. Today's fee is unverified.",
                cited_source_ids=[1],
                web_lookup=suggested_web_lookup(combine=True),
            ),
            generation.GeneratedAnswer(
                status="insufficient_evidence",
                answer="Cannot verify.",
                cited_source_ids=[],
                web_lookup=None,
            ),
        ]
    )
    monkeypatch.setattr(
        generation, "answer_generator", lambda: SimpleNamespace(ainvoke=model)
    )
    response = asyncio.run(
        post_question("Compare ABB fees in 2024 and today", httpx.MockTransport(lookup))
    )
    assert response.status_code == 200
    body = response.json()
    assert body["answer_source"] == "rag"
    assert body["citations"][0]["chunk_id"] == "old"
    assert "12 AZN" in body["answer"]
    assert model.await_count == (2 if web_status == 200 else 1)


@pytest.mark.parametrize(
    "error", [generation.InvalidCitationError, generation.InvalidGenerationError]
)
def test_generation_errors_logged_without_content(monkeypatch, caplog, error):
    monkeypatch.setattr(
        qa, "generate_answer", AsyncMock(side_effect=error("private content"))
    )
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200, json={"hits": [], "retrieval_ms": 0, "reranking_ms": 0}
        )
    )
    response = asyncio.run(post_question("sensitive question", transport))
    assert response.status_code == 502
    assert error.__name__ in caplog.text
    assert "private content" not in caplog.text + response.text
    assert "sensitive question" not in caplog.text


@pytest.mark.parametrize(
    ("code", "kind", "status", "reason"),
    [
        (
            "credit_balance_exhausted",
            "insufficient_quota",
            503,
            "provider_quota_exhausted",
        ),
        ("insufficient_quota", None, 503, "provider_quota_exhausted"),
        ("rate_limit_exceeded", "requests", 429, "provider_rate_limited"),
    ],
)
def test_provider_limit_response(monkeypatch, caplog, code, kind, status, reason):
    error = RateLimitError(
        "sensitive provider detail",
        response=httpx.Response(
            429, request=httpx.Request("POST", "https://example.test")
        ),
        body={"code": code, "type": kind},
    )
    monkeypatch.setattr(qa, "generate_answer", AsyncMock(side_effect=error))
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200, json={"hits": [], "retrieval_ms": 0, "reranking_ms": 0}
        )
    )
    response = asyncio.run(post_question("internships", transport))
    assert response.status_code == status
    assert response.json() == {"detail": reason}
    assert reason in caplog.text
    assert "sensitive provider detail" not in caplog.text


def test_stream_reports_stages_then_saves_one_cited_answer(database, monkeypatch):
    async def check():
        transport = httpx.MockTransport(
            lambda _: httpx.Response(
                200, json={"hits": [], "retrieval_ms": 1, "reranking_ms": 2}
            )
        )
        generated = generation.GenerationResult(
            answer="No verified rate is available.",
            has_enough_evidence=False,
            status="insufficient_evidence",
            web_lookup=generation.WebLookup(
                entity="ABB Bank",
                query="Tam Visa current fee",
                requires_current_terms=True,
                include_indexed_evidence=False,
            ),
        )
        citation = generation.Citation(
            id=1, chunk_id="fee", url="https://abb-bank.az/tam-visa", source_type="web"
        )
        final = generation.GenerationResult(
            answer="Published terms are available [1].",
            has_enough_evidence=True,
            status="answered",
            citations=[citation],
        )
        generate = AsyncMock(side_effect=[generated, final])
        monkeypatch.setattr(qa, "generate_answer", generate)
        hit = {
            "chunk_id": "fee",
            "text": "Published terms",
            "metadata": {
                "source_type": "web",
                "url": citation.url,
                "published_only": True,
            },
        }
        monkeypatch.setattr(
            qa, "fetch_web", AsyncMock(return_value=([hit], "completed", 20))
        )
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://kb") as source,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=qa.app), base_url="http://qa"
            ) as client,
        ):
            monkeypatch.setattr(qa.app.state, "knowledge_base", source, raising=False)
            response = await client.post(
                "/api/chat/stream", json={"question": "Tam Visa fee today?"}
            )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = read_stream(response)
        assert events[:-1] == [
            ("progress", {"stage": stage})
            for stage in ("received", "archive", "draft", "web", "verify")
        ]
        event, payload = events[-1]
        assert event == "answer"
        assert payload["answer_source"] == "web"
        assert payload["citations"][0]["url"] == citation.url
        assert "web_lookup" not in payload
        assert generate.await_count == 2

    asyncio.run(check())
    assert database.execute("SELECT COUNT(*) FROM interactions").fetchone()[0] == 1


def read_stream(response):
    response_text = response.text.replace("\r\n", "\n")
    events = []
    for frame in response_text.strip().split("\n\n"):
        event = next(
            (line[7:] for line in frame.splitlines() if line.startswith("event: ")),
            None,
        )
        if event:
            events.append(
                (
                    event,
                    json.loads(
                        next(
                            line[6:]
                            for line in frame.splitlines()
                            if line.startswith("data: ")
                        )
                    ),
                )
            )
    return events


def test_stream_answers_greeting_without_search_or_generation(database, monkeypatch):
    search = AsyncMock(side_effect=AssertionError("Unexpected archive search"))
    generate = AsyncMock(side_effect=AssertionError("Unexpected generation"))
    monkeypatch.setattr(qa, "search", search)
    monkeypatch.setattr(qa, "generate_answer", generate)

    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=qa.app), base_url="http://qa"
        ) as client:
            response = await client.post("/api/chat/stream", json={"question": "hi"})

        assert response.status_code == 200
        progress, answer = read_stream(response)
        assert progress == ("progress", {"stage": "received"})
        event, payload = answer
        assert event == "answer"
        assert payload["status"] == "needs_clarification"
        assert payload["answer"] == (
            "Hello! I'm ABB Atlas. I can answer questions about ABB Bank. How can I help?"
        )
        assert payload["citations"] == []
        assert payload["answer_source"] is None

    asyncio.run(check())
    search.assert_not_awaited()
    generate.assert_not_awaited()
    assert database.execute("SELECT question FROM interactions").fetchone()[0] == "hi"


def test_stream_error_is_terminal_and_validation_remains_http(monkeypatch):
    async def check():
        monkeypatch.setattr(
            qa,
            "run_chat",
            AsyncMock(side_effect=qa.HTTPException(504, "private upstream detail")),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=qa.app), base_url="http://qa"
        ) as client:
            invalid = await client.post("/api/chat/stream", json={"question": " "})
            assert invalid.status_code == 422
            response = await client.post(
                "/api/chat/stream", json={"question": "ABB question"}
            )
            assert read_stream(response) == [
                ("progress", {"stage": "received"}),
                ("error", {"status": 504, "code": None}),
            ]
            assert "private" not in response.text

    asyncio.run(check())

import asyncio
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from qa_service import analytics, storage
from qa_service.api import app

NOW = datetime(2025, 3, 10, 12, tzinfo=UTC)


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATABASE", tmp_path / "qa.sqlite3")
    storage.initialize_database()
    with closing(sqlite3.connect(storage.DATABASE)) as connection:
        yield connection


def insert(connection, rows):
    with connection:
        connection.executemany(
            """
            INSERT INTO interactions (
                interaction_id, conversation_id, received_at, question, answer,
                status, answer_source, citations_json, total_ms
            ) VALUES (?, 'chat', ?, 'private question', 'private answer', ?, ?, '[]', ?)
            """,
            [
                (str(index), stamp.isoformat(), status, route, ms)
                for index, (stamp, status, route, ms) in enumerate(rows)
            ],
        )


def test_analytics_counts_saved_requests_and_sources(database):
    midnight = NOW.replace(hour=0)
    insert(
        database,
        [
            (midnight - timedelta(microseconds=1), "answered", "web", 40),
            (midnight, "answered", "rag", 100),
            (midnight, "answered", "hybrid", 300),
            (midnight, "insufficient_evidence", None, 500),
            (midnight, "error", None, 10000),
            (NOW + timedelta(seconds=1), "answered", "rag", 20),
        ],
    )

    today = analytics.summarize("today", NOW)
    assert today["total_requests"] == 4
    assert today["successful_requests"] == 3
    assert today["routes"] == {"rag": 1, "web": 0, "hybrid": 1}
    assert today["average_latency_ms"] == 300
    assert today["series"][0]["p50_ms"] == 300
    assert today["series"][0]["p95_ms"] == 500
    assert today["series"][1]["p50_ms"] is None
    week = analytics.summarize("7d", NOW)
    assert week["total_requests"] == 5
    assert len(week["series"]) == 7
    assert week["routes"]["web"] == 1


def test_all_time_uses_months_for_longer_history(database):
    insert(database, [(NOW - timedelta(days=70), "answered", "rag", 80)])
    result = analytics.summarize("all", NOW)
    assert result["bucket"] == "month"
    assert result["series"][0]["rag"] == 1
    assert result["series"][-1]["p95_ms"] is None


def test_analytics_http_empty_invalid_and_unavailable(database, monkeypatch):
    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://qa"
        ) as client:
            response = await client.get("/api/analytics", params={"period": "all"})
            assert response.status_code == 200
            assert response.json()["series"] == []
            assert response.json()["average_latency_ms"] is None
            assert (await client.get("/api/analytics?period=bad")).status_code == 422
            monkeypatch.setattr(storage, "DATABASE", storage.DATABASE / "missing")
            assert (await client.get("/api/analytics")).status_code == 503

    asyncio.run(check())

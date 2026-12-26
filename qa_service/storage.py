import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from qa_service.generation import GenerationResult

DATABASE = Path(__file__).resolve().parents[1] / "data" / "qa.sqlite3"


def initialize_database() -> None:
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS interactions (
                interaction_id TEXT PRIMARY KEY NOT NULL,
                conversation_id TEXT NOT NULL,
                received_at TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT,
                status TEXT NOT NULL,
                answer_source TEXT,
                citations_json TEXT NOT NULL,
                web_search_status TEXT,
                retrieval_ms INTEGER,
                reranking_ms INTEGER,
                generation_ms INTEGER,
                total_ms INTEGER NOT NULL
            )
            """
        )
        columns = {
            column[1]
            for column in connection.execute("PRAGMA table_info(interactions)")
        }
        if "web_search_status" not in columns:
            connection.execute(
                "ALTER TABLE interactions ADD COLUMN web_search_status TEXT"
            )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS interactions_conversation_received
            ON interactions (conversation_id, received_at DESC)
            """
        )


def recent_turns(conversation_id: str, limit: int) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(DATABASE)) as connection:
        rows = connection.execute(
            """
            SELECT question, answer
            FROM interactions
            WHERE conversation_id = ?
              AND status IN ('answered', 'insufficient_evidence', 'needs_clarification')
              AND answer IS NOT NULL AND trim(answer) <> ''
            ORDER BY received_at DESC, rowid DESC
            LIMIT ?
            """,
            (conversation_id, limit),
        ).fetchall()
    return rows[::-1]


def save_interaction(
    *,
    interaction_id: str,
    conversation_id: str,
    received_at: datetime,
    question: str,
    result: GenerationResult | None,
    retrieval_ms: int | None,
    reranking_ms: int | None,
    generation_ms: int | None,
    total_ms: int,
    web_search_status: str | None = None,
) -> None:
    citations = [item.model_dump() for item in result.citations] if result else []
    with closing(sqlite3.connect(DATABASE)) as connection, connection:
        connection.execute(
            """
            INSERT INTO interactions (
                interaction_id, conversation_id, received_at, question, answer,
                status, answer_source, citations_json,
                retrieval_ms, reranking_ms, generation_ms, total_ms, web_search_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                interaction_id,
                conversation_id,
                received_at.isoformat(),
                question,
                result.answer if result else None,
                result.status if result else "error",
                result.cited_source_route if result else None,
                json.dumps(citations, ensure_ascii=False),
                retrieval_ms,
                reranking_ms,
                generation_ms,
                total_ms,
                web_search_status,
            ),
        )


def analytics_rows(
    start: datetime | None, end: datetime
) -> list[tuple[str, str, str | None, int]]:
    with closing(sqlite3.connect(DATABASE)) as connection:
        return connection.execute(
            """
            SELECT received_at, status, answer_source, total_ms
            FROM interactions
            WHERE received_at >= ? AND received_at <= ?
            ORDER BY received_at
            """,
            (start.isoformat() if start else "", end.isoformat()),
        ).fetchall()

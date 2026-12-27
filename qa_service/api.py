import asyncio
import logging
import os
import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from langchain_openai.chat_models.base import OpenAIRefusalError
from openai import APIError, APITimeoutError, RateLimitError
from pydantic import BaseModel, ConfigDict, Field

from qa_service import analytics, evidence, query, storage
from qa_service.generation import (
    DEFAULT_MODEL,
    GenerationResult,
    InvalidGenerationError,
    answer_generator,
    generate_answer,
)

logger = logging.getLogger("uvicorn.error")


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: UUID | None = None
    dataset_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{24}$")


class SearchHit(BaseModel):
    chunk_id: str
    text: str
    metadata: dict


class SearchResult(BaseModel):
    hits: list[SearchHit]
    retrieval_ms: int
    reranking_ms: int


class WebSearchResult(BaseModel):
    hits: list[SearchHit]


class ChatResponse(GenerationResult):
    answer_id: str
    conversation_id: str
    query_preparation_ms: int
    retrieval_ms: int
    reranking_ms: int
    generation_ms: int
    total_ms: int
    answer_source: Literal["rag", "web", "hybrid"] | None
    web_search_status: (
        Literal["completed", "incomplete", "timed_out", "unavailable"] | None
    )
    web_search_ms: int


@asynccontextmanager
async def lifespan(app: FastAPI):
    answer_generator()
    await asyncio.to_thread(storage.initialize_database)
    await asyncio.to_thread(query.history_encoding)
    url = os.getenv("KNOWLEDGE_BASE_URL", "http://127.0.0.1:8001")
    async with httpx.AsyncClient(base_url=url, timeout=30) as client:
        app.state.knowledge_base = client
        yield


app = FastAPI(title="ABB Atlas QA", lifespan=lifespan)
FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


class FrontendFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/ui", FrontendFiles(directory=FRONTEND), name="ui")


@app.get("/", include_in_schema=False)
def chat_page():
    return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/analytics")
def analytics_report(period: analytics.Period = "7d"):
    try:
        return analytics.summarize(period)
    except sqlite3.Error as error:
        logger.error("Could not read analytics: %s", type(error).__name__)
        raise HTTPException(503, "Analytics unavailable") from error


class IndexedDataset(BaseModel):
    name: str
    fingerprint: str = Field(pattern=r"^[a-f0-9]{24}$")
    chunk_count: int = Field(gt=0)


@app.get("/api/dataset")
async def active_dataset(request: Request) -> IndexedDataset:
    try:
        response = await request.app.state.knowledge_base.get("/internal/dataset")
        response.raise_for_status()
        return IndexedDataset.model_validate_json(response.content)
    except (httpx.HTTPError, ValueError) as error:
        raise HTTPException(503, "Dataset status unavailable") from error


@app.post("/api/dataset", status_code=202)
async def upload_dataset(request: Request):
    if request.headers.get("content-type") != "application/x-ndjson":
        raise HTTPException(415, "Expected JSONL")

    async def limited_body():
        size = 0
        async for block in request.stream():
            size += len(block)
            if size > 32 * 1024 * 1024:
                raise HTTPException(413, "Dataset exceeds 32 MB")
            yield block

    try:
        response = await request.app.state.knowledge_base.post(
            "/internal/dataset", content=limited_body()
        )
        if response.status_code in (409, 413):
            raise HTTPException(response.status_code, "Cannot start indexing")
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise HTTPException(503, "Indexing unavailable") from error


@app.get("/api/dataset/{fingerprint}")
async def dataset_status(fingerprint: str, request: Request):
    if len(fingerprint) != 24 or any(c not in "0123456789abcdef" for c in fingerprint):
        raise HTTPException(422, "Invalid dataset ID")
    try:
        response = await request.app.state.knowledge_base.get(
            f"/internal/dataset/{fingerprint}"
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise HTTPException(503, "Dataset status unavailable") from error


async def search(
    client: httpx.AsyncClient,
    question: str,
    request_id: str,
    dataset_id: str | None = None,
) -> SearchResult:
    try:
        response = await client.post(
            "/internal/search",
            json={
                "question": question,
                **({"dataset_id": dataset_id} if dataset_id else {}),
            },
            headers={"X-Request-ID": request_id},
        )
        response.raise_for_status()
        return SearchResult.model_validate_json(response.content)
    except httpx.TimeoutException as error:
        raise HTTPException(504, "Knowledge Base timed out") from error
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 409:
            raise HTTPException(409, "Reconnect the saved dataset") from error
        status = 504 if error.response.status_code == 504 else 502
        raise HTTPException(status, "Knowledge Base search failed") from error
    except httpx.RequestError as error:
        raise HTTPException(503, "Knowledge Base unavailable") from error
    except ValueError as error:
        raise HTTPException(502, "Invalid Knowledge Base response") from error


async def fetch_web(
    client: httpx.AsyncClient, lookup: str, request_id: str
) -> tuple[
    list[dict], Literal["completed", "incomplete", "timed_out", "unavailable"], int
]:
    started = perf_counter()
    hits = []
    status = "completed"
    try:
        response = await client.post(
            "/internal/web-search",
            json={"question": lookup},
            headers={"X-Request-ID": request_id},
        )
        response.raise_for_status()
        for hit in WebSearchResult.model_validate_json(response.content).hits:
            hit.metadata["source_type"] = "web"
            hits.append(hit.model_dump())
    except httpx.TimeoutException:
        status = "timed_out"
    except httpx.HTTPStatusError as error:
        status = {502: "incomplete", 504: "timed_out"}.get(
            error.response.status_code, "unavailable"
        )
    except (httpx.RequestError, ValueError):
        status = "unavailable"
    if status != "completed":
        logger.warning("Web search status=%s request_id=%s", status, request_id)
    return hits, status, round((perf_counter() - started) * 1000)


@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request) -> ChatResponse:
    return await run_chat(body, request)


async def run_chat(
    body: ChatRequest,
    request: Request,
    progress: Callable[[str], None] | None = None,
) -> ChatResponse:
    def emit(stage: str) -> None:
        if progress is not None:
            progress(stage)

    started = perf_counter()
    received_at = datetime.now(UTC)
    answer_id = str(uuid4())
    conversation_id = str(body.conversation_id or uuid4())
    results = None
    result = None
    generation_started = None
    stage = "history"
    query_preparation_ms = 0
    web_search_status = None
    web_search_ms = 0
    generation_web_wait_ms = 0
    try:
        turns = []
        if body.conversation_id is not None:
            try:
                turns = await asyncio.to_thread(
                    storage.recent_turns, conversation_id, query.HISTORY_PAIRS
                )
            except sqlite3.Error as error:
                raise HTTPException(503, "Chat storage unavailable") from error
        stage = "query"
        if turns:
            emit("context")
        query_started = perf_counter() if turns else None
        decision = await query.prepare_query(body.question, turns)
        if query_started is not None:
            query_preparation_ms = round((perf_counter() - query_started) * 1000)
        logger.info(
            "Query request_id=%s action=%s duration_ms=%d",
            answer_id,
            decision.action,
            query_preparation_ms,
        )
        stage = "retrieval"
        if decision.action == "clarify":
            result = GenerationResult(
                status="needs_clarification",
                has_enough_evidence=False,
                answer=decision.text,
            )
        else:
            search_question = (
                decision.text if decision.action == "search_rewritten" else None
            )
            client = request.app.state.knowledge_base
            emit("archive")
            results = await search(
                client, search_question or body.question, answer_id, body.dataset_id
            )
            rag_hits = [hit.model_dump() for hit in results.hits]
            stage = "generation"
            emit("draft")
            generation_started = perf_counter()
            result = await generate_answer(
                body.question,
                evidence.select_evidence(rag_hits, []),
                search_question=search_question,
                allow_web_lookup=body.dataset_id is None,
            )
            proposal = result.web_lookup
            lookup = (
                evidence.public_web_query(
                    body.question, proposal.entity, proposal.query
                )
                if proposal and result.status in {"answered", "insufficient_evidence"}
                else None
            )
            if lookup and proposal:
                emit("web")
                web_hits, web_search_status, web_search_ms = await fetch_web(
                    client, lookup, answer_id
                )
                generation_web_wait_ms = web_search_ms
                if proposal.requires_current_terms:
                    web_hits = evidence.current_term_evidence(web_hits)
                logger.info(
                    "Web request_id=%s status=%s usable_hits=%d duration_ms=%d",
                    answer_id,
                    web_search_status,
                    len(web_hits),
                    web_search_ms,
                )
                if web_hits:
                    stage = "final_generation"
                    emit("verify")
                    partial = (
                        result
                        if proposal.include_indexed_evidence
                        and result.has_enough_evidence
                        else None
                    )
                    result = None
                    result = await generate_answer(
                        body.question,
                        evidence.select_evidence(
                            rag_hits if proposal.include_indexed_evidence else [],
                            web_hits,
                        ),
                        search_question=search_question,
                        allow_web_lookup=False,
                    )
                    if partial and result.status == "insufficient_evidence":
                        result = partial
    except asyncio.CancelledError:
        result = None
        raise
    except HTTPException as error:
        logger.warning(
            "Chat request_id=%s stage=%s http=%d", answer_id, stage, error.status_code
        )
        raise
    except APITimeoutError as error:
        logger.warning("Timeout request_id=%s stage=%s", answer_id, stage)
        detail = (
            "Query preparation timed out"
            if stage == "query"
            else "Generation timed out"
        )
        raise HTTPException(504, detail) from error
    except OpenAIRefusalError:
        logger.info("Model refused request_id=%s", answer_id)
        raise HTTPException(502, "The model declined to answer this request") from None
    except RateLimitError as error:
        exhausted = error.type == "insufficient_quota" or error.code in (
            "credit_balance_exhausted",
            "insufficient_quota",
        )
        reason = "provider_quota_exhausted" if exhausted else "provider_rate_limited"
        logger.warning(
            "Provider request_id=%s stage=%s reason=%s", answer_id, stage, reason
        )
        raise HTTPException(503 if exhausted else 429, reason) from error
    except APIError as error:
        logger.warning(
            "Provider request_id=%s stage=%s error=%s status=%s",
            answer_id,
            stage,
            type(error).__name__,
            getattr(error, "status_code", None),
        )
        raise HTTPException(502, "Model provider request failed") from error
    except InvalidGenerationError as error:
        logger.warning(
            "Generation request_id=%s stage=%s error=%s",
            answer_id,
            stage,
            type(error).__name__,
        )
        raise HTTPException(502, "Could not generate a verified answer") from error
    except ValueError as error:
        logger.warning(
            "Validation request_id=%s stage=%s error=%s",
            answer_id,
            stage,
            type(error).__name__,
        )
        detail = (
            "Could not prepare the search query"
            if stage == "query"
            else "Could not generate a verified answer"
        )
        raise HTTPException(502, detail) from error
    finally:
        finished = perf_counter()
        processing_ms = round((finished - started) * 1000)
        generation_ms = (
            max(
                0,
                round((finished - generation_started) * 1000) - generation_web_wait_ms,
            )
            if generation_started is not None
            else None
        )
        try:
            await asyncio.to_thread(
                storage.save_interaction,
                interaction_id=answer_id,
                conversation_id=conversation_id,
                received_at=received_at,
                question=body.question,
                result=result,
                retrieval_ms=results.retrieval_ms if results else None,
                reranking_ms=results.reranking_ms if results else None,
                generation_ms=generation_ms,
                total_ms=processing_ms,
                web_search_status=web_search_status,
            )
        except sqlite3.Error as error:
            logger.error("Could not save interaction request_id=%s", answer_id)
            if result is not None:
                raise HTTPException(503, "Chat storage unavailable") from error

    completed = perf_counter()
    total_ms = round((completed - started) * 1000)
    storage_ms = round((completed - finished) * 1000)
    logger.info(
        "Chat request_id=%s status=%s query_preparation_ms=%d storage_ms=%d total_ms=%d",
        answer_id,
        result.status,
        query_preparation_ms,
        storage_ms,
        total_ms,
    )
    logger.info(
        "Generation request_id=%s model=%s route=%s citations=%d duration_ms=%s",
        answer_id,
        os.getenv("OPENAI_GENERATION_MODEL") or DEFAULT_MODEL,
        result.cited_source_route,
        len(result.citations),
        generation_ms,
    )
    return ChatResponse(
        **result.model_dump(),
        answer_id=answer_id,
        conversation_id=conversation_id,
        query_preparation_ms=query_preparation_ms,
        retrieval_ms=results.retrieval_ms if results else 0,
        reranking_ms=results.reranking_ms if results else 0,
        generation_ms=generation_ms or 0,
        total_ms=total_ms,
        answer_source=result.cited_source_route,
        web_search_status=web_search_status,
        web_search_ms=web_search_ms,
    )


@app.post("/api/chat/stream", response_class=EventSourceResponse)
async def chat_stream(
    body: ChatRequest, request: Request
) -> AsyncIterator[ServerSentEvent]:
    events: asyncio.Queue[ServerSentEvent] = asyncio.Queue()

    def progress(stage: str) -> None:
        events.put_nowait(ServerSentEvent(event="progress", data={"stage": stage}))

    async def process() -> None:
        try:
            answer = await run_chat(body, request, progress)
            events.put_nowait(
                ServerSentEvent(event="answer", data=answer.model_dump(mode="json"))
            )
        except HTTPException as error:
            code = error.detail if error.detail == "provider_quota_exhausted" else None
            events.put_nowait(
                ServerSentEvent(
                    event="error", data={"status": error.status_code, "code": code}
                )
            )
        except Exception:
            logger.exception("Unexpected chat stream failure")
            events.put_nowait(ServerSentEvent(event="error", data={"status": 500}))

    task = asyncio.create_task(process())
    try:
        yield ServerSentEvent(event="progress", data={"stage": "received"})
        while True:
            event = await events.get()
            yield event
            if event.event in {"answer", "error"}:
                break
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

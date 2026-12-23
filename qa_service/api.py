import asyncio
import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from time import perf_counter
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from langchain_openai.chat_models.base import OpenAIRefusalError
from openai import APIError, APITimeoutError
from pydantic import BaseModel, ConfigDict, Field

from qa_service import storage
from qa_service.generation import GenerationResult, answer_generator, generate_answer

logger = logging.getLogger("uvicorn.error")


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: UUID | None = None


class SearchHit(BaseModel):
    chunk_id: str
    text: str
    metadata: dict


class SearchResult(BaseModel):
    hits: list[SearchHit]
    retrieval_ms: int
    reranking_ms: int


class ChatResponse(GenerationResult):
    answer_id: str
    conversation_id: str
    retrieval_ms: int
    reranking_ms: int
    generation_ms: int
    total_ms: int


@asynccontextmanager
async def lifespan(app: FastAPI):
    answer_generator()
    await asyncio.to_thread(storage.initialize_database)
    url = os.getenv("KNOWLEDGE_BASE_URL", "http://127.0.0.1:8001")
    async with httpx.AsyncClient(base_url=url, timeout=30) as client:
        app.state.knowledge_base = client
        yield


app = FastAPI(title="ABB Atlas QA", lifespan=lifespan)


async def search(
    client: httpx.AsyncClient, question: str, request_id: str
) -> SearchResult:
    try:
        response = await client.post(
            "/internal/search",
            json={"question": question},
            headers={"X-Request-ID": request_id},
        )
        response.raise_for_status()
        return SearchResult.model_validate_json(response.content)
    except httpx.TimeoutException as error:
        raise HTTPException(504, "Knowledge Base timed out") from error
    except httpx.HTTPStatusError as error:
        status = 504 if error.response.status_code == 504 else 502
        raise HTTPException(status, "Knowledge Base search failed") from error
    except httpx.RequestError as error:
        raise HTTPException(503, "Knowledge Base unavailable") from error
    except ValueError as error:
        raise HTTPException(502, "Invalid Knowledge Base response") from error


@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request) -> ChatResponse:
    started = perf_counter()
    received_at = datetime.now(UTC)
    answer_id = str(uuid4())
    conversation_id = str(body.conversation_id or uuid4())
    results = None
    result = None
    generation_started = None
    try:
        results = await search(
            request.app.state.knowledge_base, body.question, answer_id
        )
        generation_started = perf_counter()
        result = await generate_answer(
            body.question, [hit.model_dump() for hit in results.hits]
        )
    except APITimeoutError as error:
        raise HTTPException(504, "Generation timed out") from error
    except OpenAIRefusalError:
        logger.info("Generation refused request_id=%s", answer_id)
        raise HTTPException(502, "The model declined to answer this request") from None
    except (APIError, ValueError) as error:
        raise HTTPException(502, "Could not generate a verified answer") from error
    finally:
        finished = perf_counter()
        total_ms = round((finished - started) * 1000)
        generation_ms = (
            round((finished - generation_started) * 1000)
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
                total_ms=total_ms,
            )
        except sqlite3.Error as error:
            logger.error("Could not save interaction request_id=%s", answer_id)
            if result is not None:
                raise HTTPException(503, "Chat storage unavailable") from error

    logger.info(
        "Chat request_id=%s status=%s total_ms=%d", answer_id, result.status, total_ms
    )
    return ChatResponse(
        **result.model_dump(),
        answer_id=answer_id,
        conversation_id=conversation_id,
        retrieval_ms=results.retrieval_ms,
        reranking_ms=results.reranking_ms,
        generation_ms=generation_ms,
        total_ms=total_ms,
    )

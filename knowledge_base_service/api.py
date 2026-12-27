import asyncio
import logging
import os
from contextlib import asynccontextmanager
from time import perf_counter

import httpx
from fastapi import FastAPI, HTTPException, Request
from openai import APITimeoutError, AsyncOpenAI, OpenAIError
from pydantic import BaseModel, ConfigDict, Field

from knowledge_base_service.datasets import UploadedIndex, start_index
from knowledge_base_service.rag.config import load_settings
from knowledge_base_service.rag.index import point_count, qdrant_client
from knowledge_base_service.rag.retrieval.dense import bge_model, encode, load_corpus
from knowledge_base_service.rag.retrieval.hybrid import DEFAULT_INPUT, HybridRetriever
from knowledge_base_service.rag.retrieval.rerank import (
    FINAL_LIMIT,
    RERANK_CANDIDATES,
    RETRIEVAL_DEPTH,
    load_model,
    rerank,
)
from knowledge_base_service.web_search.provider import (
    WebSearchIncompleteError,
    web_search,
)

logger = logging.getLogger("uvicorn.error")


class SearchRequest(BaseModel):
    dataset_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{24}$")
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_settings()
    collection, chunks = load_corpus(DEFAULT_INPUT)
    with qdrant_client() as client:
        if point_count(client, collection) != len(chunks):
            raise RuntimeError("Incomplete Qdrant collection for the current corpus")
        app.state.upload = UploadedIndex(client)
        app.state.retriever = HybridRetriever(client, collection, chunks)
        app.state.indexed_dataset = {
            "name": DEFAULT_INPUT.name,
            "fingerprint": collection.rsplit("_", 1)[-1],
            "chunk_count": len(chunks),
        }
        bge_model()
        load_model()
        logger.info("Knowledge Base ready with %d chunks", len(chunks))
        if os.getenv("OPENAI_API_KEY"):
            async with AsyncOpenAI(timeout=20, max_retries=1) as web_client:
                app.state.web_client = web_client
                yield
        else:
            app.state.web_client = None
            yield


app = FastAPI(title="ABB Atlas Knowledge Base", lifespan=lifespan)


@app.get("/internal/dataset")
def active_dataset(request: Request):
    return request.app.state.indexed_dataset


app.post("/internal/dataset", status_code=202)(start_index)


@app.get("/internal/dataset/{fingerprint}")
def dataset_status(fingerprint: str, request: Request):
    return {"status": request.app.state.upload.status(fingerprint)}


@app.post("/internal/search")
def search(body: SearchRequest, request: Request):
    question = body.question
    started = perf_counter()
    if body.dataset_id:
        ready = request.app.state.upload.ready
        if not ready or ready[0] != body.dataset_id:
            raise HTTPException(409, "Reconnect the saved dataset")
        retriever = ready[1]
    else:
        retriever = request.app.state.retriever
    vector = encode([question])[0]
    try:
        rankings = retriever.rankings(
            question, vector, RERANK_CANDIDATES, depth=RETRIEVAL_DEPTH
        )
    except httpx.TimeoutException as error:
        raise HTTPException(504, "Search timed out") from error
    except httpx.HTTPError as error:
        raise HTTPException(503, "Search index unavailable") from error

    ranked_at = perf_counter()
    hits = rerank(question, rankings["hybrid"], FINAL_LIMIT)
    retrieval_ms = round((ranked_at - started) * 1000)
    reranking_ms = round((perf_counter() - ranked_at) * 1000)
    logger.info(
        "Search request_id=%s hits=%d retrieval_ms=%d reranking_ms=%d",
        request.headers.get("X-Request-ID", "-"),
        len(hits),
        retrieval_ms,
        reranking_ms,
    )
    return {"hits": hits, "retrieval_ms": retrieval_ms, "reranking_ms": reranking_ms}


@app.post("/internal/web-search")
async def search_web(body: SearchRequest, request: Request):
    started = perf_counter()
    request_id = request.headers.get("X-Request-ID", "-")
    client = request.app.state.web_client
    if client is None:
        logger.warning("Web search disabled request_id=%s", request_id)
        raise HTTPException(503, "Web search unavailable")
    try:
        async with asyncio.timeout(25):
            hits = await web_search(body.question, client)
        logger.info(
            "Web search request_id=%s hits=%d duration_ms=%d",
            request_id,
            len(hits),
            round((perf_counter() - started) * 1000),
        )
        return {"hits": hits}
    except (APITimeoutError, TimeoutError) as error:
        logger.warning("Web timeout request_id=%s", request_id)
        raise HTTPException(504, "Web search timed out") from error
    except WebSearchIncompleteError as error:
        logger.warning(
            "Web failure request_id=%s error=%s", request_id, type(error).__name__
        )
        raise HTTPException(502, "Web search did not complete") from error
    except OpenAIError as error:
        logger.warning(
            "Web failure request_id=%s error=%s", request_id, type(error).__name__
        )
        raise HTTPException(503, "Web search unavailable") from error

import logging
from contextlib import asynccontextmanager
from time import perf_counter

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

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

logger = logging.getLogger("uvicorn.error")


class SearchRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_settings()
    collection, chunks = load_corpus(DEFAULT_INPUT)
    with qdrant_client() as client:
        if point_count(client, collection) != len(chunks):
            raise RuntimeError("Incomplete Qdrant collection for the current corpus")
        app.state.retriever = HybridRetriever(client, collection, chunks)
        bge_model()
        load_model()
        logger.info("Knowledge Base ready with %d chunks", len(chunks))
        yield


app = FastAPI(title="ABB Atlas Knowledge Base", lifespan=lifespan)


@app.post("/internal/search")
def search(body: SearchRequest, request: Request):
    question = body.question
    started = perf_counter()
    vector = encode([question])[0]
    try:
        rankings = request.app.state.retriever.rankings(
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

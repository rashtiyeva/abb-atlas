import asyncio
import logging
from hashlib import sha256

import httpx
from fastapi import BackgroundTasks, HTTPException, Request
from pydantic import HttpUrl

from knowledge_base_service.rag.index import write_vectors
from knowledge_base_service.rag.retrieval.dense import DIMENSIONS, encode, load_corpus
from knowledge_base_service.rag.retrieval.hybrid import HybridRetriever
from knowledge_base_service.rag.retrieval.lexical import tokenize

logger = logging.getLogger("uvicorn.error")


def parse_upload(raw: bytearray):
    collection, chunks = load_corpus(bytes(raw))
    for chunk in chunks:
        metadata = chunk["metadata"]
        HttpUrl(metadata["url"])
        if metadata.get("source_type") == "web" or not tokenize(chunk["text"]):
            raise ValueError("Expected indexed text")
        for field in ("title", "captured_at", "content_type", "document_url"):
            if metadata.get(field) is not None and not isinstance(metadata[field], str):
                raise ValueError("Invalid metadata")
        if metadata.get("page_number") is not None and not isinstance(
            metadata["page_number"], int
        ):
            raise ValueError("Invalid page number")
    return collection, chunks


class UploadedIndex:
    def __init__(self, client):
        self.client = client
        self.pending = None
        self.ready = None
        self.failed = None

    def status(self, fingerprint):
        if self.ready and self.ready[0] == fingerprint:
            return "ready"
        if self.pending == fingerprint:
            return "indexing"
        if self.failed == fingerprint:
            return "failed"
        return "missing"

    def build(self, fingerprint, raw):
        try:
            collection, chunks = parse_upload(raw)
            write_vectors(
                self.client, collection, chunks, encode, DIMENSIONS, batch_size=8
            )
            self.ready = (fingerprint, HybridRetriever(self.client, collection, chunks))
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RecursionError,
            RuntimeError,
            OSError,
            httpx.HTTPError,
        ) as error:
            logger.error("Dataset indexing failed: %s", type(error).__name__)
            self.failed = fingerprint
        finally:
            self.pending = None


async def start_index(request: Request, tasks: BackgroundTasks):
    index = request.app.state.upload
    raw = bytearray()
    async for block in request.stream():
        if len(raw) + len(block) > 32 * 1024 * 1024:
            raise HTTPException(413, "Dataset exceeds 32 MB")
        raw.extend(block)
    fingerprint = (await asyncio.to_thread(sha256, raw)).hexdigest()[:24]
    status = index.status(fingerprint)
    if fingerprint == request.app.state.indexed_dataset["fingerprint"]:
        raise HTTPException(409, "Use the ABB dataset")
    if status not in {"ready", "indexing"}:
        if index.pending:
            raise HTTPException(409, "Another dataset is indexing")
        index.pending = fingerprint
        tasks.add_task(index.build, fingerprint, raw)
        status = "indexing"
    return {"fingerprint": fingerprint, "status": status}

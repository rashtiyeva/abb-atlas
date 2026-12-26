import asyncio
from unittest.mock import patch

import httpx

from knowledge_base_service.api import app as knowledge_base
from qa_service.api import app


def test_dataset_metadata_from_running_knowledge_base():
    dataset = {
        "name": "chunks.jsonl",
        "fingerprint": "0123456789abcdef01234567",
        "chunk_count": 42,
    }

    async def check():
        with patch.object(
            knowledge_base.state, "indexed_dataset", dataset, create=True
        ):
            async with (
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=knowledge_base),
                    base_url="http://knowledge-base",
                ) as source,
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://qa"
                ) as client,
            ):
                with patch.object(app.state, "knowledge_base", source, create=True):
                    response = await client.get("/api/dataset")
                assert response.status_code == 200
                assert response.json() == dataset

    asyncio.run(check())


def test_dataset_metadata_unavailable_when_knowledge_base_fails():
    async def check():
        async with (
            httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _: httpx.Response(503)),
                base_url="http://knowledge-base",
            ) as source,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://qa"
            ) as client,
        ):
            with patch.object(app.state, "knowledge_base", source, create=True):
                response = await client.get("/api/dataset")
            assert response.status_code == 503

    asyncio.run(check())

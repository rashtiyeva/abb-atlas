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


def test_upload_and_search_through_both_services(monkeypatch):
    from knowledge_base_service import api, datasets
    from qa_service.api import search

    raw = b'{"chunk_id":"01488877-b15a-4ccd-b37f-e2bf95cd7d59","text":"ABB internship","metadata":{"url":"https://abb-bank.az/jobs"}}'
    headers = {"Content-Type": "application/x-ndjson"}
    upload = datasets.UploadedIndex(None)
    monkeypatch.setattr(
        knowledge_base.state,
        "indexed_dataset",
        {"fingerprint": "0" * 24},
        raising=False,
    )
    monkeypatch.setattr(knowledge_base.state, "upload", upload, raising=False)
    monkeypatch.setattr(api, "encode", lambda texts: [[1]])
    monkeypatch.setattr(api, "rerank", lambda question, hits, limit: hits)
    with (
        patch.object(datasets, "write_vectors") as write,
        patch("knowledge_base_service.rag.retrieval.hybrid.dense_search") as dense,
    ):

        async def check():
            async with (
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=knowledge_base),
                    base_url="http://kb",
                ) as source,
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://qa"
                ) as browser,
            ):
                monkeypatch.setattr(app.state, "knowledge_base", source, raising=False)

                async def submit(data):
                    return await browser.post(
                        "/api/dataset", content=data, headers=headers
                    )

                upload.pending = "busy"
                assert (await submit(raw)).status_code == 409
                upload.pending = None
                response = await submit(raw)
                assert response.status_code == 202
                key = response.json()["fingerprint"]
                assert (await browser.get("/api/dataset/" + key)).json()[
                    "status"
                ] == "ready"
                assert (await submit(raw)).json()["status"] == "ready"
                write.assert_called_once()
                collection, chunks = write.call_args.args[1:3]
                assert collection == "abb_chunks_bgem3_int8_" + key
                dense.return_value = chunks
                result = await search(source, "internship", "test", key)
                assert result.hits[0].text == "ABB internship"
                assert dense.call_args.args[1] == collection
                for invalid in (
                    b"{}",
                    raw + b"\n" + raw,
                    raw.replace(b"https:", b"javascript:"),
                ):
                    failed = (await submit(invalid)).json()["fingerprint"]
                    assert (await browser.get("/api/dataset/" + failed)).json()[
                        "status"
                    ] == "failed"
                write.side_effect = httpx.ConnectError("offline")
                await submit(raw.replace(b"internship", b"jobs"))
                assert upload.status(key) == "ready"
                missing = await source.post(
                    "/internal/search", json={"question": "ABB", "dataset_id": failed}
                )
                assert missing.status_code == 409

        asyncio.run(check())

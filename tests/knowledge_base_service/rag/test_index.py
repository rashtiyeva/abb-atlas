import json
from uuid import uuid4

import httpx

from knowledge_base_service.rag.embeddings import DIMENSIONS
from knowledge_base_service.rag.index import index_chunks, load_chunks


def test_index_resumes_and_preserves_chunk_payload(tmp_path):
    chunks = [
        {"chunk_id": str(uuid4()), "text": text, "metadata": {"language": "en"}}
        for text in ("Card", "Deposit")
    ]
    corpus = tmp_path / "chunks.jsonl"
    corpus.write_text("\n".join(map(json.dumps, chunks)), encoding="utf8")
    collection, loaded = load_chunks(corpus)
    assert loaded == chunks
    embedded = []
    points = {chunks[0]["chunk_id"]: chunks[0]}

    def openai_handler(request):
        body = json.loads(request.content)
        embedded.extend(body["input"])
        return httpx.Response(
            200, json={"data": [{"index": 0, "embedding": [0.1] * DIMENSIONS}]}
        )

    def qdrant_handler(request):
        path = request.url.path
        if path.endswith("/count"):
            return httpx.Response(200, json={"result": {"count": len(points)}})
        if request.method == "GET":
            vectors = {"size": DIMENSIONS, "distance": "Cosine"}
            return httpx.Response(
                200, json={"result": {"config": {"params": {"vectors": vectors}}}}
            )
        body = json.loads(request.content)
        if request.method == "POST":
            return httpx.Response(
                200,
                json={"result": [{"id": key} for key in body["ids"] if key in points]},
            )
        for point in body["points"]:
            points[point["id"]] = point["payload"]
        return httpx.Response(200, json={"status": "ok"})

    with (
        httpx.Client(
            transport=httpx.MockTransport(openai_handler),
            base_url="https://openai.test",
        ) as ai,
        httpx.Client(
            transport=httpx.MockTransport(qdrant_handler), base_url="http://qdrant.test"
        ) as db,
    ):
        assert index_chunks(ai, db, collection, chunks) == 2
        assert index_chunks(ai, db, collection, chunks) == 2
    assert list(points.values()) == chunks
    assert embedded == ["Deposit"]

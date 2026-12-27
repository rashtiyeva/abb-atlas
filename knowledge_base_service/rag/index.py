import argparse
import json
import os
from hashlib import sha256
from itertools import batched
from pathlib import Path
from uuid import UUID

import httpx

from knowledge_base_service.rag.config import load_settings
from knowledge_base_service.rag.embeddings import DIMENSIONS, embed, openai_client
from knowledge_base_service.scraper.config import ScraperConfig

BATCH_SIZE = 64


def qdrant_client() -> httpx.Client:
    key = os.environ.get("QDRANT_API_KEY")
    return httpx.Client(
        base_url=os.environ.get("QDRANT_URL", "http://localhost:6333"),
        headers={"api-key": key} if key else None,
        timeout=60,
    )


def load_chunks(path: Path | bytes) -> tuple[str, list[dict]]:
    raw = path if isinstance(path, bytes) else path.read_bytes()
    chunks = []
    seen = set()
    for line in raw.splitlines():
        if not line.strip():
            continue
        chunk = json.loads(line)
        chunk_id = str(UUID(chunk["chunk_id"]))
        if chunk_id in seen or not chunk["text"].strip():
            raise ValueError(f"Duplicate ID or empty text in chunk {chunk_id}")
        if not isinstance(chunk["metadata"], dict):
            raise TypeError(f"Invalid metadata in chunk {chunk_id}")
        seen.add(chunk_id)
        chunks.append(chunk)
    if not chunks:
        raise ValueError("No chunks in dataset")
    return f"abb_chunks_e3small_{sha256(raw).hexdigest()[:24]}", chunks


def point_count(client: httpx.Client, collection: str) -> int:
    response = client.post(
        f"/collections/{collection}/points/count", json={"exact": True}
    )
    if response.status_code == 404:
        raise ValueError(
            f"Collection {collection} is missing. Run python -m knowledge_base_service.rag.index first"
        )
    response.raise_for_status()
    return response.json()["result"]["count"]


def index_chunks(
    openai: httpx.Client, qdrant: httpx.Client, collection: str, chunks: list[dict]
) -> int:
    return write_vectors(
        qdrant, collection, chunks, lambda texts: embed(openai, texts), DIMENSIONS
    )


def write_vectors(
    qdrant,
    collection,
    chunks,
    encode,
    dimensions,
    *,
    batch_size=BATCH_SIZE,
    progress=False,
) -> int:
    path = f"/collections/{collection}"
    response = qdrant.get(path)
    if response.status_code == 404:
        qdrant.put(
            path, json={"vectors": {"size": dimensions, "distance": "Cosine"}}
        ).raise_for_status()
    else:
        response.raise_for_status()
        vectors = response.json()["result"]["config"]["params"]["vectors"]
        if vectors.get("size") != dimensions or vectors.get("distance") != "Cosine":
            raise ValueError(f"Incompatible vector configuration in {collection}")
        if point_count(qdrant, collection) == len(chunks):
            return len(chunks)

    for batch_number, batch in enumerate(batched(chunks, batch_size), start=1):
        ids = [chunk["chunk_id"] for chunk in batch]
        response = qdrant.post(
            f"{path}/points", json={"ids": ids, "with_payload": False}
        )
        response.raise_for_status()
        indexed = {point["id"] for point in response.json()["result"]}
        pending = [chunk for chunk in batch if chunk["chunk_id"] not in indexed]
        if not pending:
            continue
        vectors = encode([chunk["text"] for chunk in pending])
        if any(len(vector) != dimensions for vector in vectors):
            raise ValueError(f"Unexpected embedding dimensions in {collection}")
        points = [
            {"id": chunk["chunk_id"], "vector": vector, "payload": chunk}
            for chunk, vector in zip(pending, vectors, strict=True)
        ]
        qdrant.put(
            f"{path}/points", params={"wait": "true"}, json={"points": points}
        ).raise_for_status()

        if progress and (batch_number == 1 or batch_number % 10 == 0):
            print(
                f"{min(batch_number * batch_size, len(chunks))}/{len(chunks)} checked",
                flush=True,
            )

    count = point_count(qdrant, collection)
    if count != len(chunks):
        raise ValueError(
            f"{collection} contains {count} points, expected {len(chunks)}"
        )
    return count


def main():
    parser = argparse.ArgumentParser(description="Index chunk JSONL in Qdrant")
    parser.add_argument(
        "--input", type=Path, default=ScraperConfig().processed_dir / "chunks.jsonl"
    )
    args = parser.parse_args()
    load_settings()
    try:
        collection, chunks = load_chunks(args.input)
        with openai_client() as openai, qdrant_client() as qdrant:
            count = index_chunks(openai, qdrant, collection, chunks)
    except (OSError, ValueError, KeyError, TypeError, httpx.HTTPError) as error:
        parser.exit(1, f"Indexing failed: {error}\n")
    print(f"{collection}: {count} indexed chunks")


if __name__ == "__main__":
    main()

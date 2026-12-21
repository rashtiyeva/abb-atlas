import os

import httpx

MODEL = "text-embedding-3-small"
DIMENSIONS = 1536


def openai_client() -> httpx.Client:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise ValueError(
            "Set OPENAI_API_KEY in .env or the environment before using embeddings"
        )
    return httpx.Client(
        base_url="https://api.openai.com/v1",
        headers={"Authorization": f"Bearer {key}"},
        timeout=60,
    )


def embed(client: httpx.Client, texts: list[str]) -> list[list[float]]:
    response = client.post(
        "/embeddings",
        json={"model": MODEL, "input": texts, "dimensions": DIMENSIONS},
    )
    response.raise_for_status()
    entries = sorted(response.json()["data"], key=lambda entry: entry["index"])
    if [entry["index"] for entry in entries] != list(range(len(texts))):
        raise ValueError("OpenAI returned an incomplete embedding batch")
    vectors = [entry["embedding"] for entry in entries]
    if any(len(vector) != DIMENSIONS for vector in vectors):
        raise ValueError("OpenAI returned unexpected embedding dimensions")
    return vectors

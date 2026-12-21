from functools import lru_cache

from rag.index import load_chunks
from scraper.config import ScraperConfig

MODEL = "Xenova/bge-m3"
MODEL_FILE = "onnx/model_int8.onnx"
DIMENSIONS = 1024


@lru_cache(maxsize=1)
def bge_model():
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    TextEmbedding.add_custom_model(
        model=MODEL,
        pooling=PoolingType.CLS,
        normalization=True,
        sources=ModelSource(hf=MODEL),
        dim=DIMENSIONS,
        model_file=MODEL_FILE,
    )

    return TextEmbedding(
        MODEL, cache_dir=ScraperConfig().raw_dir.parent / "models", threads=4
    )


def encode(texts):
    return [vector.tolist() for vector in bge_model().embed(texts, batch_size=8)]


def load_corpus(path):
    collection, chunks = load_chunks(path)
    return collection.replace(
        "abb_chunks_e3small_", "abb_chunks_bgem3_int8_", 1
    ), chunks


def dense_search(qdrant, collection, vector, limit, language=None, fallback=False):
    body = {"query": vector, "limit": limit, "with_payload": True}
    if language:
        match = {"key": "metadata.language", "match": {"value": language}}
        body["filter"] = {"must_not" if fallback else "must": [match]}
    response = qdrant.post(f"/collections/{collection}/points/query", json=body)
    response.raise_for_status()
    return [
        {**hit["payload"], "score": hit["score"]}
        for hit in response.json()["result"]["points"]
    ]

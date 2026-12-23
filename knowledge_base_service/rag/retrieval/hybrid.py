import argparse
import json
from collections import defaultdict
from functools import partial
from pathlib import Path

import httpx

from knowledge_base_service.rag.config import load_settings
from knowledge_base_service.rag.index import point_count, qdrant_client, write_vectors
from knowledge_base_service.rag.retrieval.dense import (
    DIMENSIONS,
    dense_search,
    encode,
    load_corpus,
)
from knowledge_base_service.rag.retrieval.lexical import LexicalRetriever
from knowledge_base_service.rag.retrieval.rerank import (
    FINAL_LIMIT,
    RERANK_CANDIDATES,
    RETRIEVAL_DEPTH,
    rerank,
)
from knowledge_base_service.scraper.config import ScraperConfig

CANDIDATES = 15
RRF_K = 1
DEFAULT_INPUT = ScraperConfig().processed_dir / "chunks.jsonl"


def reciprocal_rank_fusion(*rankings):
    scores = defaultdict(float)
    hits = {}
    for ranking in rankings:
        seen = set()
        for rank, hit in enumerate(ranking, start=1):
            key = hit["chunk_id"]
            if key in seen:
                continue
            seen.add(key)
            hits[key] = hit
            scores[key] += 1 / (RRF_K + rank)
    return [
        {**hits[key], "score": scores[key]}
        for key in sorted(scores, key=scores.__getitem__, reverse=True)
    ]


class HybridRetriever:
    def __init__(self, qdrant, collection, chunks):
        self.dense = partial(dense_search, qdrant, collection)
        self.lexical = LexicalRetriever(chunks).search

    def rankings(self, question, vector, limit=CANDIDATES, *, depth=CANDIDATES):
        if not question.strip() or limit < 1:
            raise ValueError("Provide a nonempty question and a positive limit")
        depth = max(depth, limit)
        dense = self.dense(vector, depth)
        bm25 = self.lexical(question, depth)
        hybrid = reciprocal_rank_fusion(dense, bm25)
        return {
            "dense": dense[:limit],
            "bm25": bm25[:limit],
            "hybrid": hybrid[:limit],
        }

    def search(self, question, vector, limit=FINAL_LIMIT):
        if not 1 <= limit <= RERANK_CANDIDATES:
            raise ValueError(
                f"Reranked limit must be between 1 and {RERANK_CANDIDATES}"
            )
        candidates = self.rankings(
            question, vector, RERANK_CANDIDATES, depth=RETRIEVAL_DEPTH
        )["hybrid"]
        return rerank(question, candidates, limit)


def main():
    parser = argparse.ArgumentParser(description="Build or query the ABB hybrid index")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("index")
    search = commands.add_parser("search")
    search.add_argument("question")
    search.add_argument("--limit", type=int)
    search.add_argument("--no-rerank", action="store_true")
    args = parser.parse_args()
    load_settings()
    try:
        collection, chunks = load_corpus(args.input)
        with qdrant_client() as qdrant:
            if args.command == "index":
                count = write_vectors(
                    qdrant,
                    collection,
                    sorted(chunks, key=lambda row: row["metadata"]["token_count"]),
                    encode,
                    DIMENSIONS,
                    batch_size=16,
                    progress=True,
                )
                print(f"{collection}: {count} indexed chunks")
                return
            if point_count(qdrant, collection) != len(chunks):
                raise ValueError(
                    "Run python -m knowledge_base_service.rag.hybrid index for the complete corpus first"
                )
            if not args.question.strip() or (args.limit is not None and args.limit < 1):
                raise ValueError("Provide a nonempty question and a positive limit")
            retriever = HybridRetriever(qdrant, collection, chunks)
            vector = encode([args.question])[0]
            if args.no_rerank:
                hits = retriever.rankings(
                    args.question, vector, args.limit or CANDIDATES
                )["hybrid"]
            else:
                hits = retriever.search(
                    args.question, vector, args.limit or FINAL_LIMIT
                )
            print(json.dumps(hits, ensure_ascii=False, indent=2))
    except (OSError, ValueError, RuntimeError, ImportError, httpx.HTTPError) as error:
        parser.exit(1, f"Hybrid retrieval failed: {error}\n")


if __name__ == "__main__":
    main()

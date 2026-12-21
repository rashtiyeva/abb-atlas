import argparse
import json
from collections import defaultdict
from functools import partial
from pathlib import Path

import httpx

from rag.config import load_settings
from rag.index import point_count, qdrant_client, write_vectors
from rag.retrieval.dense import DIMENSIONS, dense_search, encode, load_corpus
from rag.retrieval.lexical import LexicalRetriever
from scraper.config import ScraperConfig

CANDIDATES = 10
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

    def rankings(self, question, vector, limit=5, language=None):
        if not question.strip() or limit < 1:
            raise ValueError("Provide a nonempty question and a positive limit")
        depth = max(CANDIDATES, limit)
        dense = self.dense(vector, depth, language)
        bm25 = self.lexical(question, depth, language)
        hybrid = reciprocal_rank_fusion(dense, bm25)
        if language and min(len(dense), len(bm25)) < limit:
            other_dense = self.dense(vector, depth, language, fallback=True)
            other_bm25 = self.lexical(question, depth, language, fallback=True)
            dense += other_dense
            bm25 += other_bm25
            hybrid += reciprocal_rank_fusion(other_dense, other_bm25)
        return {
            "dense": dense[:limit],
            "bm25": bm25[:limit],
            "hybrid": hybrid[:limit],
        }


def main():
    parser = argparse.ArgumentParser(description="Build or query the ABB hybrid index")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("index")
    search = commands.add_parser("search")
    search.add_argument("question")
    search.add_argument("--language", choices=("az", "en", "ru"))
    search.add_argument("--limit", type=int, default=5)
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
                    "Run python -m rag.hybrid index for the complete corpus first"
                )
            if not args.question.strip() or args.limit < 1:
                raise ValueError("Provide a nonempty question and a positive limit")
            retriever = HybridRetriever(qdrant, collection, chunks)
            hits = retriever.rankings(
                args.question, encode([args.question])[0], args.limit, args.language
            )["hybrid"]
            print(json.dumps(hits, ensure_ascii=False, indent=2))
    except (OSError, ValueError, RuntimeError, ImportError, httpx.HTTPError) as error:
        parser.exit(1, f"Hybrid retrieval failed: {error}\n")


if __name__ == "__main__":
    main()

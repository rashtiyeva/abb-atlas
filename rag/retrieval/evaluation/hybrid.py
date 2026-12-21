import argparse
import json
from collections import Counter
from pathlib import Path

from rag.config import load_settings
from rag.index import point_count, qdrant_client
from rag.retrieval.dense import encode, load_corpus
from rag.retrieval.evaluation.baseline import CASES as HTML_CASES
from rag.retrieval.evaluation.baseline import DEPOSIT
from rag.retrieval.evaluation.metrics import evidence_rank, validate_cases
from rag.retrieval.hybrid import DEFAULT_INPUT, HybridRetriever

CASES = [
    *HTML_CASES,
    (
        None,
        "table",
        "What is the SWIFT BIC of ABB's correspondent JP Morgan Chase Bank in New York?",
        ("/storage/uploads/rek.pdf", "/storage/uploads/Rekvizitler.pdf"),
        "jp morgan chase bank",
        "chasus33xxx",
    ),
    (
        None,
        "table",
        "What tax registration number belongs to Azerbaijan Credit Bureau in the ABB consent form?",
        ("/AKB_PDF_1_a85d4f4e9a.pdf", "/akb_7775293305.pdf"),
        "1305349901",
    ),
    (
        "en",
        "table",
        "Which bank uses BIC ZKBKCHZZ80A for CHF?",
        ("/en/haqqimizda/muxbir-banklar", "/ru/haqqimizda/muxbir-banklar"),
        "zkbkchzz80a",
        "kantonalbank",
    ),
    (
        "en",
        "table",
        "What is the London JP Morgan BIC for AED transfers?",
        ("/en/haqqimizda/muxbir-banklar", "/ru/haqqimizda/muxbir-banklar"),
        "aed | chasgb2l",
    ),
    (
        "en",
        "table",
        "What percentage of Azericard does ABB own?",
        "/en/haqqimizda/istirak-payi",
        "azericard",
        "100% | the plastic",
    ),
    (
        "en",
        "table",
        "What cashback does the Capitalist package offer at Baku Electronics?",
        "/en/ferdi/kesbek/faydali-kesbek",
        "capitalist",
        "baku electronics **4%",
    ),
    (
        "en",
        "table",
        "How much is the monthly rate for a 6 month USD DigiDeposit?",
        DEPOSIT,
        "fully digital > usd",
        "| 6 month | 2.5% | 3% |",
    ),
    (
        "en",
        "text",
        "What is the fee on the cash loan for depositors?",
        "/en/ferdi/kreditler/emanetci-nagd-krediti",
        "**fee:** 0.5%",
        "70% of deposit",
    ),
    (
        "en",
        "text",
        "For a depositor cash loan, when is the principal repaid?",
        "/en/ferdi/kreditler/emanetci-nagd-krediti",
        "principal amount",
        "end of the loan period",
    ),
    (
        None,
        "table",
        "Which correspondent bank has the code IRVTUS3NXXX?",
        ("/storage/uploads/rek.pdf", "/storage/uploads/Rekvizitler.pdf"),
        "irvtus3nxxx",
        "bank of new york mellon",
    ),
]


def main():
    parser = argparse.ArgumentParser(
        description="Compare BGE-M3, BM25 and RRF on ABB questions"
    )
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    args = parser.parse_args()
    load_settings()
    collection, chunks = load_corpus(args.input)
    validate_cases(chunks, CASES)

    hits = Counter()
    reciprocal_ranks = Counter()
    with qdrant_client() as db:
        if point_count(db, collection) != len(chunks):
            parser.exit(
                1, "Index the complete input using python -m rag.hybrid index\n"
            )
        retriever = HybridRetriever(db, collection, chunks)
        vectors = encode([case[2] for case in CASES])
        for (language, kind, question, source, *terms), vector in zip(
            CASES, vectors, strict=True
        ):
            ranks = retriever.rankings(question, vector, language=language)
            results = {
                name: evidence_rank(ranking, kind, source, terms)
                for name, ranking in ranks.items()
            }
            for name, rank in results.items():
                if rank is not None:
                    hits[name, kind] += 1
                    reciprocal_ranks[name] += 1 / rank
            print(
                json.dumps(
                    {"lang": language, "type": kind, "question": question, **results},
                    ensure_ascii=False,
                )
            )

    totals = Counter(case[1] for case in CASES)
    for name in ("dense", "bm25", "hybrid"):
        by_kind = ", ".join(
            f"{kind} {hits[name, kind]}/{total}" for kind, total in totals.items()
        )
        count = sum(hits[name, kind] for kind in totals)
        print(
            f"{name}: Hit@5 {count}/{len(CASES)} ({by_kind}), MRR@5 {reciprocal_ranks[name] / len(CASES):.3f}"
        )


if __name__ == "__main__":
    main()

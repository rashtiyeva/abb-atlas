import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import mean
from time import perf_counter

from knowledge_base_service.rag.config import load_settings
from knowledge_base_service.rag.index import point_count, qdrant_client
from knowledge_base_service.rag.retrieval.dense import encode, load_corpus
from knowledge_base_service.rag.retrieval.evaluation.baseline import CASES as HTML_CASES
from knowledge_base_service.rag.retrieval.evaluation.baseline import DEPOSIT
from knowledge_base_service.rag.retrieval.evaluation.metrics import (
    evidence_rank,
    validate_cases,
)
from knowledge_base_service.rag.retrieval.hybrid import DEFAULT_INPUT, HybridRetriever
from knowledge_base_service.rag.retrieval.rerank import (
    RERANK_CANDIDATES,
    RETRIEVAL_DEPTH,
    load_model,
    rerank,
)

CASES = [
    *HTML_CASES,
    (
        "en",
        "table",
        "What is the SWIFT BIC of ABB's correspondent JP Morgan Chase Bank in New York?",
        ("/storage/uploads/rek.pdf", "/storage/uploads/Rekvizitler.pdf"),
        "jp morgan chase bank",
        "chasus33xxx",
    ),
    (
        "en",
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
        "en",
        "table",
        "Which correspondent bank has the code IRVTUS3NXXX?",
        ("/storage/uploads/rek.pdf", "/storage/uploads/Rekvizitler.pdf"),
        "irvtus3nxxx",
        "bank of new york mellon",
    ),
]


VARIATIONS = [
    (
        "ru",
        "text",
        "Выплачиваются ли проценты при досрочном закрытии DigiDeposit в USD?",
        "/en/ferdi/emanetler/digideposit",
        "fully digital > usd",
        "no interest will be paid",
    ),
    (
        "ru",
        "table",
        "Какая ставка по DigiDeposit в USD на 12 месяцев при выплате в конце срока?",
        "/en/ferdi/emanetler/digideposit",
        "fully digital > usd",
        "| 12 month | 3% | 3.5% |",
    ),
    (
        "ru",
        "table",
        "Какая ежемесячная ставка по DigiDeposit в USD на 6 месяцев?",
        "/en/ferdi/emanetler/digideposit",
        "fully digital > usd",
        "| 6 month | 2.5% | 3% |",
    ),
    (
        "ru",
        "text",
        "В каких валютах и на какой срок открывается DigiDeposit?",
        "/ferdi/emanetler/digideposit",
        "azn / usd",
        "1-18 ay",
    ),
    (
        "en",
        "text",
        "Who compensates insured deposits when an insurance event occurs at a bank?",
        "/ferdi/emanetler/emanetin-sigortalanmasi",
        "fond tərəfindən kompensasiya",
    ),
    (
        "en",
        "faq",
        "In which currency is compensation paid for insured deposits in national currency?",
        "/ferdi/emanetler/emanetin-sigortalanmasi",
        "milli valyutada olan əmanətlərə - manatda",
    ),
    (
        "az",
        "table",
        "CHF üçün ZKBKCHZZ80A BIC kodu hansı banka aiddir?",
        ("/en/haqqimizda/muxbir-banklar", "/ru/haqqimizda/muxbir-banklar"),
        "zkbkchzz80a",
        "kantonalbank",
    ),
    (
        "az",
        "table",
        "Londonda JP Morgan bankının AED üçün BIC kodu nədir?",
        ("/en/haqqimizda/muxbir-banklar", "/ru/haqqimizda/muxbir-banklar"),
        "aed | chasgb2l",
    ),
    (
        "az",
        "table",
        "ABB-nin Azericard şirkətində payı neçə faizdir?",
        "/en/haqqimizda/istirak-payi",
        "azericard",
        "100% | the plastic",
    ),
    (
        "az",
        "text",
        "Əmanətçilər üçün kredit limiti əmanətin neçə faizini təşkil edir?",
        "/en/ferdi/kreditler/emanetci-kredit-limiti",
        "up to 60% of deposit",
    ),
    (
        "ru",
        "table",
        "Какой SWIFT у JP Morgan Chase в Нью-Йорке?",
        ("/storage/uploads/rek.pdf", "/storage/uploads/Rekvizitler.pdf"),
        "jp morgan chase bank",
        "chasus33xxx",
    ),
    (
        "az",
        "table",
        "Nyu-Yorkda JP Morgan Chase bankının SWIFT kodu nədir?",
        ("/storage/uploads/rek.pdf", "/storage/uploads/Rekvizitler.pdf"),
        "jp morgan chase bank",
        "chasus33xxx",
    ),
    (
        "ru",
        "table",
        "Какой ИНН у Азербайджанского кредитного бюро?",
        ("/AKB_PDF_1_a85d4f4e9a.pdf", "/akb_7775293305.pdf"),
        "1305349901",
    ),
    (
        "az",
        "table",
        "Azərbaycan Kredit Bürosunun VÖEN-i nədir?",
        ("/AKB_PDF_1_a85d4f4e9a.pdf", "/akb_7775293305.pdf"),
        "1305349901",
    ),
    (
        "ru",
        "table",
        "Какому банку принадлежит код IRVTUS3NXXX?",
        ("/storage/uploads/rek.pdf", "/storage/uploads/Rekvizitler.pdf"),
        "irvtus3nxxx",
        "bank of new york mellon",
    ),
    (
        "az",
        "table",
        "IRVTUS3NXXX kodu hansı banka aiddir?",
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
    parser.add_argument(
        "--variations", action="store_true", help="Include 16 cross-language questions"
    )
    parser.add_argument("--rerank", action="store_true", help="Evaluate MiniLM")
    args = parser.parse_args()
    cases = CASES + VARIATIONS if args.variations else CASES
    load_settings()
    collection, chunks = load_corpus(args.input)
    validate_cases(chunks, cases)

    hits = Counter()
    rerank_times = []
    reciprocal_ranks = Counter()
    with qdrant_client() as db:
        if point_count(db, collection) != len(chunks):
            parser.exit(
                1,
                "Index the complete input using python -m knowledge_base_service.rag.hybrid index\n",
            )
        retriever = HybridRetriever(db, collection, chunks)
        if args.rerank:
            load_model()
        vectors = encode([case[2] for case in cases])
        for (language, kind, question, source, *terms), vector in zip(
            cases, vectors, strict=True
        ):
            ranks = retriever.rankings(question, vector, limit=15)
            if args.rerank:
                candidates = retriever.rankings(
                    question, vector, RERANK_CANDIDATES, depth=RETRIEVAL_DEPTH
                )["hybrid"]
                ranks["hybrid_same_pool"] = candidates[:5]
                started = perf_counter()
                ranks["minilm"] = rerank(question, candidates)
                rerank_times.append(perf_counter() - started)
            results = {
                name: evidence_rank(ranking, kind, source, terms)
                for name, ranking in ranks.items()
            }
            for name, rank in results.items():
                if rank is not None:
                    hits[name, kind] += 1
                    for k in (1, 5, 10, 15):
                        hits[name, k] += rank <= k
                    if rank <= 5:
                        reciprocal_ranks[name] += 1 / rank
            print(
                json.dumps(
                    {"lang": language, "type": kind, "question": question, **results},
                    ensure_ascii=False,
                )
            )

    totals = Counter(case[1] for case in cases)
    for name in ranks:
        if name in ("hybrid_same_pool", "minilm"):
            print(
                f"{name}: Hit@1 {hits[name, 1]}/{len(cases)}, "
                f"Hit@5 {hits[name, 5]}/{len(cases)}, "
                f"MRR@5 {reciprocal_ranks[name] / len(cases):.3f}, "
                + ", ".join(
                    f"{kind} {hits[name, kind]}/{total}"
                    for kind, total in totals.items()
                )
            )
            continue
        by_kind = ", ".join(
            f"{kind} {hits[name, kind]}/{total}" for kind, total in totals.items()
        )
        summary = ", ".join(
            f"Hit@{k} {hits[name, k]}/{len(cases)}" for k in (1, 5, 10, 15)
        )
        print(
            f"{name}: {summary} (at 15: {by_kind}), MRR@5 {reciprocal_ranks[name] / len(cases):.3f}"
        )

    if rerank_times:
        print(f"Mean reranking latency: {mean(rerank_times):.3f}s")


if __name__ == "__main__":
    main()

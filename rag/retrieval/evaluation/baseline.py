import json
from collections import Counter
from statistics import median

from rag.chunking import MIN_TOKENS
from rag.config import load_settings
from rag.embeddings import embed, openai_client
from rag.index import load_chunks, qdrant_client
from rag.retrieval.evaluation.metrics import evidence_rank, validate_cases
from scraper.config import ScraperConfig

CASH = "/en/ferdi/kreditler/nagd-kredit"
DEPOSIT = "/en/ferdi/emanetler/digideposit"
LIMIT = "/en/ferdi/kreditler/emanetci-kredit-limiti"
BUSINESS = "/en/biznes/kicik-ve-orta-biznes/biznes-kreditleri"

CASES = [
    (
        "en",
        "text",
        "What is the maximum amount of ABB Cash Loan and its longest term?",
        CASH,
        "40 000",
        "up to 60 mos",
    ),
    (
        "en",
        "text",
        "Is insurance mandatory when applying for an ABB cash loan?",
        CASH,
        "voluntary insurance",
    ),
    (
        "en",
        "text",
        "What percentage of my deposit can I borrow under ABB's credit limit for depositors?",
        LIMIT,
        "up to 60% of deposit",
    ),
    (
        "en",
        "text",
        "What ID and agreement does ABB require for credit against an existing deposit?",
        (LIMIT, "/en/ferdi/kreditler/emanetci-nagd-krediti"),
        "id card, deposit contract",
    ),
    (
        "en",
        "text",
        "If I withdraw my USD DigiDeposit before maturity, is any interest paid?",
        DEPOSIT,
        "fully digital > usd",
        "no interest will be paid",
    ),
    (
        "en",
        "text",
        "Where can I repay an ABB cash loan in cash?",
        CASH,
        "by **cash:**",
        "branch",
    ),
    (
        "en",
        "faq",
        "Who qualifies for the ABB cash loan and how much work experience is required?",
        CASH,
        "who is eligible",
        "minimum 6 months",
    ),
    (
        "en",
        "faq",
        "What documents are required to apply for an ABB business loan?",
        BUSINESS,
        "tax registration certificate",
        "financial statements for the last 6 months",
    ),
    (
        "en",
        "faq",
        "Can an ABB business loan be used to buy equipment or fund working capital?",
        BUSINESS,
        "for what purposes",
        "increasing working capital",
        "purchasing equipment",
    ),
    (
        "en",
        "table",
        "What is the archived end-of-term rate for a 12-month USD DigiDeposit?",
        DEPOSIT,
        "fully digital > usd",
        "| 12 month | 3% | 3.5% |",
    ),
    (
        "en",
        "table",
        "What is the archived DigiDeposit maturity rate for 12 months in AZN?",
        DEPOSIT,
        "fully digital > azn",
        "| 12 month | 8.5% | 9.5% |",
    ),
    (
        "en",
        "table",
        "What are the within-limit and over-limit rates in national currency for a depositor credit card with a grace period?",
        LIMIT,
        "| with grace period | national currency | 28% | 56% |",
    ),
    (
        "az",
        "text",
        "DigiDeposit əmanəti hansı valyutalarda açılır və müddəti nə qədərdir?",
        "/ferdi/emanetler/digideposit",
        "azn / usd",
        "1-18 ay",
    ),
    (
        "az",
        "text",
        "Bankda sığorta hadisəsi baş verərsə, sığortalanmış əmanəti kim kompensasiya edir?",
        "/ferdi/emanetler/emanetin-sigortalanmasi",
        "fond tərəfindən kompensasiya",
    ),
    (
        "az",
        "faq",
        "Sığorta hadisəsində kompensasiya hansı valyutada ödənilir?",
        "/ferdi/emanetler/emanetin-sigortalanmasi",
        "milli valyutada olan əmanətlərə - manatda",
    ),
    (
        "az",
        "table",
        "Arxiv cədvəlində 12 aylıq AZN DigiDeposit üçün aylıq və müddətin sonundakı dərəcələr nədir?",
        "/ferdi/emanetler/digideposit",
        "rəqəmsal > azn",
        "| 12 ay | 8% | 9% |",
    ),
    (
        "ru",
        "text",
        "Какой максимальный срок и сумма наличного кредита в русской версии архивной страницы ABB?",
        ("/ru/ferdi/kreditler/nagd-kredit", "/ru/ferdi/kreditler"),
        "50 000",
        "до 60 месяцев",
    ),
    (
        "ru",
        "text",
        "Могу ли я подать заявку на краткосрочный бизнес-кредит ABB?",
        "/ru/biznes/kicik-ve-orta-biznes/biznes-kreditleri",
        "краткосрочные и долгосрочные бизнес-кредиты",
        "подайте заявку",
    ),
    (
        "ru",
        "faq",
        "Как отправить заявку на бизнес-кредит через интернет-банк ABB?",
        "/ru/biznes/kicik-ve-orta-biznes/biznes-kreditleri",
        "abb business internet bank",
        "вы можете подать заявку на кредит онлайн",
    ),
    (
        "ru",
        "table",
        "Какие архивные ставки для кредитной карты вкладчика с льготным периодом в национальной валюте в рамках лимита и сверх лимита?",
        "/ru/ferdi/kreditler/emanetci-kredit-limiti",
        "| с льготным периодом | национальная валюта | 28% | 56% |",
    ),
]


def corpus_statistics(chunks):
    for kind in ("text", "faq", "table"):
        sizes = [
            item["metadata"]["token_count"]
            for item in chunks
            if item["metadata"]["content_type"] == kind
            and (kind != "text" or item["metadata"]["source_type"] == "html")
        ]
        if sizes:
            print(
                json.dumps(
                    {
                        "kind": kind,
                        "count": len(sizes),
                        "under_150": sum(size < MIN_TOKENS for size in sizes),
                        "min": min(sizes),
                        "median": median(sizes),
                        "max": max(sizes),
                    }
                )
            )


def main():
    load_settings()
    collection, chunks = load_chunks(ScraperConfig().processed_dir / "chunks.jsonl")
    validate_cases(chunks, CASES)

    corpus_statistics(chunks)
    variants = ("baseline", "min_150_text")
    scores = Counter()
    with openai_client() as ai, qdrant_client() as db:
        vectors = embed(ai, [q for _, _, q, *_ in CASES])
        for (language, kind, question, source, *terms), vector in zip(
            CASES, vectors, strict=True
        ):
            r = db.post(
                f"/collections/{collection}/points/query",
                json={
                    "query": vector,
                    "with_payload": True,
                    "limit": 30,
                    "filter": {
                        "must": [
                            {"key": "metadata.language", "match": {"value": language}}
                        ]
                    },
                },
            )
            r.raise_for_status()
            candidates = [x["payload"] for x in r.json()["result"]["points"]]
            strict = [
                x
                for x in candidates
                if x["metadata"]["content_type"] != "text"
                or x["metadata"]["token_count"] >= 150
            ]
            ranks = [
                evidence_rank(items[:5], kind, source, terms)
                for items in (candidates, strict)
            ]
            for variant, rank in zip(variants, ranks, strict=True):
                scores[kind, variant] += rank is not None
            print(json.dumps([language, kind, question, ranks], ensure_ascii=False))
    for kind in ("text", "faq", "table"):
        total = sum(case[1] == kind for case in CASES)
        for variant in variants:
            print(f"{kind} {variant} Hit@5: {scores[kind, variant]}/{total}")


if __name__ == "__main__":
    main()

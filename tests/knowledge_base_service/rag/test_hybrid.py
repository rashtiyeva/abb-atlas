import json

import httpx

from knowledge_base_service.rag.retrieval.hybrid import (
    HybridRetriever,
    reciprocal_rank_fusion,
)
from knowledge_base_service.rag.retrieval.lexical import tokenize


def chunk(key, text, language="en"):
    return {
        "chunk_id": key,
        "text": text,
        "metadata": {
            "language": language,
            "source_type": "html",
            "content_type": "text",
            "token_count": 200,
            "url": "https://abb-bank.az/en/example",
        },
    }


def test_rrf_prefers_overlap_and_ignores_incompatible_raw_scores():
    a = {**chunk("a", "A"), "score": 900}
    b = {**chunk("b", "B"), "score": 0.001}
    c = {**chunk("c", "C"), "score": 0.5}
    result = reciprocal_rank_fusion([a, b], [c, b, b])
    assert [hit["chunk_id"] for hit in result] == ["b", "a", "c"]
    assert result[0]["score"] == 2 / 3


def test_bm25_tokenizes_cyrillic_azerbaijani_and_decimal_amounts():
    assert tokenize(
        "\u0130llik 10,9% \u2014 \u0421\u0422\u0410\u0412\u041a\u0410 3.5%"
    ) == ["illik", "10.9", "\u0441\u0442\u0430\u0432\u043a\u0430", "3.5"]


def test_bm25_preserves_alphanumeric_bank_codes():
    assert tokenize("CHASUS33XXX, 9,5%, 9.5%") == ["chasus33xxx", "9.5", "9.5"]


def test_hybrid_search_includes_all_languages_and_pdf_without_language():
    chunks = [chunk(lang, "DigiDeposit", lang) for lang in ("en", "az", "ru")]
    pdf = chunk("pdf", "DigiDeposit")
    pdf["metadata"].pop("language")
    pdf["metadata"]["source_type"] = "pdf"
    chunks.append(pdf)
    chunks.extend(chunk(str(i), f"Unrelated {i}") for i in range(6))
    requests = []

    def query(request):
        requests.append(json.loads(request.content))
        points = [{"payload": item, "score": 0.9} for item in chunks[:4]]
        return httpx.Response(200, json={"result": {"points": points}})

    with httpx.Client(
        transport=httpx.MockTransport(query), base_url="http://qdrant.test"
    ) as db:
        retriever = HybridRetriever(db, "abb", chunks)
        ranks = retriever.rankings("DigiDeposit", [0.1])
        assert not retriever.lexical("missing", 2)
    assert requests == [{"query": [0.1], "limit": 15, "with_payload": True}]
    for results in ranks.values():
        assert {hit["chunk_id"] for hit in results} == {"en", "az", "ru", "pdf"}


def test_hybrid_returns_original_short_chunks(monkeypatch):
    first = chunk("a", "Loan fee is zero.")
    second = chunk("b", "Open a business account.")
    for item in (first, second):
        item["metadata"].update(doc_id="one", token_count=6)
    retriever = HybridRetriever(None, "abb", [first, second])
    monkeypatch.setattr(retriever, "dense", lambda *_args: [first, second])
    monkeypatch.setattr(retriever, "lexical", lambda *_args: [first])
    ranks = retriever.rankings("loan fee", [0.1], limit=2)
    assert set(ranks) == {"dense", "bm25", "hybrid"}
    assert ranks["hybrid"] == [
        {**first, "score": 2 / 2},
        {**second, "score": 1 / 3},
    ]


def test_rrf_keeps_top_single_source_results_above_weak_matches():
    dense = chunk("dense", "DigiDeposit")
    lexical = chunk("bm25", "BIC")
    shared = [chunk(str(i), "Bank") for i in range(9)]
    result = reciprocal_rank_fusion([dense, *shared], [lexical, *shared])
    assert {"dense", "bm25"} <= {hit["chunk_id"] for hit in result[:5]}

import json

import httpx

from rag.retrieval.hybrid import (
    HybridRetriever,
    reciprocal_rank_fusion,
)
from rag.retrieval.lexical import tokenize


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


def test_hybrid_prefers_question_language_then_fills_with_another():
    chunks = [
        chunk("en", "DigiDeposit AZN 9.5"),
        chunk("az", "DigiDeposit AZN 9.5", "az"),
    ]
    chunks += [chunk(str(i), f"Unrelated {i}", "ru") for i in range(5)]
    filters = []

    def query(request):
        body = json.loads(request.content)
        filters.append(body["filter"])
        i = 0 if "must" in body["filter"] else 1
        return httpx.Response(
            200, json={"result": {"points": [{"payload": chunks[i], "score": 0.9}]}}
        )

    with httpx.Client(
        transport=httpx.MockTransport(query), base_url="http://qdrant.test"
    ) as db:
        retriever = HybridRetriever(db, "abb", chunks)
        ranks = retriever.rankings("DigiDeposit 9.5", [0.1], limit=2, language="en")
        assert not retriever.lexical("missing", 2)
    assert [r["chunk_id"] for r in ranks["hybrid"]] == ["en", "az"]
    assert [r["chunk_id"] for r in ranks["bm25"]] == ["en", "az"]
    assert list(filters[0]) == ["must"]
    assert list(filters[1]) == ["must_not"]


def test_hybrid_returns_original_short_chunks_with_parent_ids(monkeypatch):
    first = chunk("a", "Loan fee is zero.")
    second = chunk("b", "Open a business account.")
    for item in (first, second):
        item["metadata"].update(doc_id="one", parent_id="terms", token_count=6)
    retriever = HybridRetriever(None, "abb", [first, second])
    monkeypatch.setattr(retriever, "dense", lambda *args: [first, second])
    monkeypatch.setattr(retriever, "lexical", lambda *args: [first])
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

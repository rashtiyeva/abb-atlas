import numpy as np

from knowledge_base_service.rag.retrieval import rerank
from knowledge_base_service.rag.retrieval.hybrid import HybridRetriever


def hit(key, text="", url="page", kind="text", page=None):
    return {
        "chunk_id": key,
        "text": text,
        "metadata": {"url": url, "content_type": kind, "page_number": page},
    }


def test_windows_cover_tail_with_overlap():
    assert list(rerank.windows(list(range(9)), 5, 2)) == [
        [0, 1, 2, 3, 4],
        [3, 4, 5, 6, 7],
        [6, 7, 8],
    ]


def test_diversification_keeps_other_content_types_and_pdf_pages():
    ranked = [
        hit("a"),
        hit("duplicate"),
        hit("faq", kind="faq"),
        hit("pdf1", url="pdf", page=1),
        hit("pdf2", url="pdf", page=2),
    ]
    assert rerank.diversify(ranked, 5) == [ranked[i] for i in (0, 2, 3, 4, 1)]


def test_reranker_scores_tail_and_preserves_original_link(monkeypatch):
    monkeypatch.setattr(rerank, "WINDOW_SIZE", 10)
    monkeypatch.setattr(rerank, "OVERLAP", 2)
    seen = []

    class Tokenizer:
        def encode(self, text, add_special_tokens):
            assert not add_special_tokens
            assert "https://" not in text
            return type("Encoded", (), {"ids": list(map(int, text.split()))})()

        def token_to_id(self, text):
            return {"<s>": 0, "</s>": 2}[text]

    class Session:
        def run(self, outputs, inputs):
            ids = inputs["input_ids"][0].tolist()
            assert outputs == ["logits"]
            assert len(ids) <= 10
            assert ids[:4] == [0, 9, 2, 2]
            seen.append(ids)
            return [np.array([[int(8 in ids)]])]

    monkeypatch.setattr(rerank, "load_model", lambda: (Tokenizer(), Session()))
    first = hit("first", "1 1 1", url="other")
    tail = hit("tail", "1 1 1 1 1 1 1 [8](https://example.test)")
    assert rerank.rerank("9", [first, tail], 1) == [{**tail, "rerank_score": 1}]
    assert len(seen) == 3


def test_search_retrieves_thirty_and_reranks_ten(monkeypatch):
    candidates = [hit(str(i)) for i in range(30)]
    retriever = HybridRetriever.__new__(HybridRetriever)

    def retrieve_dense(vector, depth):
        assert vector == [0.1] and depth == 30
        return candidates

    def retrieve_lexical(question, depth):
        assert question == "question" and depth == 30
        return candidates

    def score(question, hits, limit):
        assert question == "question" and limit == 5
        assert [item["chunk_id"] for item in hits] == [str(i) for i in range(10)]
        return hits[:limit]

    retriever.dense = retrieve_dense
    retriever.lexical = retrieve_lexical
    monkeypatch.setattr("knowledge_base_service.rag.retrieval.hybrid.rerank", score)
    assert len(retriever.search("question", [0.1])) == 5

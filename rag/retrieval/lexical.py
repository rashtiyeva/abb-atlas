import re
import unicodedata

from rank_bm25 import BM25Okapi


def tokenize(text):
    normalized = unicodedata.normalize("NFKC", text).casefold().replace("\u0307", "")
    terms = re.findall(r"\b\d+(?:[.,]\d+)+\b|[^\W_]+", normalized)
    return [term.replace(",", ".") for term in terms]


class LexicalRetriever:
    def __init__(self, chunks):
        self.chunks = chunks
        self.bm25 = BM25Okapi([tokenize(row["text"]) for row in self.chunks])

    def search(self, question, limit, language=None, fallback=False):
        terms = tokenize(question)
        if not terms:
            return []
        scores = self.bm25.get_scores(terms)
        candidates = [
            (i, score)
            for i, score in enumerate(scores)
            if score > 0
            and (
                language is None
                or (self.chunks[i]["metadata"].get("language") == language) != fallback
            )
        ]
        candidates.sort(key=lambda pair: pair[1], reverse=True)
        return [
            {**self.chunks[i], "score": float(score)} for i, score in candidates[:limit]
        ]

from urllib.parse import urlsplit


def evidence_rank(hits, kind, source, terms):
    sources = (source,) if isinstance(source, str) else source
    return next(
        (
            rank
            for rank, hit in enumerate(hits, 1)
            if urlsplit(hit["metadata"].get("url") or "").path in sources
            and hit["metadata"]["content_type"] == kind
            and all(term in hit["text"].casefold() for term in terms)
        ),
        None,
    )


def validate_cases(chunks, cases):
    for _, kind, question, source, *terms in cases:
        for path in (source,) if isinstance(source, str) else source:
            if evidence_rank(chunks, kind, path, terms) is None:
                raise ValueError(f"Missing evidence in {path} for {question}")

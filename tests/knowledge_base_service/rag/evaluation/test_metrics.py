import pytest

from knowledge_base_service.rag.retrieval.evaluation.metrics import (
    evidence_rank,
    validate_cases,
)


def test_evaluation_requires_correct_source_type_and_facts():
    hit = {
        "text": "Term: 12 months",
        "metadata": {"url": "https://abb-bank.az/en/example", "content_type": "text"},
    }
    assert evidence_rank([hit], "text", "/en/example", ("12 months",)) == 1
    assert evidence_rank([hit], "text", "/en/other", ("12 months",)) is None
    assert evidence_rank([hit], "table", "/en/example", ("12 months",)) is None
    assert evidence_rank([hit], "text", "/en/example", ("18 months",)) is None


def test_evidence_must_match_one_chunk():
    meta = {"url": "https://abb-bank.az/en/example", "content_type": "text"}
    hits = [{"text": text, "metadata": meta} for text in ("12 months", "5%")]
    assert evidence_rank(hits, "text", "/en/example", ("12 months", "5%")) is None
    assert evidence_rank(hits, "text", "/en/example", ("5%",)) == 2


def test_alternative_sources_are_checked_individually():
    hit = {
        "text": "5%",
        "metadata": {"url": "https://abb-bank.az/en/b", "content_type": "table"},
    }
    sources = ("/en/a", "/en/b")
    assert evidence_rank([hit], "table", sources, ("5%",)) == 1
    assert evidence_rank([hit], "table", sources, ("6%",)) is None
    with pytest.raises(ValueError, match="/en/a"):
        validate_cases([hit], [("en", "table", "Rate?", sources, "5%")])

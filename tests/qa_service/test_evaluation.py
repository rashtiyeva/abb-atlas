import re

import httpx
import pytest

from qa_service.evaluation.cases import CASES, MAXIMUM
from qa_service.evaluation.run import assess, replay, review_metrics, summary


def test_scenarios_have_reference_evidence():
    seen = set()
    for case in CASES:
        assert case.id not in seen
        if case.history:
            assert case.history in seen
        if case.route in {"rag", "hybrid"}:
            assert case.archive and case.fact
        if case.route in {"web", "hybrid"}:
            assert case.web and case.value
        assert (case.status == "answered") == bool(case.route)
        seen.add(case.id)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_reference_contract(case):
    trace = []
    citations = []
    for path in ["search", "web-search"] if case.lookup or case.web else ["search"]:
        request = httpx.Request("POST", "http://kb/internal/" + path)
        response = replay(
            case,
            {
                case.archive: {
                    "text": "test",
                    "chunk_id": "a",
                    "metadata": {"url": "https://abb-bank.az"},
                }
            },
            request,
        )
        hits = response.json()["hits"] if response.is_success else []
        trace.append({"path": request.url.path, "hits": hits})
        for hit in hits:
            kind = "web" if path == "web-search" else "rag"
            if case.route in {kind, "hybrid"}:
                citations.append(
                    {
                        "id": len(citations) + 1,
                        "chunk_id": hit["chunk_id"],
                        "url": hit["metadata"]["url"],
                        "source_type": kind,
                        "page_number": None,
                    }
                )
    body = {
        "answer": " ".join(f"[{c['id']}]" for c in citations),
        "status": case.status,
        "answer_source": case.route,
        "has_enough_evidence": bool(case.route),
        "citations": citations,
        "web_search_status": case.lookup
        if case.lookup in {"timed_out", "unavailable", "incomplete"}
        else "completed"
        if len(trace) > 1
        else None,
    }
    assert assess(case, body, trace, False) == (["required_fact"] if case.route else [])
    if citations:
        citations[0]["url"] = "https://example.test/wrong"
        assert "citation_source" in assess(case, body, trace, False)
    if len(trace) == 1:
        trace.append({"path": "/internal/web-search", "hits": []})
        assert "web_calls" in assess(case, body, trace, False)


def test_summary_keeps_http_failures_out_of_latency():
    rows = [
        {"errors": [], "body": {"total_ms": ms, "answer_source": "rag"}}
        for ms in range(1, 21)
    ]
    rows.append({"errors": ["http_502"]})
    report = summary(rows)
    assert report["passed"] == 20
    assert report["cases"] == 21
    assert report["p50_ms"] == 10
    assert report["p95_ms"] == 19


@pytest.mark.parametrize(
    "amount", ["40,000 AZN", "40 000 AZN", "40000 AZN", "40\u202f000 AZN"]
)
def test_localized_amounts(amount):
    assert re.fullmatch(MAXIMUM, amount)


def test_route_mismatch_does_not_fail_supported_fact():
    row = {
        "body": {"status": "answered", "answer_source": "web"},
        "errors": ["route"],
        "check_facts": True,
    }
    metrics = summary([row])
    assert metrics["route_matches"] == 0
    assert metrics["required_facts"] == {"matched": 1, "total": 1}
    assert metrics["citation_integrity"] == {"matched": 1, "total": 1}
    assert metrics["expected_abstentions"]["total"] == 0


def test_review_counts_only_applicable_labels():
    rows = [
        {"review": {"correctness": True, "groundedness": None}},
        {"review": {"correctness": False}},
        {},
    ]
    assert review_metrics(rows)["correctness"] == {"matched": 1, "total": 2}
    assert review_metrics(rows)["groundedness"] == {"matched": 0, "total": 0}
    with pytest.raises(ValueError):
        review_metrics([{"review": {"correctness": "false"}}])

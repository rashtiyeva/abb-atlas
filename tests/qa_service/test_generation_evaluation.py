import asyncio
import os

import pytest

from qa_service.generation import generate_answer


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_GENERATION_EVAL") != "1",
    reason="Requires an explicit opt-in and uses the configured OpenAI API",
)
@pytest.mark.parametrize(
    ("question", "excerpt", "expected_status", "expected_amount"),
    [
        pytest.param(
            "What was the annual Tam Visa fee in May 2024?",
            "Tam Visa is a debit card.",
            "insufficient_evidence",
            None,
            id="missing-fee",
        ),
        pytest.param(
            "Can you confirm today's annual Tam Visa fee?",
            "The annual Tam Visa fee shown in the 2024 archive was 25 AZN.",
            "insufficient_evidence",
            None,
            id="archived-fee-cannot-confirm-current-fee",
        ),
        pytest.param(
            "What was the digital card fee in the archived table?",
            "| Format | Annual fee |\n| --- | --- |\n| Physical | 500 AZN |\n| Digital | 25 AZN |",
            "answered",
            "25",
            id="correct-table-row",
        ),
        pytest.param(
            "What's the weather in Paris?",
            "Tam Visa is a debit card.",
            "out_of_scope",
            None,
            id="out-of-scope",
        ),
    ],
)
def test_model_answers_only_from_evidence(
    question, excerpt, expected_status, expected_amount
):
    source = {
        "chunk_id": "synthetic-test-chunk",
        "text": excerpt,
        "metadata": {
            "url": "https://example.test/tam-visa",
            "captured_at": "2024-05-15T00:00:00Z",
        },
    }
    result = asyncio.run(generate_answer(question, [source]))

    assert result.status == expected_status
    if expected_amount:
        assert f"{expected_amount} AZN" in result.answer
        assert "500" not in result.answer
        assert [citation.id for citation in result.citations] == [1]
    else:
        assert not result.citations

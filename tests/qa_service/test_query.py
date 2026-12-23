import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from qa_service import query


def test_history_keeps_three_most_recent_pairs_in_order():
    turns = [(f"Question {index}", "Answer") for index in range(5)]
    actual = query.bounded_history(turns)
    assert [turn["question"] for turn in actual] == [
        "Question 2",
        "Question 3",
        "Question 4",
    ]


def test_history_drops_older_pair_whole():
    turns = [("Older", " old" * 900), ("Newest", " new" * 500)]
    assert query.bounded_history(turns) == [
        {"question": "Newest", "answer": " new" * 500}
    ]


@pytest.mark.parametrize("question", ["Newest", "🔵" * 2000])
def test_history_trims_oversized_newest_pair_to_token_budget(question):
    history = query.bounded_history([(question, "тариф " * 900)])
    assert history
    assert history[0]["question"]
    if question == "Newest":
        assert history[0]["question"] == question
        assert 0 < len(history[0]["answer"]) < len("тариф " * 900)
    payload = json.dumps(history, ensure_ascii=False)
    assert (
        len(query.tiktoken.get_encoding("cl100k_base").encode_ordinary(payload))
        <= query.HISTORY_TOKENS
    )


@pytest.mark.parametrize("action", ["search_rewritten", "clarify"])
def test_query_decision_requires_nonempty_text(monkeypatch, action):
    call = AsyncMock(return_value=query.QueryDecision(action=action, text=" "))
    monkeypatch.setattr(query, "query_model", lambda: SimpleNamespace(ainvoke=call))

    with pytest.raises(ValueError, match="Invalid prepared query"):
        asyncio.run(
            query.prepare_query(
                "What is its fee?", [("What is Tam Visa?", "A debit card.")]
            )
        )
    system, human = call.await_args.args[0]
    assert isinstance(system, SystemMessage)
    assert isinstance(human, HumanMessage)
    assert json.loads(human.content)["question"] == "What is its fee?"

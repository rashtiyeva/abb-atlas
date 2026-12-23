import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

import tiktoken
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from qa_service.generation import chat_model

HISTORY_PAIRS = 3
HISTORY_TOKENS = 1200
SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "query.md").read_text(
    encoding="utf-8"
)


class QueryDecision(BaseModel):
    action: Literal["search_original", "search_rewritten", "clarify"]
    text: str | None


@lru_cache(maxsize=1)
def query_model():
    return chat_model(max_tokens=240).with_structured_output(
        QueryDecision, method="json_schema", strict=True
    )


def history_encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


def bounded_history(turns: list[tuple[str, str]]) -> list[dict[str, str]]:
    encoding = history_encoding()
    history = []
    for question, answer in reversed(turns[-HISTORY_PAIRS:]):
        turn = {"question": question, "answer": answer}
        candidate = [turn, *history]
        if (
            len(encoding.encode_ordinary(json.dumps(candidate, ensure_ascii=False)))
            <= HISTORY_TOKENS
        ):
            history = candidate
            continue
        if not history:
            for field in ("answer", "question"):
                tokens = encoding.encode_ordinary(turn[field])[:HISTORY_TOKENS]
                while tokens:
                    turn[field] = encoding.decode(tokens, errors="ignore")
                    size = len(
                        encoding.encode_ordinary(json.dumps([turn], ensure_ascii=False))
                    )
                    if size <= HISTORY_TOKENS:
                        return [turn]
                    tokens = tokens[: -max(1, size - HISTORY_TOKENS)]
                turn[field] = ""
        break
    return history


async def prepare_query(question: str, turns: list[tuple[str, str]]) -> QueryDecision:
    history = bounded_history(turns) if turns else []
    if not history:
        return QueryDecision(action="search_original", text=None)

    decision = await query_model().ainvoke(
        [
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(
                content=json.dumps(
                    {"question": question, "history": history}, ensure_ascii=False
                )
            ),
        ]
    )
    decision = QueryDecision.model_validate(decision)
    if decision.action == "search_original":
        return QueryDecision(action="search_original", text=None)
    text = (decision.text or "").strip()
    if not text or len(text) > 2000:
        raise ValueError("Invalid prepared query or clarification")
    return QueryDecision(action=decision.action, text=text)

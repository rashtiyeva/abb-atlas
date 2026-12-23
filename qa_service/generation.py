import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

DEFAULT_MODEL = "gpt-6.1-terra"
CITATION = re.compile(r"\[(\d+)\]")
SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "generation.md").read_text(
    encoding="utf-8"
)


class GeneratedAnswer(BaseModel):
    answer: str
    cited_source_ids: list[int]
    status: Literal["answered", "out_of_scope", "insufficient_evidence"]


class Citation(BaseModel):
    id: int
    chunk_id: str
    url: str
    title: str | None = None
    page_number: int | None = None
    captured_at: str | None = None


class GenerationResult(BaseModel):
    status: Literal[
        "answered", "out_of_scope", "insufficient_evidence", "needs_clarification"
    ]
    has_enough_evidence: bool
    answer: str
    citations: list[Citation] = Field(default_factory=list)


@lru_cache(maxsize=1)
def chat_model(max_tokens: int) -> ChatOpenAI:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", interpolate=False)
    return ChatOpenAI(
        model=os.getenv("OPENAI_GENERATION_MODEL") or DEFAULT_MODEL,
        use_responses_api=True,
        reasoning_effort="none",
        max_tokens=max_tokens,
        timeout=20.0,
        max_retries=0,
        store=False,
    )


@lru_cache(maxsize=1)
def answer_generator():
    return chat_model(max_tokens=600).with_structured_output(
        GeneratedAnswer, method="json_schema", strict=True
    )


async def generate_answer(
    question: str, hits: list[dict[str, Any]], *, search_question: str | None = None
) -> GenerationResult:
    if not question.strip():
        raise ValueError("Question must not be empty")

    evidence = []
    sources = {}
    for hit in hits:
        metadata = hit["metadata"]
        if not metadata.get("url") or not hit["text"].strip():
            continue
        source_id = len(evidence) + 1
        evidence.append(
            {
                "id": source_id,
                "text": hit["text"],
                "captured_at": metadata.get("captured_at"),
            }
        )
        sources[source_id] = Citation(
            id=source_id,
            chunk_id=hit["chunk_id"],
            url=metadata["url"],
            title=metadata.get("title"),
            page_number=metadata.get("page_number"),
            captured_at=metadata.get("captured_at"),
        )

    payload = {"question": question, "sources": evidence}
    if search_question is not None:
        payload["search_question"] = search_question
    response = await answer_generator().ainvoke(
        [
            ("system", SYSTEM_PROMPT),
            (
                "human",
                json.dumps(payload, ensure_ascii=False),
            ),
        ]
    )
    if not isinstance(response, GeneratedAnswer) or not response.answer.strip():
        raise ValueError("The model did not return an answer")

    answered = response.status == "answered"
    ids = list(dict.fromkeys(int(match) for match in CITATION.findall(response.answer)))
    if (
        set(ids) != set(response.cited_source_ids)
        or any(source_id not in sources for source_id in ids)
        or bool(ids) != answered
    ):
        raise ValueError("The answer contains invalid citations")

    return GenerationResult(
        status=response.status,
        has_enough_evidence=answered,
        answer=response.answer,
        citations=[sources[source_id] for source_id in ids],
    )

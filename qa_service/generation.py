import json
import os
import re
from datetime import UTC, datetime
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


class InvalidGenerationError(ValueError):
    pass


class InvalidCitationError(InvalidGenerationError):
    pass


class WebLookup(BaseModel):
    entity: Literal["ABB Bank", "ABB Invest", "ABB Innovation"]
    query: str
    requires_current_terms: bool
    include_indexed_evidence: bool


class GeneratedAnswer(BaseModel):
    answer: str
    cited_source_ids: list[int]
    status: Literal["answered", "out_of_scope", "insufficient_evidence"]
    web_lookup: WebLookup | None


class Citation(BaseModel):
    id: int
    chunk_id: str
    url: str
    title: str | None = None
    page_number: int | None = None
    captured_at: str | None = None
    source_type: Literal["rag", "web"] = "rag"


class GenerationResult(BaseModel):
    status: Literal[
        "answered", "out_of_scope", "insufficient_evidence", "needs_clarification"
    ]
    has_enough_evidence: bool
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    web_lookup: WebLookup | None = Field(default=None, exclude=True)

    @property
    def cited_source_route(self) -> Literal["rag", "web", "hybrid"] | None:
        kinds = {citation.source_type for citation in self.citations}
        if len(kinds) > 1:
            return "hybrid"
        return next(iter(kinds), None)


@lru_cache(maxsize=1)
def chat_model(max_tokens: int) -> ChatOpenAI:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", interpolate=False)
    return ChatOpenAI(
        model=os.getenv("OPENAI_GENERATION_MODEL") or DEFAULT_MODEL,
        use_responses_api=True,
        reasoning_effort="none",
        max_tokens=max_tokens,
        timeout=20.0,
        max_retries=1,
        store=False,
    )


@lru_cache(maxsize=1)
def answer_generator():
    return chat_model(max_tokens=600).with_structured_output(
        GeneratedAnswer, method="json_schema", strict=True
    )


async def generate_answer(
    question: str,
    hits: list[dict[str, Any]],
    *,
    search_question: str | None = None,
    allow_web_lookup: bool = True,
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
        source_type = "web" if metadata.get("source_type") == "web" else "rag"
        evidence.append(
            {
                "id": source_id,
                "text": hit["text"],
                "captured_at": metadata.get("captured_at"),
                "source_type": source_type,
                "effective_from": metadata.get("effective_from"),
                "effective_to": metadata.get("effective_to"),
                "published_only": metadata.get("published_only", False),
            }
        )
        sources[source_id] = Citation(
            id=source_id,
            chunk_id=hit["chunk_id"],
            url=metadata["url"],
            title=metadata.get("title"),
            page_number=metadata.get("page_number"),
            captured_at=metadata.get("captured_at"),
            source_type=source_type,
        )

    payload = {
        "question": question,
        "sources": evidence,
        "allow_web_lookup": allow_web_lookup,
    }
    if not allow_web_lookup:
        payload["as_of"] = datetime.now(UTC).date().isoformat()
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
        raise InvalidGenerationError("The model did not return an answer")

    answered = response.status == "answered"
    ids = list(dict.fromkeys(int(match) for match in CITATION.findall(response.answer)))
    if (
        set(ids) != set(response.cited_source_ids)
        or any(source_id not in sources for source_id in ids)
        or bool(ids) != answered
    ):
        raise InvalidCitationError("The answer contains invalid citations")

    return GenerationResult(
        status=response.status,
        has_enough_evidence=answered,
        answer=response.answer,
        citations=[sources[source_id] for source_id in ids],
        web_lookup=response.web_lookup
        if allow_web_lookup and response.status != "out_of_scope"
        else None,
    )

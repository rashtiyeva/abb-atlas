import re
from datetime import UTC, date, datetime

from qa_service.query import history_encoding

EVIDENCE_LIMIT = 5
HYBRID_WEB_LIMIT = 2
WEB_LIMIT = 3
EVIDENCE_TOKENS = 2800
PRIVATE_IDENTIFIER = re.compile(
    r"@|https?://|\b[A-Z]{2}\d{2}(?:[A-Z0-9]\s*){10,30}\b|"
    r"(?<!\d)(?:\d[\s-]?){8,}\d|"
    r"\b(?:pin|cvv|otp|password|пароль|şifrə)\s*(?::|=|is|код|budur)?\s*\d{3,}\b",
    re.IGNORECASE,
)


def public_web_query(original: str, entity: str, query: str) -> str | None:
    query = " ".join(query.split())
    if not query or len(query) > 180:
        return None
    if PRIVATE_IDENTIFIER.search(original) or PRIVATE_IDENTIFIER.search(query):
        return None
    return f"{entity} {query}"


def current_term_evidence(hits: list[dict], today: date | None = None) -> list[dict]:
    today = today or datetime.now(UTC).date()
    current = []
    for hit in hits:
        metadata = hit["metadata"]
        if metadata.get("published_only") is True and not (
            metadata.get("effective_from") or metadata.get("effective_to")
        ):
            current.append(hit)
            continue
        try:
            start = date.fromisoformat(metadata.get("effective_from") or "")
            end = metadata.get("effective_to")
            if start <= today and (
                end == "ongoing" or date.fromisoformat(end or "") >= today
            ):
                current.append(hit)
        except (TypeError, ValueError):
            continue
    return current


def select_evidence(rag: list[dict], web: list[dict]) -> list[dict]:
    selected = []
    seen = set()
    remaining = EVIDENCE_TOKENS
    encoding = history_encoding()
    web_documents = set()
    web_limit = HYBRID_WEB_LIMIT if rag else WEB_LIMIT
    for group, limit in ((web, web_limit), (rag, EVIDENCE_LIMIT)):
        for hit in group:
            if len(selected) >= EVIDENCE_LIMIT:
                break
            text = hit["text"].strip()
            url = hit["metadata"].get("url")
            document = hit["metadata"].get("document_url") or url
            if (
                group is web
                and document not in web_documents
                and len(web_documents) >= limit
            ):
                continue
            cost = len(encoding.encode_ordinary(text))
            if not text or not url or text in seen or cost > remaining:
                continue
            selected.append(hit)
            seen.add(text)
            remaining -= cost
            if group is web:
                web_documents.add(document)
    return selected

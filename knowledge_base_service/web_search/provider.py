import logging
import os
import re
from datetime import date
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from openai import AsyncOpenAI

logger = logging.getLogger("uvicorn.error")

BANK_DOMAIN = "abb-bank.az"
MAX_WEB_PAGES = 3
TERM_PERIOD = re.compile(
    r"^EFFECTIVE (\d{4}-\d{2}-\d{2}) TO (\d{4}-\d{2}-\d{2}|ONGOING)\s*\|\s*"
)


class WebSearchIncompleteError(Exception):
    pass


SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "web_search.md").read_text(
    encoding="utf-8"
)


def domains_for(question: str) -> tuple[str, ...]:
    domains = [BANK_DOMAIN]
    if re.search(r"\babb[\s-]+[iİ]nvest|\babbinvest", question, re.IGNORECASE):
        domains.append("abbinvest.az")
    if re.search(
        r"\babb[\s-]+(?:innovation|innovasiya|tech)|\babbinnovation",
        question,
        re.IGNORECASE,
    ):
        domains.append("abbinnovation.az")
    return tuple(domains)


def canonical_url(url: str, domains: tuple[str, ...]) -> str | None:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (
            parts.scheme != "https"
            or parts.username is not None
            or parts.port not in (443, None)
            or not any(
                host == domain or host.endswith("." + domain) for domain in domains
            )
        ):
            return None
    except ValueError:
        return None
    return urlunsplit(
        (
            "https",
            host.removeprefix("www."),
            parts.path.rstrip("/") or "/",
            parts.query,
            "",
        )
    )


def extract_hits(output: list[dict], domains: tuple[str, ...]) -> list[dict]:
    hits = {}
    documents = set()
    for item in output:
        if item.get("type") != "message":
            continue
        for content in item.get("content", []):
            if content.get("type") != "output_text":
                continue
            text = content["text"]
            annotations = [
                annotation
                for annotation in content.get("annotations", [])
                if annotation.get("type") == "url_citation"
            ]
            for line in re.finditer(r"[^\r\n]+", text):
                cited = [
                    annotation
                    for annotation in annotations
                    if line.start()
                    <= annotation["start_index"]
                    < annotation["end_index"]
                    <= line.end()
                ]
                if len(cited) != 1:
                    continue
                citation = cited[0]
                url = citation["url"]
                document = canonical_url(url, domains)
                if document is None or (
                    document not in documents and len(documents) >= MAX_WEB_PAGES
                ):
                    continue
                anchor = urlsplit(url).fragment
                key = f"{document}#{anchor}" if anchor else document
                finding = (
                    text[line.start() : citation["start_index"]]
                    + text[citation["end_index"] : line.end()]
                ).strip(" -*()")
                period = TERM_PERIOD.match(finding)
                effective = {}
                if finding.startswith("PUBLISHED |"):
                    finding = finding.removeprefix("PUBLISHED |").strip()
                    effective["published_only"] = True
                elif period:
                    start, end = period.groups()
                    try:
                        start_date = date.fromisoformat(start)
                        if end != "ONGOING" and date.fromisoformat(end) < start_date:
                            continue
                    except ValueError:
                        continue
                    finding = finding[period.end() :].strip()
                    effective = {
                        "effective_from": start,
                        "effective_to": end.casefold(),
                    }
                if not finding or len(finding) > 1200:
                    continue
                documents.add(document)
                finding_key = (
                    key,
                    effective.get("effective_from"),
                    effective.get("effective_to"),
                    effective.get("published_only"),
                )
                if finding_key not in hits:
                    hits[finding_key] = {
                        "chunk_id": sha256(repr(finding_key).encode()).hexdigest(),
                        "text": finding,
                        "metadata": {
                            "url": url,
                            "document_url": document,
                            **effective,
                            "title": citation.get("title"),
                            "source_type": "web",
                        },
                    }
                elif (
                    finding not in hits[finding_key]["text"]
                    and len(hits[finding_key]["text"]) + len(finding) <= 1200
                ):
                    hits[finding_key]["text"] += "\n" + finding
    return list(hits.values())


async def web_search(question: str, client: AsyncOpenAI) -> list[dict]:
    domains = domains_for(question)
    response = await client.responses.create(
        model=os.getenv("OPENAI_GENERATION_MODEL") or "gpt-6.1-terra",
        service_tier="fast",
        instructions=SYSTEM_PROMPT,
        input=question,
        tools=[{"type": "web_search", "filters": {"allowed_domains": list(domains)}}],
        tool_choice="required",
        max_tool_calls=2,
        max_output_tokens=600,
        reasoning={"effort": "none"},
        store=False,
    )
    output = response.model_dump()["output"]
    calls = [item for item in output if item.get("type") == "web_search_call"]
    logger.info(
        "Hosted web search status=%s tool_calls=%d", response.status, len(calls)
    )
    if response.status != "completed" or any(
        part.get("type") == "refusal"
        for item in output
        if item.get("type") == "message"
        for part in item.get("content", [])
    ):
        raise WebSearchIncompleteError("Hosted web search did not complete")
    return extract_hits(output, domains)

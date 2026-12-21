import re
from itertools import groupby
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import tiktoken

MIN_TOKENS = 150
TARGET = 400
MAX_TOKENS = 600
TABLE_LIMIT = 1100
OVERLAP = 60
CURRENCIES = {"AZN", "USD", "EUR", "GBP", "RUB", "TRY"}

ENCODING = tiktoken.get_encoding("cl100k_base")
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+)$")
SEPARATOR = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$")


def tokens(text):
    return len(ENCODING.encode_ordinary(text))


def _prefix(text, budget):
    ids = ENCODING.encode_ordinary(text)
    if len(ids) <= budget:
        return text
    while budget:
        try:
            return ENCODING.decode(ids[:budget], errors="strict")
        except UnicodeDecodeError:
            budget -= 1
    raise ValueError("Token budget too small")


def _split_long(text, context, overlap):
    budget = MAX_TOKENS - tokens(context) - 4
    while tokens(text) > budget:
        part = _prefix(text, min(TARGET, budget))
        breaks = [m.end() for m in re.finditer(r"\n\s*\n|[.!?]\s+", part)]
        if breaks and breaks[-1] >= len(part) // 2:
            part = part[: breaks[-1]]
        elif part.rfind(" ") > len(part) // 2:
            part = part[: part.rfind(" ") + 1]
        yield part.strip()
        start = len(part)
        if overlap and tokens(part) > overlap * 2:
            cut = _prefix(part, tokens(part) - overlap)
            start = len(cut)
        text = text[start:].strip()
    if text:
        yield text


def _blocks(markdown):
    lines = markdown.split("\n")
    headings = {}
    pending = []
    unused_heading = False
    i = 0
    while i < len(lines):
        heading = HEADING.match(lines[i])
        table = (
            i + 1 < len(lines) and "|" in lines[i] and SEPARATOR.fullmatch(lines[i + 1])
        )
        if (heading or table) and pending:
            yield "text", tuple(headings.values()), "\n".join(pending).strip()
            pending.clear()
        if heading:
            level = len(heading[1])
            if unused_heading and level <= max(headings):
                yield "text", tuple(headings.values()), ""
            unused_heading = True
            headings = {k: v for k, v in headings.items() if k < level}
            headings[level] = heading[2].strip()
        elif table:
            unused_heading = False
            end = i + 2
            while end < len(lines) and lines[end].strip().startswith("|"):
                end += 1
            yield "table", tuple(headings.values()), lines[i:end]
            i = end
            continue
        elif lines[i].strip() or pending:
            if lines[i].strip():
                unused_heading = False
            pending.append(lines[i])
        i += 1
    if unused_heading:
        yield "text", tuple(headings.values()), ""
    elif pending:
        yield "text", tuple(headings.values()), "\n".join(pending).strip()


def _units(markdown, title):
    for kind, path, content in _blocks(markdown):
        if path and path[0] == title and (content or len(path) > 1):
            path = path[1:]
        if path and path[-1] in CURRENCIES and len(path) > 1:
            path = path[-1:]
        if kind == "table":
            yield kind, path, content
        elif path and content and path[-1].strip("* ").endswith("?"):
            parent = path[:-1] if len(path) > 1 and "faq" in path[-2].lower() else ()
            yield "faq", parent, path[-1] + "\n" + content
        elif path and (tokens(content) > TARGET or path[-1] in CURRENCIES):
            yield kind, path, content
        elif len(path) > 1:
            yield kind, path[:-1], (path[-1] + "\n" + content).strip()
        elif content or path:
            yield kind, (), "\n".join([*path, content]).strip()


def _pack_text(items, context, kind):
    budget = MAX_TOKENS - tokens(context) - 4
    current = ""
    for item in items:
        if tokens(item) > budget:
            if current:
                yield current
                current = ""
            if kind == "faq":
                question, _, answer = item.partition("\n")
                if tokens(question) > 200:
                    yield from _split_long(item, context, 0)
                    continue
                for piece in _split_long(answer, context + "\n" + question, 0):
                    yield question + "\n" + piece
            else:
                yield from _split_long(item, context, OVERLAP)
            continue
        combined = (current + "\n\n" + item).strip()
        if current and (
            tokens(combined) > budget
            or (tokens(current) >= TARGET and tokens(item) >= MIN_TOKENS)
        ):
            yield current
            current = item
        else:
            current = combined
    if current:
        yield current


def _table_parts(lines, context, pdf):
    header, separator, *rows = lines
    first = re.split(r"(?<!\\)\|", header.strip().removeprefix("|").removesuffix("|"))
    has_header = not pdf or (
        len(first) > 1
        and all(c.strip() for c in first)
        and tokens(header) < 80
        and not re.match(r"^\s*\d", first[0])
    )
    if not has_header and tokens(context + "\n".join(lines)) <= MAX_TOKENS:
        yield "\n".join(lines), 1, len(rows) + 1
        return
    if not has_header:
        rows.insert(0, header)
        header = "| " + " | ".join([""] * len(first)) + " |"
    prefix = header + "\n" + separator + "\n"
    if tokens(context + prefix) >= TABLE_LIMIT - 10:
        rows = [lines[0], *lines[2:]]
        prefix = ""
    if not rows:
        yield prefix.strip(), 0, 0
        return
    start = 1
    group = []
    for i, row in enumerate(rows, 1):
        if group and tokens(context + prefix + "\n".join([*group, row])) > MAX_TOKENS:
            yield prefix + "\n".join(group), start, i - 1
            start = i
            group = []
        if tokens(context + prefix + row) > TABLE_LIMIT:
            cells = re.split(
                r"(?<!\\)\|", row.strip().removeprefix("|").removesuffix("|")
            )
            longest = max(range(len(cells)), key=lambda n: tokens(cells[n]))
            value = cells[longest]
            cells[longest] = ""
            skeleton = "|" + "|".join(cells) + "|"
            budget = TABLE_LIMIT - tokens(context + prefix + skeleton) - 8
            if budget < 32:
                for piece in _split_long(row, "", 0):
                    yield piece, i, i
            else:
                while value:
                    part = _prefix(value, budget)
                    cells[longest] = part
                    yield prefix + "|" + "|".join(cells) + "|", i, i
                    value = value[len(part) :]
            start = i + 1
        else:
            group.append(row)
    if group:
        yield prefix + "\n".join(group), start, len(rows)


def _is_html_boilerplate(body: str) -> bool:
    body = body.strip()
    return bool(
        re.fullmatch(r"Latest campaigns|\u018fn son kampaniyalar", body, re.IGNORECASE)
        or (
            body.startswith("* Topic:")
            and re.fullmatch(r"(?:\* (?:Topic|Views|Author):\s+[^\n]+\s*)+", body)
        )
    )


def chunk_document(doc):
    pdf = doc.get("source_type") == "pdf"
    if doc.get("status") == "no_text":
        return
    source = doc.get("url") or doc.get("file") or doc["doc_id"]
    doc_id = doc.get("doc_id") or str(uuid5(NAMESPACE_URL, source))
    title = doc.get("title") or Path(source).stem.replace("_", " ")
    page = doc.get("page_number")
    metadata = {
        key: doc[key]
        for key in (
            "url",
            "file",
            "language",
            "page_key",
            "captured_at",
            "page_number",
            "parents",
            "breadcrumbs",
            "content_hash",
            "potentially_missing_sections",
        )
        if key in doc
    }
    metadata.update(doc_id=doc_id, title=title, source_type="pdf" if pdf else "html")
    index = 0
    units = _units(doc["content_markdown"], title)
    for number, ((kind, path), group) in enumerate(groupby(units, key=lambda x: x[:2])):
        context = " > ".join([_prefix(title, 70), *path])
        if tokens(context) > 180:
            context = _prefix(title, 70) + " > " + _prefix(path[-1], 100)
        context += "\n\n"
        if kind == "table":
            parts = (
                (text, {"row_start": a, "row_end": b, "table_index": t})
                for t, (_, _, lines) in enumerate(group)
                for text, a, b in _table_parts(lines, context, pdf)
            )
        else:
            parts = (
                (text, {})
                for text in _pack_text((v for _, _, v in group), context, kind)
            )
        for body, extra in parts:
            if path and path[-1] in CURRENCIES:
                extra["currency"] = path[-1]
            text = context + body
            parent = f"{doc_id}/{page}/{number}/{extra.get('table_index', '')}"
            count = tokens(text)
            if (
                not pdf
                and kind == "text"
                and count < MIN_TOKENS
                and _is_html_boilerplate(body)
            ):
                continue
            if count > (TABLE_LIMIT if kind == "table" else MAX_TOKENS):
                raise ValueError(f"Chunk exceeds token limit in {source}")
            yield {
                "chunk_id": str(uuid5(NAMESPACE_URL, f"{doc_id}/{page}/{index}")),
                "text": text,
                "metadata": dict(
                    metadata,
                    content_type=kind,
                    chunk_index=index,
                    parent_id=str(uuid5(NAMESPACE_URL, parent)),
                    section=" > ".join(path),
                    token_count=count,
                    **extra,
                ),
            }
            index += 1

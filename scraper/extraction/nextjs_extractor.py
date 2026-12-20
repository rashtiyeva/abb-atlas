import json
import re

from bs4 import BeautifulSoup, Tag

from scraper.processing.cleaner import clean_dom


def _page_sections(payload: str, page_key: str):
    decoder = json.JSONDecoder()
    for match in re.finditer(r'\{"dehydratedAt":', payload):
        try:
            query, _ = decoder.raw_decode(payload, match.start())
            if query.get("queryKey") != ["strapi", "page", page_key.strip("/")]:
                continue
            page = query["state"]["data"]["data"][0]
            return page["sections"]
        except (ValueError, KeyError, IndexError, TypeError, RecursionError):
            continue
    return []


def _items(values):
    if not isinstance(values, list):
        return []
    return [v for v in values if isinstance(v, dict)]


def extract_nextjs(soup: BeautifulSoup, page_key: str):
    chunks = []
    for script in soup.find_all("script"):
        text = (script.string or "").strip()
        if not text.startswith("self.__next_f.push("):
            continue
        try:
            part, _ = json.JSONDecoder().raw_decode(text, len("self.__next_f.push("))
        except (ValueError, RecursionError):
            continue
        if (
            isinstance(part, list)
            and len(part) == 2
            and part[0] == 1
            and isinstance(part[1], str)
        ):
            chunks.append(part[1])

    payload = "".join(chunks)
    sections = _items(_page_sections(payload, page_key))
    if not sections:
        return []

    raw = payload.encode("utf-8")
    refs = {}
    for m in re.finditer(rb"([0-9a-f]+):T([0-9a-f]+),", raw):
        end = m.end() + int(m[2], 16)
        if end <= len(raw):
            refs["$" + m[1].decode()] = raw[m.end() : end].decode(
                "utf-8", errors="replace"
            )

    def resolve(value):
        if not isinstance(value, str):
            return ""
        return refs.get(value, "") if re.fullmatch(r"\$[0-9a-f]+", value) else value

    blocks = []
    for section in sections:
        for tab in _items(section.get("tabs")):
            triggers = _items(tab.get("trigger"))
            label = resolve(triggers[0].get("title")) if triggers else ""
            for block in _items(tab.get("content")):
                for group in _items(block.get("groups")):
                    for item in _items(group.get("items")):
                        question = resolve(item.get("trigger")).strip()
                        answer = resolve(item.get("content"))
                        if question and answer:
                            blocks.append(("faq", question, answer))
                for item in _items(block.get("content")):
                    html = resolve(item.get("body"))
                    if "<table" in html.lower():
                        blocks.append(("table", label, html))
                for term in _items(block.get("terms")):
                    name = resolve(term.get("label"))
                    value = resolve(term.get("term"))
                    if name and value:
                        blocks.append(("term", name, value))
    return blocks


def _text(tag: Tag) -> str:
    return " ".join(tag.get_text(" ", strip=True).split())


def _cells(table: Tag):
    return tuple(_text(cell) for cell in table.select("th, td"))


def merge_nextjs(body: Tag, blocks) -> None:
    if not blocks:
        return
    existing = _text(body)
    tables = {_cells(t): t for t in body.find_all("table")}
    seen = set()
    for kind, label, html in blocks:
        fragment = BeautifulSoup(html, "html.parser")
        clean_dom(fragment)
        text = _text(fragment)
        if not text or (kind, label, text) in seen:
            continue
        seen.add((kind, label, text))
        if kind == "table":
            for table in fragment.find_all("table"):
                original = tables.pop(_cells(table), None)
                if original is not None:
                    original.decompose()
            if not _text(fragment):
                continue
        elif label in existing and text in existing:
            continue
        if label:
            heading = fragment.new_tag("h3")
            heading.string = label
            body.append(heading)
        body.extend(list(fragment.contents))
        body.append("\n")

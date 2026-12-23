import json
import re
from html import escape

from bs4 import BeautifulSoup, Tag

from knowledge_base_service.scraper.processing.cleaner import clean_dom


def _queries(payload: str):
    decoder = json.JSONDecoder()
    for match in re.finditer(r'\{"dehydratedAt":', payload):
        try:
            query, _ = decoder.raw_decode(payload, match.start())
            yield query["queryKey"], query["state"]["data"]
        except (ValueError, KeyError, TypeError, RecursionError):
            continue


def _table(headers, rows):
    def row(values, tag):
        cells = "".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in values)
        return f"<tr>{cells}</tr>"

    return (
        "<table>"
        + row(headers, "th")
        + "".join(row(r, "td") for r in rows)
        + "</table>"
    )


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
    sections = []
    extra = {}
    for key, data in _queries(payload):
        if key == ["strapi", "page", page_key.strip("/")] and isinstance(data, dict):
            pages = _items(data.get("data"))
            if pages:
                sections = _items(pages[0].get("sections"))
        elif key == ["strapi", "awards"]:
            extra["awards"] = _items(data)
        elif key in (
            ["cashback", "fayda-max-faq"],
            ["cashback", "fayda-max-tiers"],
            ["allCurrencies"],
        ) and isinstance(data, dict):
            extra[key[-1]] = data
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

    def add_faq(block):
        for group in _items(block.get("groups")):
            for item in _items(group.get("items")):
                question = resolve(item.get("trigger")).strip()
                answer = resolve(item.get("content"))
                if question and answer:
                    blocks.append(("faq", question, answer))

    for section in sections:
        add_faq(section)
        component = section.get("__component")
        if component == "ui-sections.fayda-max-faq":
            for group in _items(extra.get("fayda-max-faq", {}).get("faqGroups")):
                for item in _items(group.get("questions")):
                    question = resolve(item.get("question")).strip()
                    answer = resolve(item.get("answer"))
                    if question and answer:
                        blocks.append(("faq", question, answer))
        if component == "ui-sections.key-indicators" and isinstance(
            section.get("table"), dict
        ):
            for year, values in section["table"].items():
                if isinstance(values, dict) and values:
                    blocks.append(
                        (
                            "tab",
                            year,
                            _table([section.get("title") or "", year], values.items()),
                        )
                    )
        for tab in _items(section.get("tabs")):
            triggers = _items(tab.get("trigger"))
            label = resolve(triggers[0].get("title")) if triggers else ""
            for block in _items(tab.get("content")):
                add_faq(block)
                for item in _items(block.get("content")):
                    html = resolve(item.get("body"))
                    if "<table" in html.lower():
                        blocks.append(("table", label, html))
                for term in _items(block.get("terms")):
                    name = resolve(term.get("label"))
                    value = resolve(term.get("term"))
                    if name and value:
                        blocks.append(("term", name, value))
    for tier in _items(extra.get("fayda-max-tiers", {}).get("tiers")):
        rewards = []
        for reward in _items(tier.get("rewards")):
            parts = [
                resolve(reward.get(k)) for k in ("title", "subtitle", "description")
            ]
            rewards.append("<p>" + " ".join(dict.fromkeys(parts)) + "</p>")
        blocks.append(("tab", tier.get("type"), "".join(rewards)))

    for award in _items(extra.get("awards")):
        title = resolve(award.get("title"))
        description = resolve(award.get("description")).strip()
        blocks.append(
            ("tab", str(award.get("year")), f"<p>{title}</p><p>{description}</p>")
        )

    rates = {}
    for currency in _items(extra.get("allCurrencies", {}).get("data")):
        for rate in _items(currency.get("rates")):
            details = rate.get("details") or {}
            keys = (
                ["midRate"]
                if rate.get("type") == "STANDARD"
                else ["buyRate", "saleRate"]
            )
            values = [(details.get(k) or {}).get("current") for k in keys]
            if all(isinstance(v, (int, float)) for v in values):
                rates.setdefault(rate.get("type"), []).append(
                    [currency.get("currency"), details.get("rateDate"), *values]
                )
    for kind, rows in rates.items():
        headers = (
            ["Valyuta", "Tarix", "AMB"]
            if kind == "STANDARD"
            else ["Valyuta", "Tarix", "Alış", "Satış"]
        )
        blocks.append(("tab", kind, _table(headers, rows)))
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
    questions = {_text(t): t for t in body.select('button[aria-expanded="false"]')}
    tabs = {
        tab["aria-controls"].split("-content-")[-1]: tab
        for tab in body.select('[role="tab"][aria-selected="false"][aria-controls]')
    }
    seen = set()
    for kind, label, html in blocks:
        if kind == "tab" and label not in tabs:
            continue
        fragment = BeautifulSoup(html, "html.parser")
        clean_dom(fragment)
        text = _text(fragment)
        if not text or (kind, label, text) in seen:
            continue
        seen.add((kind, label, text))
        if kind == "faq":
            label = " ".join(label.split())
        if kind == "faq" and label in questions:
            button = questions[label]
            target = body.find(id=button.get("aria-controls", ""))
            if target is None:
                target = button.find_parent("h3") or button
                target.insert_after(fragment)
                del button["aria-expanded"]
            elif not _text(target):
                target.extend(list(fragment.contents))
            continue
        if kind == "tab":
            tab = tabs[label]
            target = body.find(id=tab["aria-controls"])
            if target is None:
                target = body.new_tag("div", id=tab["aria-controls"])
                body.append(target)
            if not _text(target):
                heading = body.new_tag("h3")
                heading.string = _text(tab)
                target.append(heading)
            target.extend(list(fragment.contents))
            continue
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

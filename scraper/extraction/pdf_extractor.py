import json
from bisect import bisect_right
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

import pdfplumber
from pdfminer.pdfexceptions import PDFException
from pdfplumber.utils import extract_text
from pdfplumber.utils.exceptions import PdfminerException

from scraper.processing.normalizer import normalize_markdown


def _table_markdown(rows):
    def cell(value):
        text = normalize_markdown(value or "").strip()
        return (
            escape(text, quote=False)
            .replace("\\", "\\\\")
            .replace("|", r"\|")
            .replace("\n", "<br>")
        )

    width = max(len(row) for row in rows)
    lines = []
    for row in rows:
        values = [cell(value) for value in row]
        values.extend([""] * (width - len(row)))
        lines.append("| " + " | ".join(values) + " |")
    lines.insert(1, "| " + " | ".join(["---"] * width) + " |")
    return "\n".join(lines)


def _page_content(page):
    tables = sorted(page.find_tables(), key=lambda t: (t.bbox[1], t.bbox[0]))
    rows = []
    populated = []
    for table in tables:
        cells = table.extract()
        if any(value and value.strip() for row in cells for value in row):
            populated.append(table)
            rows.append(cells)
    tables = populated
    if not tables:
        return normalize_markdown(page.extract_text()).strip(), []
    tops = [table.bbox[1] for table in tables]
    groups = [[] for _ in range(len(tables) + 1)]

    for char in page.chars:
        x = (char["x0"] + char["x1"]) / 2
        y = (char["top"] + char["bottom"]) / 2
        if any(
            left <= x < right and top <= y < bottom
            for table in tables
            for left, top, right, bottom in table.cells
        ):
            continue
        groups[bisect_right(tops, y)].append(char)

    blocks = []
    for index, chars in enumerate(groups):
        if chars:
            blocks.append(extract_text(chars).strip())
        if index < len(rows):
            blocks.append(_table_markdown(rows[index]))
    return normalize_markdown("\n\n".join(blocks)).strip(), rows


def extract_pdf(
    path: Path,
    output: Path,
    url: str | None = None,
    *,
    captured_at: str | None = None,
    parents: list[dict] | None = None,
) -> int:
    """Write one JSONL record per page, with Markdown and structured table cells."""
    if path.resolve() == output.resolve():
        raise ValueError("Output must differ from the PDF input")

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with (
            pdfplumber.open(path) as pdf,
            NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=output.parent, delete=False
            ) as file,
        ):
            temporary = Path(file.name)
            count = 0
            for page in pdf.pages:
                markdown, tables = _page_content(page)
                record = {
                    "source_type": "pdf",
                    "file": path.name,
                    "url": url,
                    "page_number": page.page_number,
                    "content_markdown": markdown,
                    "tables": tables,
                    "captured_at": captured_at,
                    "parents": parents or [],
                    "status": "ok" if page.chars and markdown else "no_text",
                }
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
                page.close()
                count += 1
            if not count:
                raise ValueError("PDF contains no pages")
        temporary.replace(output)
        return count
    except (PDFException, PdfminerException) as exc:
        raise ValueError(f"Cannot read PDF {path.name}: {exc}") from exc
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)

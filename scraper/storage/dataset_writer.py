import json
from collections.abc import Iterable
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from scraper.models import DeduplicatedPage

SCHEMA_VERSION = "1.0"


def to_dataset_record(
    item: DeduplicatedPage,
) -> dict[str, object]:
    document = item.document

    return {
        "schema_version": SCHEMA_VERSION,
        "doc_id": sha256(
            document.page.url.encode("utf-8")
        ).hexdigest(),
        "url": document.page.url,
        "page_key": document.page.page_key,
        "language": document.page.language.value,
        "title": document.title,
        "breadcrumbs": list(document.breadcrumbs),
        "content_markdown": document.content_markdown,
        "sitemap_lastmod": document.page.sitemap_lastmod,
        "captured_at": (
            document.captured_at.isoformat()
            if document.captured_at
            else None
        ),
        "content_hash": item.content_hash,
        "pdf_links": list(document.pdf_links),
        "duplicate_urls": list(item.duplicate_urls),
        "potentially_missing_sections": document.potentially_missing_sections,
    }


def write_dataset(
    documents: Iterable[DeduplicatedPage],
    output_path: Path,
) -> int:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    temporary_path: Path | None = None
    count = 0

    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=output_path.parent,
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary_path = Path(file.name)

            for document in documents:
                record = to_dataset_record(document)

                file.write(
                    json.dumps(record, ensure_ascii=False) + "\n"
                )

                count += 1

        temporary_path.replace(output_path)

    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return count
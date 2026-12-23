import json
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from knowledge_base_service.scraper.models import (
    DeduplicatedPage,
    DiscoveredPage,
    ExtractedPage,
    Language,
)
from knowledge_base_service.scraper.processing.deduplicator import (
    calculate_content_hash,
)
from knowledge_base_service.scraper.storage.dataset_writer import (
    SCHEMA_VERSION,
    to_dataset_record,
    write_dataset,
)


def make_item(captured_at=None) -> DeduplicatedPage:
    page = DiscoveredPage(
        url="https://abb-bank.az/az/page",
        language=Language.AZ,
        page_key="/page",
        sitemap_lastmod="2026-01-02",
    )
    document = ExtractedPage(
        page=page,
        title="Kredit",
        content_markdown="# Kredit\n\n3.5% faizi",
        captured_at=captured_at,
        breadcrumbs=("Ana səhifə", "Kredit"),
        pdf_links=("https://abb-bank.az/docs/terms.pdf",),
        potentially_missing_sections=1,
    )
    return DeduplicatedPage(
        document=document,
        content_hash=calculate_content_hash(document.content_markdown),
        duplicate_urls=("https://abb-bank.az/en/duplicate",),
    )


def test_writes_valid_jsonl_with_consistent_schema_and_unicode(tmp_path):
    output_path = tmp_path / "nested" / "dataset.jsonl"

    count = write_dataset([make_item()], output_path)
    lines = output_path.read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]

    assert count == 1
    assert len(records) == 1
    assert records[0]["schema_version"] == SCHEMA_VERSION
    assert records[0]["title"] == "Kredit"
    assert records[0]["breadcrumbs"] == ["Ana səhifə", "Kredit"]
    assert records[0]["content_markdown"] == "# Kredit\n\n3.5% faizi"
    assert "\\u" not in lines[0]
    assert set(records[0]) == set(to_dataset_record(make_item()))


def test_record_has_deterministic_ids_hashes_and_optional_fields():
    item = make_item()
    record = to_dataset_record(item)
    second_record = to_dataset_record(make_item())

    assert (
        record["doc_id"] == sha256(item.document.page.url.encode("utf-8")).hexdigest()
    )
    assert record["content_hash"] == calculate_content_hash(
        item.document.content_markdown
    )
    assert record == second_record
    assert record["captured_at"] is None
    assert record["sitemap_lastmod"] == "2026-01-02"


def test_serializes_timestamp_and_empty_optional_collections():
    timestamp = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    item = make_item(timestamp)
    item = DeduplicatedPage(
        document=ExtractedPage(
            page=item.document.page,
            title=item.document.title,
            content_markdown=item.document.content_markdown,
            captured_at=timestamp,
        ),
        content_hash=item.content_hash,
    )

    record = to_dataset_record(item)

    assert record["captured_at"] == timestamp.isoformat()
    assert record["breadcrumbs"] == []
    assert record["pdf_links"] == []
    assert record["duplicate_urls"] == []


def test_failed_write_preserves_existing_output_and_cleans_temporary_file(
    tmp_path,
):
    output_path = tmp_path / "dataset.jsonl"
    original = b"existing dataset\n"
    output_path.write_bytes(original)

    def broken_items():
        yield make_item()
        raise RuntimeError("synthetic serialization failure")

    with pytest.raises(RuntimeError, match="synthetic serialization failure"):
        write_dataset(broken_items(), output_path)

    assert output_path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [output_path]

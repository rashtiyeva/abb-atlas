from itertools import pairwise

from knowledge_base_service.rag.chunking import chunk_document, tokens


def chunks(markdown, **fields):
    return list(
        chunk_document(
            dict(doc_id="a", title="Deposit", content_markdown=markdown, **fields)
        )
    )


def test_faq_keeps_related_pairs_and_context():
    result = chunks("# Deposit\n## FAQ\n### When?\nToday.\n### Where?\nOnline.")
    assert len(result) == 1
    assert result[0]["metadata"]["content_type"] == "faq"
    assert result[0]["text"] == "Deposit > FAQ\n\nWhen?\nToday.\n\nWhere?\nOnline."


def test_long_unicode_text_overlaps_without_broken_characters():
    text = " ".join(f"\u018fman\u0259t{i}." for i in range(500))
    result = chunks(text)
    assert len(result) > 1
    for item in result:
        assert tokens(item["text"]) == item["metadata"]["token_count"] <= 600
        assert "\ufffd" not in item["text"]
    for left, right in pairwise(result):
        assert left["text"].split()[-1] in right["text"]
    combined = " ".join(item["text"] for item in result)
    assert all(word in combined for word in text.split())


def test_currency_and_rows_survive_table_split():
    header = "| Term | Rate |\n| --- | --- |"
    rows = [f"| {i} months | {i}% |" for i in range(100)]
    result = chunks("## Insurance\n### AZN\n" + header + "\n" + "\n".join(rows))
    assert len(result) > 1
    assert {r["metadata"]["table_index"] for r in result} == {0}
    assert all(
        r["metadata"]["currency"] == "AZN" and header in r["text"] for r in result
    )
    assert all(r["metadata"]["token_count"] <= 600 for r in result)
    assert result[0]["metadata"]["row_start"] == 1
    assert result[-1]["metadata"]["row_end"] == 100
    assert [
        line for r in result for line in r["text"].splitlines() if "months" in line
    ] == rows


def test_pdf_long_rows_and_stable_identifiers():
    header = "| Code | Description |\n| --- | --- |\n"
    for length in (750, 1120, 1600):
        table = header + "| ABC |" + " bank" * length + " |"
        result = chunks(table, source_type="pdf", page_number=3)
        assert len(result) == (1 if length == 750 else 2)
        assert sum(r["text"].count("bank") for r in result) == length
        for item in result:
            assert "ABC" in item["text"] and "Description" in item["text"]
            assert item["metadata"]["token_count"] <= 1100
        assert result == chunks(table, source_type="pdf", page_number=3)
        assert (
            result[0]["chunk_id"]
            != chunks(table, source_type="pdf", page_number=4)[0]["chunk_id"]
        )


def test_empty_pages_and_short_sections():
    assert not chunks("", status="no_text")
    result = chunks("## Details\nAvailable online.\n## Eligibility\nResidents.")
    assert len(result) == 1
    assert "Details" in result[0]["text"] and "Eligibility" in result[0]["text"]


def test_skip_standalone_html_boilerplate_before_indexing():
    assert not chunks("Latest campaigns")
    assert not chunks("Ən son kampaniyalar")
    assert not chunks("* Topic:\n  Loan\n* Views:\n  6380")
    assert chunks("Latest campaigns\n\nLoan fee is zero.")
    assert chunks("Latest campaigns", source_type="pdf")
    faq = chunks("## FAQ\n### What is new?\nLatest campaigns")
    assert faq[0]["metadata"]["content_type"] == "faq"

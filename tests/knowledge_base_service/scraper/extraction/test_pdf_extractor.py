from types import SimpleNamespace

from knowledge_base_service.scraper.extraction import pdf_extractor


def test_table_is_inserted_once_between_paragraphs(monkeypatch):
    rows = [["Term", "Rate"], ["6 | 12", "7%\n8%"], ["Total", None]]
    table = SimpleNamespace(
        bbox=(0, 10, 80, 40),
        cells=[(0, 10, 80, 40)],
        extract=lambda: rows,
    )
    chars = [
        {"text": text, "x0": 1, "x1": 2, "top": top, "bottom": top + 1}
        for text, top in [("Before", 1), ("Term", 12), ("After", 50)]
    ]
    page = SimpleNamespace(chars=chars, find_tables=lambda: [table])
    monkeypatch.setattr(
        pdf_extractor, "extract_text", lambda group: "".join(c["text"] for c in group)
    )

    markdown, tables = pdf_extractor._page_content(page)

    assert tables == [rows]
    assert markdown == (
        "Before\n\n"
        "| Term | Rate |\n"
        "| --- | --- |\n"
        "| 6 \\| 12 | 7%<br>8% |\n"
        "| Total |  |\n\n"
        "After"
    )


def test_empty_grid_preserves_page_text():
    grid = SimpleNamespace(
        bbox=(0, 0, 20, 20), extract=lambda: [[None, "  "], ["", None]]
    )
    page = SimpleNamespace(find_tables=lambda: [grid], extract_text=lambda: "Terms")
    assert pdf_extractor._page_content(page) == ("Terms", [])

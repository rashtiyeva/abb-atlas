import json

from knowledge_base_service.scraper.crawling.pdfs import discover_pdfs


def test_pdf_sources_and_duplicate_links(tmp_path):
    pdf = "https://cdn.abb-bank.az/card.pdf"
    manifest = {
        "https://abb-bank.az/ferdi/card": {"file": "az.html"},
        "https://abb-bank.az/ru/ferdi/card": "ru.html",
    }
    (tmp_path / "archive.json").write_text(json.dumps(manifest))
    (tmp_path / "az.html").write_text(
        f'<a href="{pdf}#page=1">PDF</a>'
        f'<script>self.__next_f.push([1,"{pdf}"])</script>'
        '<a href="https://other.example/file.pdf">Other</a>'
    )
    (tmp_path / "ru.html").write_text(
        f'<script>self.__next_f.push([1,"{pdf}"])</script>'
    )

    links = discover_pdfs(tmp_path)

    assert list(links) == [pdf]
    assert [source["found_in"] for source in links[pdf]] == ["link", "script"]
    assert [source["language"] for source in links[pdf]] == ["en", "ru"]
    assert {source["page_key"] for source in links[pdf]} == {"/ferdi/card"}

from knowledge_base_service.scraper.models import (
    DiscoveredPage,
    ExtractedPage,
    Language,
)
from knowledge_base_service.scraper.processing.normalizer import (
    normalize_inline_text,
    normalize_markdown,
    normalize_page,
)


def test_normalizes_unicode_line_endings_and_nonbreaking_spaces():
    decomposed = "Cafe\u0301\r\nrate\u00a0 3.5%\rmonthly\u202ffee"

    assert normalize_markdown(decomposed) == ("Caf\u00e9\nrate  3.5%\nmonthly fee")
    assert normalize_markdown("\ufeff\n# Title\r\n") == "# Title"
    assert normalize_inline_text("  Cafe\u0301\tloan  ") == ("Caf\u00e9 loan")


def test_normalize_page_preserves_markdown_financial_values_and_languages():
    page = DiscoveredPage(
        url="https://abb-bank.az/ru/page",
        language=Language.RU,
        page_key="/page",
    )
    extracted = ExtractedPage(
        page=page,
        title="  Kredit  ",
        content_markdown=(
            "# Заголовок\r\n\r\n| Сумма | Ставка |\r\n"
            "| --- | --- |\r\n| 1 000 AZN | 3.5% |"
        ),
        breadcrumbs=("  Главная   страница ",),
    )

    normalized = normalize_page(extracted)

    assert normalized.title == "Kredit"
    assert normalized.page.language is Language.RU
    assert normalized.breadcrumbs == ("Главная страница",)
    assert normalized.content_markdown == (
        "# Заголовок\n\n| Сумма | Ставка |\n| --- | --- |\n| 1 000 AZN | 3.5% |"
    )

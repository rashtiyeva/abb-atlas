import json

from knowledge_base_service.scraper.extraction.html_extractor import extract_html
from knowledge_base_service.scraper.models import DiscoveredPage, Language, PageSnapshot


def markdown(html):
    page = DiscoveredPage("https://abb-bank.az/ferdi/test", Language.AZ, "/ferdi/test")
    return extract_html(PageSnapshot(page, f"<body>{html}</body>")).content_markdown


def next_scripts(tabs, prefix=""):
    page = {
        "sections": [{"tabs": tabs}],
        "parent": {
            "sections": [
                {
                    "tabs": [
                        {
                            "content": [
                                {
                                    "terms": [
                                        {"label": "Parent", "term": "Wrong product"}
                                    ]
                                }
                            ]
                        }
                    ]
                }
            ]
        },
    }
    query = {
        "dehydratedAt": 1,
        "state": {"data": {"data": [page]}},
        "queryKey": ["strapi", "page", "ferdi/test"],
    }
    payload = prefix + json.dumps(query)
    return "".join(
        f"<script>self.__next_f.push({json.dumps([1, part])})</script>"
        for part in (payload[:35], payload[35:])
    )


def test_faq_and_terms_are_scoped_to_current_page():
    faq = {"trigger": "Who qualifies?", "content": "<p>All residents</p>"}
    tab = {
        "content": [
            {"groups": [{"items": [faq, faq]}]},
            {"terms": [{"label": "Annual fee", "term": "Free"}]},
        ]
    }
    result = markdown("<h1>Card</h1>" + next_scripts([tab]))
    assert result.count("Who qualifies?") == result.count("All residents") == 1
    assert "Annual fee" in result and "Free" in result
    assert "Wrong product" not in result
    visible = markdown(
        "<h3>Who qualifies?</h3><p>All residents</p>" + next_scripts([tab])
    )
    assert visible.count("All residents") == 1


def test_currency_tables_resolve_utf8_references_and_replace_dom_copy():
    table = "<table><tr><th>M?dd?t</th><th>Rate</th></tr><tr><td>12</td><td>5%</td></tr></table>"
    prefix = f"af:T{len(table.encode()):x},{table}"
    tabs = [
        {"trigger": [{"title": "AZN"}], "content": [{"content": [{"body": "$af"}]}]},
        {
            "trigger": [{"title": "USD"}],
            "content": [{"content": [{"body": table.replace("5%", "2%")}]}],
        },
    ]
    result = markdown(table + next_scripts(tabs, prefix))
    assert result.count("| M?dd?t | Rate |") == 2
    assert (
        result.index("AZN")
        < result.index("5%")
        < result.index("USD")
        < result.index("2%")
    )


def test_malformed_script_preserves_dom():
    result = markdown("<h1>Cards</h1><script>self.__next_f.push(broken)</script>")
    assert result == "# Cards"


def test_legacy_cleanup_preserves_explanation_and_product_terms():
    result = markdown("""
        <header id="js-header">Menu</header>
        <section id="tab-1">Loan terms</section>
        <section class="js-credit-calculator"><p>How it works</p><div>Example</div></section>
        <footer>Navigation</footer><section id="cookies-modal">Cookies</section>
        <section id="js-new-popup">Popup</section>
    """)
    assert "Loan terms" in result and "How it works" in result
    for noise in ("Menu", "Example", "Navigation", "Cookies", "Popup"):
        assert noise not in result


def test_standalone_faq_and_year_tab_fill_missing_content_once():
    faq = {"trigger": "What  fee?", "content": "<p>No fee.</p>"}
    sections = [
        {"groups": [{"items": [faq]}]},
        {"__component": "ui-sections.key-indicators", "table": {"2023": {"ROA": "3%"}}},
    ]
    query = {
        "dehydratedAt": 1,
        "state": {"data": {"data": [{"sections": sections}]}},
        "queryKey": ["strapi", "page", "ferdi/test"],
    }
    result = markdown(
        '<h3><button aria-expanded="false" aria-controls="a">What fee?</button></h3>'
        '<div id="a"></div>'
        '<button role="tab" aria-selected="false" aria-controls="t-content-2023">2023</button>'
        f"<script>self.__next_f.push({json.dumps([1, json.dumps(query)])})</script>"
    )
    assert result.count("What fee?") == result.count("No fee.") == 1
    assert "ROA | 3%" in result

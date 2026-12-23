from bs4 import BeautifulSoup

from knowledge_base_service.scraper.processing.cleaner import clean_dom


def test_removes_non_content_and_application_components():
    soup = BeautifulSoup(
        "<body><header id='header'>Header</header>"
        "<footer id='footer'>Footer</footer>"
        "<nav aria-label='breadcrumb'>Breadcrumb</nav>"
        "<script>secret()</script><style>.x{}</style><noscript>Fallback</noscript>"
        "<template>Template</template><iframe>Frame</iframe><svg>Icon</svg>"
        "<img alt='Image'><picture>Picture</picture>"
        "<div id='rate-this-page'>Feedback</div>"
        "<div id='app-banner-promo'>Banner</div>"
        "<div id='credit-request'><form>Credit form</form></div>"
        "<div id='debit-card-order'><form>Card form</form></div>"
        "<div id='shared-layout'><div><div id='hesabla'>"
        "<span role='slider'>Calculator</span></div></div></div>"
        "<p>Legitimate loan information</p></body>",
        "html.parser",
    )

    clean_dom(soup.body)

    assert soup.body.get_text(" ", strip=True) == "Legitimate loan information"
    assert soup.body.find("img") is None
    assert soup.body.find("form") is None
    assert soup.body.find(id="hesabla") is None


def test_preserves_banking_tables_tabs_faqs_and_other_content():
    soup = BeautifulSoup(
        "<body><p>Interest rate 3.5%</p>"
        "<table><tr><th>Term</th><td>12 months</td></tr></table>"
        "<div role='tablist'><button role='tab'>Details</button></div>"
        "<div role='tabpanel'>Account information</div>"
        "<section class='faq'><h2>FAQ</h2><p>How does it work?</p></section>"
        "<div id='hesabla'><p>No slider, keep text</p></div></body>",
        "html.parser",
    )

    clean_dom(soup.body)

    assert soup.body.find("table") is not None
    assert soup.body.find(attrs={"role": "tab"}) is not None
    assert soup.body.find(attrs={"role": "tabpanel"}) is not None
    assert soup.body.find("section", class_="faq") is not None
    assert "Interest rate 3.5%" in soup.body.get_text(" ", strip=True)
    assert soup.body.find(id="hesabla") is not None

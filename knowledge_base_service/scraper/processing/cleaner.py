from bs4 import Tag

CALCULATOR_BLOCK_SELECTOR = (
    '#shared-layout > div > div#hesabla:has([role="slider"]), '
    '#shared-layout > div > div#spain-section:has([role="slider"])'
)

NON_CONTENT_SELECTORS = (
    "script",
    "style",
    "noscript",
    "template",
    "iframe",
    "svg",
    "img",
    "picture",
    "header#header",
    "body > header.sticky:has(nav)",
    '.container.grid:has([data-scope="rating-group"])',
    "header#js-header",
    "body > footer",
    "#js-mobile-app-banner",
    "#cookies-modal",
    "#js-new-popup",
    "footer#footer",
    'nav[aria-label="breadcrumb"]',
    "#rate-this-page",
    '[id^="app-banner-"]',
    "#credit-request form",
    "#debit-card-order form",
)


def clean_dom(root: Tag) -> None:
    for link in root.select('a:has(.icon-arrow-long.rotate-180), a[href*="/faq/"]'):
        if link.get_text(strip=True) in {"Back", "Назад", "Geri"}:
            link.decompose()

    for calculator in root.select("section.js-credit-calculator"):
        for element in calculator.select("h1, h2, h3, p"):
            calculator.insert_before(element.extract())
        calculator.decompose()

    for selector in (
        CALCULATOR_BLOCK_SELECTOR,
        ", ".join(NON_CONTENT_SELECTORS),
    ):
        for element in root.select(selector):
            if not element.decomposed:
                element.decompose()

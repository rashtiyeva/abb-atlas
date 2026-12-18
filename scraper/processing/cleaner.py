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
    "footer#footer",
    'nav[aria-label="breadcrumb"]',
    "#rate-this-page",
    '[id^="app-banner-"]',
    "#credit-request form",
    "#debit-card-order form",
)


def clean_dom(root: Tag) -> None:
    for selector in (
        CALCULATOR_BLOCK_SELECTOR,
        ", ".join(NON_CONTENT_SELECTORS),
    ):
        for element in root.select(selector):
            if not element.decomposed:
                element.decompose()
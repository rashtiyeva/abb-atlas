from bs4 import Tag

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
)


def clean_dom(root: Tag) -> None:
    for element in root.select(", ".join(NON_CONTENT_SELECTORS)):
        if not element.decomposed:
            element.decompose()
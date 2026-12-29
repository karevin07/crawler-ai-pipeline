"""Turn crawled markdown into a compact plain-text excerpt for downstream readers."""

import re

_NESTED_IMAGE_LINK = re.compile(r"\[\s*!\[[^\]]*\]\([^)]*\)\s*\]\([^)]*\)")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_APP_PROMPT = re.compile(r"(?:打開|下載|開啟)\s*(?:App|APP|應用程式)", re.IGNORECASE)
_SUBSCRIBE = re.compile(r"(?:立即訂閱|訂閱電子報|加入會員)")
_PRIVACY_BANNER = re.compile(
    r"Privacy Center\s+Currently,\s+only residents from GDPR[^\.]*\.", re.IGNORECASE
)
_SKIP_TO_CONTENT = re.compile(
    r"(?:Skip to (?:Content|main-content)|移至主內容)(?:\s*Menu)?", re.IGNORECASE
)
_BOT_CHALLENGE = re.compile(
    r"(?:Let's confirm you are human|Human Verification|"
    r"Complete the security check before continuing).*?(?:\n|$)",
    re.IGNORECASE,
)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE)
_WHITESPACE = re.compile(r"\s+")


def clean_markdown(markdown: str | None) -> str:
    """Drop images, link targets, and common boilerplate while keeping paragraphs."""
    if not markdown:
        return ""
    text = _NESTED_IMAGE_LINK.sub("", markdown)
    text = _IMAGE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _APP_PROMPT.sub("", text)
    text = _SUBSCRIBE.sub("", text)
    text = _PRIVACY_BANNER.sub("", text)
    text = _SKIP_TO_CONTENT.sub("", text)
    text = _BOT_CHALLENGE.sub("", text)
    return text.strip()


def clean_excerpt(markdown: str | None, max_chars: int) -> str:
    """Return a flattened, bounded excerpt for search results."""
    if max_chars <= 0:
        return ""
    text = _HEADING.sub("", clean_markdown(markdown))
    return _WHITESPACE.sub(" ", text).strip()[:max_chars]

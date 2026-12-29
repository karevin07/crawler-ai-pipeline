"""The article record the persistence stage consumes, and the Crawl4AI adapter for it.

`NormalizedArticle` is source-agnostic: `normalize_result` builds one from a crawled
page, and a connector that gets content from an API builds one directly (see
`CrawlPipeline.ingest_items`).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, SoupStrainer

from crawler_ai.config import get_settings
from crawler_ai.services.urlnorm import content_hash, domain_of, normalize_url

_TITLE_TAG = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_MD_H1 = re.compile(r"^\s*#\s+(.+)$", re.MULTILINE)
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_WHITESPACE = re.compile(r"\s+")

# Soft-block / captcha / CDN interstitial pages. Matched against lowercased,
# apostrophe-normalized title + leading markdown. Keep this list conservative:
# false positives discard real articles.
_BOT_CHALLENGE_SUBSTRINGS = (
    "human verification",
    "confirm you are human",
    "let's confirm you are human",
    "security check before continuing",
    "verify you are a human",
    "are you a human",
    "attention required! | cloudflare",
    "checking if the site connection is secure",
    "just a moment...",
    "just a moment",
    "enable javascript and cookies to continue",
    "please wait while we verify",
    "cf-browser-verification",
    "cf-challenge",
    "sorry, you have been blocked",
    "access denied",
    "complete the captcha",
)


@dataclass
class NormalizedArticle:
    url: str
    normalized_url: str
    canonical_url: str | None
    domain: str | None
    title: str | None
    published_at: datetime | None
    markdown: str
    raw_html: str | None
    # None when the page has too little text to fingerprint (see normalize_result).
    content_hash: str | None
    metadata: dict
    low_quality: bool
    bot_challenge: bool = False


def _parse_datetime(value) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _normalize_challenge_text(text: str) -> str:
    """Lowercase and flatten curly/smart apostrophes so challenge phrases match."""
    return text.lower().replace("\u2019", "'").replace("\u2018", "'").replace("\u02bc", "'")


# Homepage or listing chrome mistaken for article headlines.
_JUNK_TITLES = frozenset(
    {
        "看更多",
        "更多",
        "more",
        "read more",
        "see more",
        "load more",
        "下一頁",
        "上一頁",
    }
)


def is_junk_title(title: str | None) -> bool:
    """Nav labels mistaken for article titles."""
    return (title or "").strip().lower() in _JUNK_TITLES


def clean_title(value: str | None) -> str | None:
    if not value or not isinstance(value, str):
        return None
    cleaned = _WHITESPACE.sub(" ", html.unescape(value)).strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if lower in _JUNK_TITLES:
        return None
    # Reject share-widget / markdown chrome mistaken for headlines.
    if (
        cleaned.startswith("* ")
        or cleaned.startswith("![")
        or "javascript:" in lower
        or "url_open_center" in lower
    ):
        return None
    return cleaned


def title_from_markdown(markdown: str) -> str | None:
    """Fallback: first H1, else first substantial plain line of the body."""
    if not markdown:
        return None
    m = _MD_H1.search(markdown)
    if m:
        title = clean_title(_MD_LINK.sub(r"\1", m.group(1)))
        if title and len(title) >= 4:
            return title[:300]

    for raw in markdown.splitlines():
        line = raw.strip()
        if not line or line.startswith("![") or line.startswith("|"):
            continue
        if line.startswith("#"):
            line = line.lstrip("#").strip()
        line = _MD_LINK.sub(r"\1", line)
        line = clean_title(line)
        if line and len(line) >= 8 and not line.startswith("http"):
            return line[:300]
    return None


def fingerprint(text: str, min_article_chars: int | None = None) -> tuple[str | None, bool]:
    """Return `(content_hash, low_quality)` for extracted text.

    Text under the threshold gets **no** hash. A page with too little text carries no
    usable fingerprint: every empty page hashes alike, as does every page showing the
    same paywall or consent notice. Hashing them anyway would make unrelated articles
    collide on the content_hash unique index and dedupe against each other. Null
    instead — the index is partial and `find_duplicate_content()` skips a null hash.

    Shared by the crawl path and by connectors so the rule cannot drift between them.
    `min_article_chars` is the per-source override; None uses the global setting.
    """
    if min_article_chars is None:
        min_article_chars = get_settings().min_article_chars
    low_quality = len(text.strip()) < min_article_chars
    return (None if low_quality else content_hash(text)), low_quality


def detect_bot_challenge(title: str | None, markdown: str | None) -> bool:
    """True when title/body look like a captcha or CDN interstitial, not an article."""
    haystack = _normalize_challenge_text(f"{title or ''}\n{(markdown or '')[:2500]}")
    return any(sub in haystack for sub in _BOT_CHALLENGE_SUBSTRINGS)


def _canonical_url(url: str, metadata: dict, raw_html: str | None) -> str | None:
    hint = metadata.get("canonical")
    if not hint and raw_html:
        links = BeautifulSoup(raw_html, "html.parser", parse_only=SoupStrainer("link"))
        tag = links.find("link", rel="canonical", href=True)
        if tag:
            hint = tag["href"]
    hint = hint or metadata.get("og:url")
    if not isinstance(hint, str) or not hint.strip():
        return None
    try:
        absolute = urljoin(url, hint.strip())
        parts = urlsplit(absolute)
        if parts.scheme in ("http", "https") and parts.hostname:
            return normalize_url(absolute)
    except ValueError:
        pass  # A malformed canonical hint does not invalidate the article.
    return None


def normalize_result(url: str, result, min_article_chars: int | None = None) -> NormalizedArticle:
    """Build a NormalizedArticle from a successful Crawl4AI CrawlResult.

    `min_article_chars` overrides the global setting for one source (see
    `registry.SourceOverrides`); None keeps the global default.

    Blank titles and captcha interstitials are never stored as `success`:
    captcha → `bot_challenge` (+ low_quality, no hash); missing title → low_quality.
    """
    metadata: dict = dict(result.metadata or {})

    canonical = _canonical_url(url, metadata, getattr(result, "html", None))

    markdown = ""
    if result.markdown is not None:
        markdown = str(result.markdown)

    published_at = _parse_datetime(
        metadata.get("article:published_time")
        or metadata.get("og:article:published_time")
        or metadata.get("datePublished")
    )

    raw_meta_title = metadata.get("title") if isinstance(metadata.get("title"), str) else None
    # A nav label must not fall through to the first body line and look like an article.
    forced_junk = is_junk_title(raw_meta_title)
    title = (
        None
        if forced_junk
        else (
            clean_title(raw_meta_title)
            or clean_title(metadata.get("og:title"))
            or clean_title(metadata.get("twitter:title"))
            or clean_title(metadata.get("page_title"))
            or clean_title(getattr(result, "title", None))
        )
    )

    if not title and not forced_junk and getattr(result, "html", None):
        m = _TITLE_TAG.search(result.html)
        if m:
            title = clean_title(m.group(1))

    if not title and not forced_junk:
        title = title_from_markdown(markdown)

    challenge = detect_bot_challenge(title, markdown)
    content_fingerprint, low_quality = fingerprint(markdown, min_article_chars)

    if challenge:
        low_quality = True
        content_fingerprint = None
        # Keep a short marker so operators can see why it was flagged; do not treat
        # the captcha body as usable article text downstream.
        if markdown and len(markdown) > 500:
            markdown = markdown[:500]

    # Treat missing titles and navigation labels as unusable article titles.
    if forced_junk or not title or is_junk_title(title):
        low_quality = True
        content_fingerprint = None

    kept_metadata = {
        key: value
        for key, value in metadata.items()
        if isinstance(value, str | int | float | bool) and len(str(value)) < 2000
    }

    return NormalizedArticle(
        url=url,
        normalized_url=normalize_url(url),
        canonical_url=canonical,
        domain=domain_of(url),
        title=title,
        published_at=published_at,
        markdown=markdown,
        raw_html=result.html if getattr(result, "html", None) else None,
        content_hash=content_fingerprint,
        metadata=kept_metadata,
        low_quality=low_quality,
        bot_challenge=challenge,
    )

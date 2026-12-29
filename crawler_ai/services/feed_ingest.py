"""Turn RSS/Atom entry bodies into NormalizedArticle when the feed is rich enough.

Use `content:encoded` or Atom `content` when it has enough text. If the feed
body is missing or too thin, the pipeline fetches the article page.
"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from crawler_ai.services.discovery import DiscoveredLink
from crawler_ai.services.normalizer import (
    NormalizedArticle,
    clean_title,
    detect_bot_challenge,
    fingerprint,
    title_from_markdown,
)
from crawler_ai.services.urlnorm import domain_of, normalize_url

_BLOCK_TAGS = ("script", "style", "noscript", "iframe", "svg")
_WHITESPACE = re.compile(r"\s+")


def html_fragment_to_markdown(html: str | None) -> str:
    """Lightweight HTML→markdown for feed bodies (paragraphs / headings / lists)."""
    if not html or not html.strip():
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(list(_BLOCK_TAGS)):
        tag.decompose()

    parts: list[str] = []
    for el in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li"]):
        text = _WHITESPACE.sub(" ", el.get_text(" ", strip=True)).strip()
        if not text:
            continue
        if el.name.startswith("h"):
            level = int(el.name[1])
            parts.append(f"{'#' * level} {text}")
        elif el.name == "li":
            parts.append(f"- {text}")
        else:
            parts.append(text)

    if parts:
        return "\n\n".join(parts)

    text = soup.get_text("\n", strip=True)
    return _WHITESPACE.sub(" ", text).strip()


def try_normalized_from_feed(
    link: DiscoveredLink,
    min_article_chars: int | None = None,
) -> NormalizedArticle | None:
    """Return a NormalizedArticle when the feed body is substantial; else None."""
    markdown = html_fragment_to_markdown(link.content_html)
    if not markdown.strip():
        return None

    title = clean_title(link.title) or title_from_markdown(markdown)
    challenge = detect_bot_challenge(title, markdown)
    content_fingerprint, low_quality = fingerprint(markdown, min_article_chars)

    if challenge:
        low_quality = True
        content_fingerprint = None
        markdown = markdown[:500]
    if not title:
        low_quality = True
        content_fingerprint = None

    # Too thin even after conversion — let page crawl try instead.
    if low_quality and not challenge:
        return None

    return NormalizedArticle(
        url=link.url,
        normalized_url=normalize_url(link.url),
        canonical_url=None,
        domain=domain_of(link.url),
        title=title,
        published_at=link.published_at,
        markdown=markdown,
        raw_html=link.content_html,
        content_hash=content_fingerprint,
        metadata={"ingest_source": "rss_content"},
        low_quality=low_quality,
        bot_challenge=challenge,
    )

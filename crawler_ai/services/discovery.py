"""URL discovery: RSS/Atom feeds first, category-page link extraction as fallback."""

import fnmatch
import re
from calendar import timegm
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit

import feedparser
import httpx

from crawler_ai.config import get_settings
from crawler_ai.services.crawler import crawler_service
from crawler_ai.services.normalizer import is_junk_title
from crawler_ai.services.urlnorm import domain_of, normalize_url

# Path segments that almost never point at a single article.
NON_ARTICLE_SEGMENTS = {
    "tag",
    "tags",
    "topic",
    "topics",
    "category",
    "categories",
    "author",
    "authors",
    "about",
    "contact",
    "privacy",
    "terms",
    "login",
    "signup",
    "subscribe",
    "newsletter",
    "search",
    "page",
    "video",
    "videos",
    "podcast",
    "podcasts",
    "events",
}

FEED_CONTENT_TYPES = ("xml", "rss", "atom")


@dataclass
class DiscoveredLink:
    url: str
    title: str | None = None
    published_at: datetime | None = None
    # Full entry body when the feed provides content:encoded / Atom content.
    # Used by feed_ingest before falling back to a page crawl.
    content_html: str | None = None


def _entry_published(entry) -> datetime | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        return datetime.fromtimestamp(timegm(parsed), tz=UTC)
    return None


def _entry_content_html(entry) -> str | None:
    if entry.get("content"):
        for block in entry.content:
            value = (block.get("value") or "").strip()
            if value:
                return value
    summary = (entry.get("summary") or "").strip()
    return summary or None


def parse_feed(content: bytes) -> list[DiscoveredLink]:
    """Parse RSS/Atom bytes; returns [] when the content is not a feed."""
    feed = feedparser.parse(content)
    links = []
    for entry in feed.entries:
        link = entry.get("link")
        if not link:
            continue
        links.append(
            DiscoveredLink(
                url=link,
                title=entry.get("title"),
                published_at=_entry_published(entry),
                content_html=_entry_content_html(entry),
            )
        )
    return links


def looks_like_article_url(url: str, source_domain: str | None) -> bool:
    """Heuristic filter for category-page links when no URL patterns are configured."""
    parts = urlsplit(url)
    if source_domain and parts.hostname and parts.hostname.lower() != source_domain:
        return False
    segments = [segment for segment in parts.path.split("/") if segment]
    if not segments:
        return False
    if any(segment.lower() in NON_ARTICLE_SEGMENTS for segment in segments):
        return False
    last = segments[-1]
    # Date in path (e.g. /2026/07/04/title) is a strong article signal.
    if re.search(r"/20\d{2}/", parts.path):
        return True
    # Slug-like last segment: hyphenated words or an article id.
    return bool(re.search(r"[a-z0-9]+(?:-[a-z0-9]+){2,}", last, re.IGNORECASE)) or bool(
        re.search(r"\d{5,}", last)
    )


def filter_article_links(
    links: list[DiscoveredLink],
    source_url: str,
    url_patterns: list[str] | None,
    limit: int,
) -> list[DiscoveredLink]:
    source_domain = domain_of(source_url)
    normalized_source = normalize_url(source_url)
    seen: set[str] = set()
    kept: list[DiscoveredLink] = []
    for link in links:
        absolute = urljoin(source_url, link.url)
        normalized = normalize_url(absolute)
        if normalized in seen or normalized == normalized_source:
            continue
        if is_junk_title(link.title):
            continue
        if url_patterns:
            if not any(fnmatch.fnmatch(absolute, pattern) for pattern in url_patterns):
                continue
        elif not looks_like_article_url(absolute, source_domain):
            continue
        seen.add(normalized)
        kept.append(
            DiscoveredLink(
                url=absolute,
                title=link.title,
                published_at=link.published_at,
                content_html=link.content_html,
            )
        )
        if len(kept) >= limit:
            break
    return kept


async def _fetch_feed(url: str) -> list[DiscoveredLink] | None:
    """Fetch the URL over plain HTTP and return feed entries if it is RSS/Atom."""
    settings = get_settings()
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            trust_env=False,
            timeout=settings.request_timeout_seconds,
            headers={"User-Agent": settings.user_agent},
        ) as client:
            response = await client.get(url)
            response.raise_for_status()
    except httpx.HTTPError:
        return None
    content_type = response.headers.get("content-type", "")
    body = response.content
    is_feedish = any(token in content_type for token in FEED_CONTENT_TYPES) or body.lstrip()[
        :200
    ].lower().startswith((b"<?xml", b"<rss", b"<feed"))
    if not is_feedish:
        return None
    return parse_feed(body) or None


async def discover(
    source_url: str,
    limit: int,
    url_patterns: list[str] | None = None,
) -> list[DiscoveredLink]:
    """Discover candidate article URLs from an RSS feed or category page."""
    feed_links = await _fetch_feed(source_url)
    if feed_links is not None:
        return filter_article_links(feed_links, source_url, url_patterns, limit)

    result = await crawler_service.crawl(source_url)
    if not result.success:
        raise DiscoveryError(result.error_message or "failed to crawl source page")
    internal = (result.links or {}).get("internal", [])
    links = [
        DiscoveredLink(url=item.get("href", ""), title=(item.get("text") or "").strip() or None)
        for item in internal
        if item.get("href")
    ]
    return filter_article_links(links, source_url, url_patterns, limit)


class DiscoveryError(Exception):
    pass

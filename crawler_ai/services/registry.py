"""Source registry: sources.yml is the versioned config, synced into Postgres at startup."""

import logging
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.config import get_settings
from crawler_ai.models import Source

logger = logging.getLogger(__name__)


class SourceOverrides(BaseModel):
    """Per-source settings read from `sources.config`, layered over the global Settings.

    Only the knobs a single site can reasonably need differently from the rest. `None`
    means "no override" — the caller keeps the global default, so an absent key and an
    explicit null behave the same.

    `extra="ignore"` because `sources.config` is a catch-all: `sync_sources` puts every
    non-column key from a sources.yml entry in there, so it carries keys this model has
    no opinion about.
    """

    model_config = ConfigDict(extra="ignore")

    # Discovery's article-URL globs. Unset falls back to the URL heuristic.
    article_url_patterns: list[str] | None = None
    # Overrides Settings.min_article_chars, which decides `low_quality` and — because
    # thin pages are stored unfingerprinted — whether an article gets a content_hash
    # at all. Sites whose items are legitimately short need this lower, or every one
    # of their articles drops out of content-level dedupe.
    min_article_chars: int | None = Field(default=None, ge=0, le=1_000_000)
    # CSS selector for the main article body (e.g. ".paragraph", "#article_body"). When
    # set, Crawl4AI extracts only matching elements instead of the whole page DOM.
    css_selector: str | None = None


DEFAULT_OVERRIDES = SourceOverrides()


class SourceConfigError(Exception):
    """The source configuration requests an unsupported run type."""


def validate_source_type(config: dict | None) -> None:
    kind = (config or {}).get("type", "crawl")
    if kind != "crawl":
        raise SourceConfigError(f"unknown source type {kind!r}; expected 'crawl'")


def load_sources_file(path: str | Path | None = None) -> list[dict]:
    path = Path(path or get_settings().sources_file)
    if not path.exists():
        logger.warning("sources file %s not found; source registry will be empty", path)
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("sources", [])


async def sync_sources(session: AsyncSession, entries: list[dict]) -> None:
    """Upsert sources.yml entries into the sources table."""
    for entry in entries:
        source_id = entry.get("id")
        if not source_id:
            continue
        config = {
            key: value
            for key, value in entry.items()
            if key not in ("id", "name", "category", "discovery_url", "enabled")
        }
        existing = await session.get(Source, source_id)
        if existing is None:
            session.add(
                Source(
                    id=source_id,
                    name=entry.get("name", source_id),
                    category=entry.get("category"),
                    discovery_url=entry.get("discovery_url", ""),
                    enabled=entry.get("enabled", True),
                    config=config,
                )
            )
        else:
            existing.name = entry.get("name", source_id)
            existing.category = entry.get("category")
            existing.discovery_url = entry.get("discovery_url", "")
            existing.enabled = entry.get("enabled", True)
            existing.config = config
    await session.commit()


async def upsert_source(
    session: AsyncSession,
    *,
    source_id: str,
    name: str,
    discovery_url: str,
    category: str | None = None,
    enabled: bool = True,
    config: dict | None = None,
) -> Source:
    """Create or update one source from an API request, then commit."""
    existing = await session.get(Source, source_id)
    if existing is None:
        existing = Source(id=source_id)
        session.add(existing)
    existing.name = name
    existing.category = category
    existing.discovery_url = discovery_url
    existing.enabled = enabled
    existing.config = config
    await session.commit()
    await session.refresh(existing)
    return existing


async def get_source(session: AsyncSession, source_id: str) -> Source | None:
    return await session.get(Source, source_id)


def parse_overrides(config: dict | None, source_id: str | None = None) -> SourceOverrides:
    """Read overrides out of a source's config, tolerating a malformed one.

    Deliberately lenient: a bad value in one source's config must not take crawling
    down, so it is logged and the global defaults stand. `POST /sources` validates up
    front, so anything invalid reaching here arrived some other way — a hand-edited
    row, or a sources.yml written against an older schema.
    """
    if not config:
        return DEFAULT_OVERRIDES
    try:
        return SourceOverrides.model_validate(config)
    except ValidationError as exc:
        logger.warning("ignoring invalid config for source %s: %s", source_id, exc)
        return DEFAULT_OVERRIDES


async def get_source_overrides(session: AsyncSession, source_id: str | None) -> SourceOverrides:
    """Resolve one source's overrides. Unknown or unset source: global defaults."""
    if not source_id:
        return DEFAULT_OVERRIDES
    source = await get_source(session, source_id)
    if source is None:
        return DEFAULT_OVERRIDES
    return parse_overrides(source.config, source_id)


async def get_article_url_patterns(
    session: AsyncSession, source_id: str | None
) -> list[str] | None:
    """Discovery's article-URL globs for a source. None when unset — discovery then
    falls back to its heuristic filter."""
    return (await get_source_overrides(session, source_id)).article_url_patterns


async def list_sources(session: AsyncSession) -> list[Source]:
    result = await session.execute(select(Source).order_by(Source.id))
    return list(result.scalars())

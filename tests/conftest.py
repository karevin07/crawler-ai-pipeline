"""Fixtures for tests that need a real Postgres and a stubbed crawler.

Use the disposable Postgres container from the README. Its test database
exercises partial unique indexes and JSONB.
"""

import asyncio
import os
from dataclasses import dataclass, field

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from crawler_ai.config import get_settings
from crawler_ai.models import Base
from crawler_ai.services.crawler import crawler_service
from crawler_ai.services.normalizer import NormalizedArticle
from crawler_ai.services.urlnorm import content_hash as hash_content
from crawler_ai.services.urlnorm import domain_of, normalize_url

# Order matters: children before parents.
TABLES = "crawl_attempts, article_enrichments, articles, crawl_runs, sources"


async def _rebuild_schema(test_database_url: str) -> None:
    """Create the disposable database if needed, then rebuild the test tables."""
    import asyncpg

    url = make_url(test_database_url)
    if url.database != "crawler_ai_test":
        raise ValueError("TEST_DATABASE_URL must name the disposable crawler_ai_test database")
    async with asyncio.timeout(5):
        conn = await asyncpg.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=url.password,
            database="postgres",
        )
    try:
        if not await conn.fetchval("select 1 from pg_database where datname = 'crawler_ai_test'"):
            await conn.execute("create database crawler_ai_test")
    finally:
        await conn.close()

    engine = create_async_engine(test_database_url)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def test_database_url() -> str:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is unset. See the README for the isolated test stack.")
    asyncio.run(_rebuild_schema(url))
    return url


@pytest_asyncio.fixture
async def session(test_database_url):
    """An AsyncSession against a freshly truncated test database."""
    engine = create_async_engine(test_database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"truncate {TABLES} restart identity cascade"))

        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db_session:
            yield db_session
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
def _test_settings(monkeypatch):
    """Test URLs are not resolvable, so skip the DNS-backed SSRF check."""
    monkeypatch.setenv("ALLOW_PRIVATE_NETWORKS", "true")
    monkeypatch.delenv("LOCAL_FIXTURE_ORIGIN", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@dataclass
class FakeCrawlResult:
    """Stands in for a Crawl4AI CrawlResult (only the fields the pipeline reads)."""

    success: bool = True
    markdown: str = ""
    metadata: dict = field(default_factory=dict)
    html: str | None = None
    error_message: str | None = None
    status_code: int | None = None


@pytest.fixture
def fake_crawl(monkeypatch):
    """Stub crawler_service.crawl. Map a URL to a FakeCrawlResult, or to an Exception to raise."""
    responses: dict[str, FakeCrawlResult | Exception] = {}

    async def _crawl(url: str, *args, **kwargs):
        outcome = responses.get(url)
        if outcome is None:
            return FakeCrawlResult(success=False, error_message=f"no stub registered for {url}")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(crawler_service, "crawl", _crawl)
    return responses


def long_markdown(seed: str) -> str:
    """Body text comfortably over settings.min_article_chars, so it is not low_quality."""
    return f"# {seed}\n\n" + f"The {seed} story continued with more detail. " * 12


# Sentinel: "derive the hash from the markdown" as opposed to an explicit None, which
# is a meaningful value here (it switches content dedupe off for that item).
_DERIVE = object()


def normalized_item(
    url: str,
    markdown: str = "",
    *,
    title: str | None = None,
    canonical_url: str | None = None,
    content_hash=_DERIVE,
    low_quality: bool = False,
) -> NormalizedArticle:
    """A connector-shaped item for ingest_items — content in hand, nothing to crawl."""
    if content_hash is _DERIVE:
        content_hash = hash_content(markdown) if markdown.strip() else None
    return NormalizedArticle(
        url=url,
        normalized_url=normalize_url(url),
        canonical_url=canonical_url,
        domain=domain_of(url),
        title=title,
        published_at=None,
        markdown=markdown,
        raw_html=None,
        content_hash=content_hash,
        metadata={},
        low_quality=low_quality,
    )

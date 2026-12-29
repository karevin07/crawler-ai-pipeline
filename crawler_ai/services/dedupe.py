"""Postgres-backed dedupe lookups."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.models import Article


async def find_by_normalized_url(session: AsyncSession, normalized_url: str) -> Article | None:
    result = await session.execute(
        select(Article).where(Article.normalized_url == normalized_url).limit(1)
    )
    return result.scalar_one_or_none()


async def find_by_canonical_url(session: AsyncSession, canonical_url: str) -> Article | None:
    result = await session.execute(
        select(Article).where(Article.canonical_url == canonical_url).limit(1)
    )
    return result.scalar_one_or_none()


async def find_by_content_hash(session: AsyncSession, content_hash: str) -> Article | None:
    result = await session.execute(
        select(Article).where(Article.content_hash == content_hash).limit(1)
    )
    return result.scalar_one_or_none()


async def find_duplicate_content(
    session: AsyncSession,
    canonical_url: str | None,
    content_hash: str | None,
) -> Article | None:
    """Second-stage dedupe: same content published under a different URL."""
    if canonical_url:
        match = await find_by_canonical_url(session, canonical_url)
        if match is not None:
            return match
    if content_hash:
        return await find_by_content_hash(session, content_hash)
    return None

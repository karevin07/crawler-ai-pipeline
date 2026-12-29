"""Article search with optional filters and pagination."""

from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.models import Article, Source


async def search_articles(
    session: AsyncSession,
    *,
    query: str | None = None,
    source_id: str | None = None,
    source_ids: list[str] | None = None,
    domain: str | None = None,
    category: str | None = None,
    status: str | None = None,
    published_after: datetime | None = None,
    published_before: datetime | None = None,
    crawled_after: datetime | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[Article]]:
    """Return the total and page of articles, most recently crawled first."""
    stmt = select(Article)
    conditions = []

    if query:
        like = f"%{query}%"
        conditions.append(or_(Article.title.ilike(like), Article.markdown.ilike(like)))
    if source_id:
        conditions.append(Article.source_id == source_id)
    if source_ids:
        conditions.append(Article.source_id.in_(source_ids))
    if domain:
        conditions.append(Article.domain == domain)
    if status:
        conditions.append(Article.status == status)
    if published_after:
        conditions.append(Article.published_at >= published_after)
    if published_before:
        conditions.append(Article.published_at <= published_before)
    if crawled_after:
        conditions.append(Article.crawled_at >= crawled_after)
    if category:
        stmt = stmt.join(Source, Article.source_id == Source.id)
        conditions.append(Source.category == category)

    if conditions:
        stmt = stmt.where(*conditions)

    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()

    stmt = stmt.order_by(Article.crawled_at.desc()).limit(limit).offset(offset)
    rows = list((await session.execute(stmt)).scalars())
    return total, rows

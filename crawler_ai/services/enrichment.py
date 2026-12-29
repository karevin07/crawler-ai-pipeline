"""Store and read LLM enrichment results produced by an external service.

This module does not call any LLM itself — it persists a summary/classification
payload that the caller generated elsewhere into the article_enrichments table.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.models import Article, ArticleEnrichment, utcnow


async def upsert_enrichment(
    session: AsyncSession,
    *,
    article_id: uuid.UUID,
    summary: str | None,
    topics: list | None,
    entities: dict | None,
    importance_score: float | None,
    sentiment: str | None,
    model: str | None,
) -> ArticleEnrichment | None:
    """Create or replace the enrichment for one article. Returns None if the article is unknown."""
    article = await session.get(Article, article_id)
    if article is None:
        return None
    enrichment = await session.get(ArticleEnrichment, article_id)
    if enrichment is None:
        enrichment = ArticleEnrichment(article_id=article_id)
        session.add(enrichment)
    enrichment.summary = summary
    enrichment.topics = topics
    enrichment.entities = entities
    enrichment.importance_score = importance_score
    enrichment.sentiment = sentiment
    enrichment.model = model
    enrichment.processed_at = utcnow()
    await session.commit()
    await session.refresh(enrichment)
    return enrichment


async def get_enrichment(session: AsyncSession, article_id: uuid.UUID) -> ArticleEnrichment | None:
    return await session.get(ArticleEnrichment, article_id)

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.api.auth import require_auth
from crawler_ai.config import get_settings
from crawler_ai.db import get_session
from crawler_ai.models import Article, ArticleEnrichment, Source
from crawler_ai.schemas import (
    ArticleDetail,
    ArticleSearchRequest,
    ArticleSearchResponse,
    ArticleSummary,
    EnrichmentResponse,
    EnrichmentUpsertRequest,
    LookupRequest,
    LookupResponse,
)
from crawler_ai.services import dedupe, enrichment, search
from crawler_ai.services.textclean import clean_excerpt
from crawler_ai.services.urlnorm import normalize_url

router = APIRouter(prefix="/articles", tags=["articles"], dependencies=[Depends(require_auth)])


def _enrichment_response(row: ArticleEnrichment) -> EnrichmentResponse:
    return EnrichmentResponse(
        article_id=row.article_id,
        summary=row.summary,
        topics=row.topics,
        entities=row.entities,
        importance_score=float(row.importance_score) if row.importance_score is not None else None,
        sentiment=row.sentiment,
        model=row.model,
        processed_at=row.processed_at,
    )


@router.post("/lookup", response_model=LookupResponse)
async def lookup_article(request: LookupRequest, session: AsyncSession = Depends(get_session)):
    if not (request.url or request.canonical_url or request.content_hash):
        raise HTTPException(
            status_code=422, detail="provide at least one of url, canonical_url, content_hash"
        )
    if request.url:
        article = await dedupe.find_by_normalized_url(session, normalize_url(request.url))
        if article is not None:
            return LookupResponse(exists=True, article_id=article.id, matched_by="url")
    if request.canonical_url:
        article = await dedupe.find_by_canonical_url(session, normalize_url(request.canonical_url))
        if article is not None:
            return LookupResponse(exists=True, article_id=article.id, matched_by="canonical_url")
    if request.content_hash:
        article = await dedupe.find_by_content_hash(session, request.content_hash)
        if article is not None:
            return LookupResponse(exists=True, article_id=article.id, matched_by="content_hash")
    return LookupResponse(exists=False)


@router.post("/search", response_model=ArticleSearchResponse)
async def search_articles(
    request: ArticleSearchRequest, session: AsyncSession = Depends(get_session)
):
    settings = get_settings()
    limit = min(request.limit or settings.default_search_limit, settings.max_search_limit)
    source_ids = None
    if request.source_ids:
        source_ids = [s.strip() for s in request.source_ids.split(",") if s.strip()]
    total, rows = await search.search_articles(
        session,
        query=request.query,
        source_id=request.source_id,
        source_ids=source_ids,
        domain=request.domain,
        category=request.category,
        status=request.status,
        published_after=request.published_after,
        published_before=request.published_before,
        crawled_after=request.crawled_after,
        limit=limit,
        offset=request.offset,
    )
    source_ids = {article.source_id for article in rows if article.source_id}
    categories: dict[str, str | None] = {}
    if source_ids:
        result = await session.execute(
            select(Source.id, Source.category).where(Source.id.in_(source_ids))
        )
        categories = dict(result.all())
    items = [
        ArticleSummary(
            article_id=article.id,
            source_id=article.source_id,
            url=article.url,
            canonical_url=article.canonical_url,
            domain=article.domain,
            title=article.title,
            published_at=article.published_at,
            crawled_at=article.crawled_at,
            status=article.status,
            category=categories.get(article.source_id),
            excerpt=(
                clean_excerpt(article.markdown, request.excerpt_chars)
                if request.excerpt_chars
                else None
            ),
            metadata=article.meta if request.include_metadata else None,
        )
        for article in rows
    ]
    return ArticleSearchResponse(total=total, limit=limit, offset=request.offset, items=items)


@router.put("/{article_id}/enrichment", response_model=EnrichmentResponse)
async def put_enrichment(
    article_id: uuid.UUID,
    request: EnrichmentUpsertRequest,
    session: AsyncSession = Depends(get_session),
):
    """Store an LLM summary/classification (generated externally) for an article."""
    row = await enrichment.upsert_enrichment(
        session,
        article_id=article_id,
        summary=request.summary,
        topics=request.topics,
        entities=request.entities,
        importance_score=request.importance_score,
        sentiment=request.sentiment,
        model=request.model,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="article not found")
    return _enrichment_response(row)


@router.get("/{article_id}/enrichment", response_model=EnrichmentResponse)
async def get_enrichment(article_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    row = await enrichment.get_enrichment(session, article_id)
    if row is None:
        raise HTTPException(status_code=404, detail="enrichment not found")
    return _enrichment_response(row)


@router.get("/{article_id}", response_model=ArticleDetail)
async def get_article(article_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    article = await session.get(Article, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="article not found")
    return ArticleDetail(
        article_id=article.id,
        source_id=article.source_id,
        url=article.url,
        normalized_url=article.normalized_url,
        canonical_url=article.canonical_url,
        domain=article.domain,
        title=article.title,
        published_at=article.published_at,
        crawled_at=article.crawled_at,
        last_seen_at=article.last_seen_at,
        markdown=article.markdown,
        content_hash=article.content_hash,
        status=article.status,
        metadata=article.meta,
    )

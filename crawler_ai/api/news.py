from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.api.auth import require_auth
from crawler_ai.config import get_settings
from crawler_ai.db import get_session
from crawler_ai.schemas import (
    CrawlRequest,
    CrawlResponse,
    DiscoveredItem,
    DiscoverRequest,
    DiscoverResponse,
    ExtractRequest,
    ExtractResponse,
)
from crawler_ai.services import dedupe, registry
from crawler_ai.services.discovery import DiscoveredLink, DiscoveryError, discover
from crawler_ai.services.pipeline import CrawlPipeline
from crawler_ai.services.urlnorm import is_allowed_crawl_url, normalize_url

router = APIRouter(prefix="/news", tags=["news"], dependencies=[Depends(require_auth)])


async def _require_known_source(session: AsyncSession, source_id: str | None) -> None:
    if source_id and await registry.get_source(session, source_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown source_id: {source_id}")


async def _validate_source_url(url: str) -> None:
    if not await is_allowed_crawl_url(url):
        raise HTTPException(status_code=422, detail="source URL rejected by safety policy")


def _clamp_limit(limit: int | None) -> int:
    settings = get_settings()
    return min(limit or settings.default_discover_limit, settings.max_discover_limit)


async def _discover_links(
    session: AsyncSession, url: str, limit: int, source_id: str | None
) -> list[DiscoveredLink]:
    await _require_known_source(session, source_id)
    overrides = await registry.get_source_overrides(session, source_id)
    await _validate_source_url(url)
    try:
        return await discover(url, limit, overrides.article_url_patterns)
    except DiscoveryError as exc:
        raise HTTPException(status_code=502, detail=f"discovery failed: {exc}") from exc


@router.post("/discover", response_model=DiscoverResponse)
async def discover_news(request: DiscoverRequest, session: AsyncSession = Depends(get_session)):
    links = await _discover_links(
        session, request.url, _clamp_limit(request.limit), request.source_id
    )
    items = []
    for link in links:
        existing = await dedupe.find_by_normalized_url(session, normalize_url(link.url))
        items.append(
            DiscoveredItem(
                title=link.title,
                url=link.url,
                canonical_url=existing.canonical_url if existing else None,
                published_at=link.published_at,
                dedupe_status="duplicate_url" if existing else "new",
            )
        )
    return DiscoverResponse(source_url=request.url, items=items)


@router.post("/crawl", response_model=CrawlResponse)
async def crawl_news(request: CrawlRequest, session: AsyncSession = Depends(get_session)):
    settings = get_settings()
    if len(request.urls) > settings.max_urls_per_request:
        raise HTTPException(
            status_code=422,
            detail=f"too many URLs; max is {settings.max_urls_per_request}",
        )
    # Unvalidated, an unknown source_id only surfaces as an FK violation mid-insert.
    await _require_known_source(session, request.source_id)
    pipeline = CrawlPipeline(
        session,
        source_id=request.source_id,
        include_markdown=request.include_markdown,
        include_html=request.include_html,
        return_existing=request.return_existing,
        force_refresh=request.force_refresh,
        css_selector=request.css_selector,
    )
    run = await pipeline.start_run(
        source_count=1 if request.source_id else 0, url_count=len(request.urls)
    )
    results = await pipeline.crawl_urls(request.urls)
    await pipeline.finish_run()
    return CrawlResponse(run_id=run.id, results=results)


@router.post("/extract", response_model=ExtractResponse)
async def extract_news(request: ExtractRequest, session: AsyncSession = Depends(get_session)):
    links = await _discover_links(
        session, request.source_url, _clamp_limit(request.limit), request.source_id
    )
    pipeline = CrawlPipeline(
        session,
        source_id=request.source_id,
        include_markdown=request.include_markdown,
        include_html=request.include_html,
        return_existing=request.return_existing,
        force_refresh=request.force_refresh,
        css_selector=request.css_selector,
    )
    run = await pipeline.start_run(source_count=1, url_count=len(links))
    results = await pipeline.ingest_discovered(links)
    await pipeline.finish_run()
    return ExtractResponse(
        run_id=run.id,
        source_url=request.source_url,
        discovered_count=len(links),
        crawled_count=run.success_count,
        duplicate_count=run.duplicate_count,
        failed_count=run.failure_count,
        results=results,
    )

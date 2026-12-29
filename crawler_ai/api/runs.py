import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.api.auth import require_auth
from crawler_ai.config import get_settings
from crawler_ai.db import get_session
from crawler_ai.models import Article, CrawlAttempt, CrawlRun, utcnow
from crawler_ai.queue import get_arq_pool
from crawler_ai.schemas import (
    CrawlAttemptDetail,
    RunAttemptsResponse,
    RunListResponse,
    RunRequest,
    RunStatus,
)
from crawler_ai.services import registry
from crawler_ai.services.urlnorm import is_allowed_crawl_url

router = APIRouter(prefix="/runs", tags=["runs"], dependencies=[Depends(require_auth)])


def _run_status(run: CrawlRun) -> RunStatus:
    params = run.params or {}
    return RunStatus(
        run_id=run.id,
        status=run.status,
        source_url=params.get("source_url"),
        source_id=params.get("source_id"),
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        source_count=run.source_count,
        url_count=run.url_count,
        success_count=run.success_count,
        duplicate_count=run.duplicate_count,
        failure_count=run.failure_count,
        error_message=run.error_message,
    )


@router.post("", response_model=RunStatus, status_code=202)
async def create_run(request: RunRequest, session: AsyncSession = Depends(get_session)):
    """Enqueue a background crawl run and return immediately with status 'queued'."""
    settings = get_settings()
    source = None
    if request.source_id is not None:
        source = await registry.get_source(session, request.source_id)
        if source is None:
            raise HTTPException(status_code=404, detail=f"unknown source_id: {request.source_id}")

    try:
        registry.validate_source_type(source.config if source else None)
    except registry.SourceConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not request.source_url:
        raise HTTPException(status_code=422, detail="source_url is required for a crawl source")
    if not await is_allowed_crawl_url(request.source_url):
        raise HTTPException(status_code=422, detail="source URL rejected by safety policy")

    limit = min(request.limit or settings.default_discover_limit, settings.max_run_articles)
    run = CrawlRun(
        status="queued",
        source_count=1,
        created_at=utcnow(),
        params={
            "source_url": request.source_url,
            "source_id": request.source_id,
            "limit": limit,
        },
    )
    session.add(run)
    # Commit before enqueue so the worker can load the row.
    await session.commit()
    await session.refresh(run)

    pool = await get_arq_pool()
    await pool.enqueue_job(
        "run_crawl_task",
        str(run.id),
        request.source_url,
        request.source_id,
        limit,
        request.include_markdown,
        request.include_html,
        request.return_existing,
        request.force_refresh,
    )
    return _run_status(run)


@router.get("", response_model=RunListResponse)
async def list_runs(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: str | None = None,
    source_id: str | None = None,
    session: AsyncSession = Depends(get_session),
):
    filters = []
    if status is not None:
        filters.append(CrawlRun.status == status)
    if source_id is not None:
        filters.append(CrawlRun.params["source_id"].astext == source_id)
    total = await session.scalar(select(func.count()).select_from(CrawlRun).where(*filters))
    rows = await session.scalars(
        select(CrawlRun)
        .where(*filters)
        .order_by(CrawlRun.created_at.desc(), CrawlRun.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return RunListResponse(
        total=total, limit=limit, offset=offset, items=[_run_status(r) for r in rows]
    )


@router.get("/{run_id}", response_model=RunStatus)
async def get_run(run_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return _run_status(await _require_run(session, run_id))


async def _require_run(session: AsyncSession, run_id: uuid.UUID) -> CrawlRun:
    run = await session.get(CrawlRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return run


@router.get("/{run_id}/attempts", response_model=RunAttemptsResponse)
async def list_attempts(run_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    await _require_run(session, run_id)
    rows = await session.execute(
        select(CrawlAttempt, Article)
        .outerjoin(Article, CrawlAttempt.article_id == Article.id)
        .where(CrawlAttempt.run_id == run_id)
        .order_by(CrawlAttempt.started_at, CrawlAttempt.id)
    )
    return RunAttemptsResponse(
        run_id=run_id, items=[_attempt_detail(attempt, article) for attempt, article in rows]
    )


def _attempt_detail(attempt: CrawlAttempt, article: Article | None) -> CrawlAttemptDetail:
    ingest_source = (article.meta or {}).get("ingest_source") if article else None
    return CrawlAttemptDetail(
        attempt_id=attempt.id,
        run_id=attempt.run_id,
        article_id=attempt.article_id,
        source_id=attempt.source_id,
        url=attempt.url,
        normalized_url=attempt.normalized_url,
        status=attempt.status,
        http_status=attempt.http_status,
        error_message=attempt.error_message,
        started_at=attempt.started_at,
        finished_at=attempt.finished_at,
        article_title=article.title if article else None,
        article_status=article.status if article else None,
        matched_url=article.url if article else None,
        matched_canonical_url=article.canonical_url if article else None,
        has_content_hash=bool(article and article.content_hash),
        ingest_source=ingest_source if isinstance(ingest_source, str) else None,
    )

"""arq worker: executes queued crawl runs outside the request cycle.

Run with: ``arq crawler_ai.worker.WorkerSettings``
"""

import logging
import uuid
from datetime import timedelta

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import delete, select, update

from crawler_ai.config import get_settings
from crawler_ai.db import dispose_engine, get_session_factory
from crawler_ai.models import Article, CrawlAttempt, CrawlRun, utcnow
from crawler_ai.services.crawler import crawler_service
from crawler_ai.services.runner import execute_source_run

logger = logging.getLogger(__name__)


async def run_crawl_task(
    ctx: dict,
    run_id: str,
    source_url: str | None,
    source_id: str | None,
    limit: int,
    include_markdown: bool,
    include_html: bool,
    return_existing: bool,
    force_refresh: bool,
) -> dict:
    """Execute one queued crawl run by its id."""
    async with get_session_factory()() as session:
        run = await session.get(CrawlRun, uuid.UUID(run_id))
        if run is None:
            logger.error("crawl run %s not found; dropping job", run_id)
            return {"run_id": run_id, "status": "not_found"}
        try:
            await execute_source_run(
                session,
                run,
                source_url=source_url,
                source_id=source_id,
                limit=limit,
                include_markdown=include_markdown,
                include_html=include_html,
                return_existing=return_existing,
                force_refresh=force_refresh,
            )
        except Exception as exc:  # noqa: BLE001 - never let a job crash without marking the run
            logger.exception("crawl run %s failed", run_id)
            await session.rollback()
            run.status = "failed"
            run.error_message = str(exc)[:2000]
            run.finished_at = utcnow()
            await session.commit()
        return {"run_id": run_id, "status": run.status}


async def prune_crawl_attempts(ctx: dict) -> dict:
    """Daily housekeeping: delete crawl_attempts older than the retention window.

    crawl_attempts is per-URL audit history, unrelated to dedupe — safe to prune.
    articles is deliberately NOT pruned (it is the durable dedupe ledger).
    """
    days = get_settings().crawl_attempt_retention_days
    cutoff = utcnow() - timedelta(days=days)
    async with get_session_factory()() as session:
        result = await session.execute(delete(CrawlAttempt).where(CrawlAttempt.started_at < cutoff))
        await session.commit()
    deleted = result.rowcount or 0
    logger.info("pruned %d crawl_attempts older than %d days", deleted, days)
    return {"deleted": deleted, "older_than_days": days}


async def prune_old_articles(ctx: dict) -> dict:
    """Daily housekeeping: delete articles not seen in the retention window.

    Uses last_seen_at (bumped every time an article is re-seen by dedupe), so
    only articles absent from every source feed for a full window are removed —
    they can no longer be re-discovered, so dedupe is unaffected. Enrichments
    cascade; audit attempts are detached (article_id set NULL) to satisfy the FK.
    """
    days = get_settings().article_retention_days
    cutoff = utcnow() - timedelta(days=days)
    async with get_session_factory()() as session:
        stale = select(Article.id).where(Article.last_seen_at < cutoff).scalar_subquery()
        await session.execute(
            update(CrawlAttempt).where(CrawlAttempt.article_id.in_(stale)).values(article_id=None)
        )
        result = await session.execute(delete(Article).where(Article.last_seen_at < cutoff))
        await session.commit()
    deleted = result.rowcount or 0
    logger.info("pruned %d articles not seen in %d days", deleted, days)
    return {"deleted": deleted, "not_seen_days": days}


async def startup(ctx: dict) -> None:
    await crawler_service.start()
    logger.info("crawl worker started")


async def shutdown(ctx: dict) -> None:
    await crawler_service.stop()
    await dispose_engine()
    logger.info("crawl worker stopped")


class WorkerSettings:
    functions = [run_crawl_task]
    # Daily housekeeping — prune old audit rows and long-unseen articles.
    cron_jobs = [
        cron(prune_crawl_attempts, hour=3, minute=0),
        cron(prune_old_articles, hour=3, minute=10),
    ]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    on_startup = startup
    on_shutdown = shutdown
    max_jobs = 5
    # A full source run (discovery + up to max_run_articles crawls with
    # per-domain delays) can be slow; give it a generous ceiling.
    job_timeout = 3600

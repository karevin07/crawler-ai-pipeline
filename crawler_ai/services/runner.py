"""Execute a source run against a pre-created crawl run row.

Shared by the background worker (arq) so a queued run can be fetched, deduped and
finalized outside the request/response cycle.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.models import CrawlRun, utcnow
from crawler_ai.services import registry
from crawler_ai.services.discovery import DiscoveryError, discover
from crawler_ai.services.pipeline import CrawlPipeline
from crawler_ai.services.urlnorm import is_allowed_crawl_url


async def _fail_run(session: AsyncSession, run: CrawlRun, message: str) -> None:
    run.status = "failed"
    run.error_message = message[:2000]
    run.finished_at = utcnow()
    await session.commit()


async def execute_source_run(
    session: AsyncSession,
    run: CrawlRun,
    *,
    source_url: str | None,
    source_id: str | None,
    limit: int,
    include_markdown: bool = True,
    include_html: bool = False,
    return_existing: bool = True,
    force_refresh: bool = False,
) -> None:
    """Fetch + dedupe one source into an existing run row.

    Sets the run to ``running``, then to a terminal status. Never raises for
    expected failures (bad source URL, discovery error) — those
    mark the run ``failed`` with an error message so ``GET /runs/{id}`` can report
    them.
    """
    run.started_at = utcnow()
    run.status = "running"
    await session.commit()

    source = await registry.get_source(session, source_id) if source_id else None
    try:
        registry.validate_source_type(source.config if source else None)
    except registry.SourceConfigError as exc:
        await _fail_run(session, run, str(exc))
        return

    pipeline = CrawlPipeline(
        session,
        source_id=source_id,
        include_markdown=include_markdown,
        include_html=include_html,
        return_existing=return_existing,
        force_refresh=force_refresh,
    )
    pipeline.attach_run(run)

    if not source_url:
        await _fail_run(session, run, "source_url is required for a crawl source")
        return
    if not await is_allowed_crawl_url(source_url):
        await _fail_run(session, run, "source URL rejected by safety policy")
        return

    overrides = await registry.get_source_overrides(session, source_id)
    try:
        links = await discover(source_url, limit, overrides.article_url_patterns)
    except DiscoveryError as exc:
        await _fail_run(session, run, f"discovery failed: {exc}")
        return

    run.url_count = len(links)
    await session.commit()

    await pipeline.ingest_discovered(links)
    await pipeline.finish_run()

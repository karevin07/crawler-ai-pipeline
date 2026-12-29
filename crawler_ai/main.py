import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from crawler_ai import __version__
from crawler_ai.api import articles, health, news, runs, sources
from crawler_ai.config import get_settings
from crawler_ai.db import dispose_engine, get_session_factory
from crawler_ai.queue import close_arq_pool
from crawler_ai.services.crawler import crawler_service
from crawler_ai.services.registry import load_sources_file, sync_sources

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not get_settings().auth_ready:
        raise RuntimeError(
            "Refusing to start with no authentication: set API_TOKENS, "
            "or ALLOW_ANONYMOUS=true to explicitly allow unauthenticated access (dev only)."
        )
    async with get_session_factory()() as session:
        await sync_sources(session, load_sources_file())
    await crawler_service.start()
    try:
        yield
    finally:
        await crawler_service.stop()
        await close_arq_pool()
        await dispose_engine()


app = FastAPI(
    title="Crawler AI News API",
    description="News crawling API service built on Crawl4AI with Postgres-backed dedupe.",
    version=__version__,
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(news.router)
app.include_router(articles.router)
app.include_router(runs.router)
app.include_router(sources.router)

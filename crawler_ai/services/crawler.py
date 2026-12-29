"""Shared Crawl4AI crawler with conservative concurrency and per-domain delays."""

import asyncio
import time

from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig

from crawler_ai.config import get_settings
from crawler_ai.services.urlnorm import domain_of


class CrawlerService:
    def __init__(self) -> None:
        settings = get_settings()
        self._crawler: AsyncWebCrawler | None = None
        self._semaphore = asyncio.Semaphore(settings.crawl_concurrency)
        self._domain_delay = settings.per_domain_delay_seconds
        self._domain_locks: dict[str, asyncio.Lock] = {}
        self._domain_last_crawl: dict[str, float] = {}
        self._page_timeout_ms = settings.page_timeout_ms
        self._user_agent = settings.user_agent

    async def start(self) -> None:
        if self._crawler is None:
            browser_config = BrowserConfig(
                headless=True,
                user_agent=self._user_agent,
                # Use disk-backed shared memory when the container has a small /dev/shm.
                # --no-sandbox: required when running Chromium as root inside a container.
                extra_args=["--disable-dev-shm-usage", "--no-sandbox"],
            )
            self._crawler = AsyncWebCrawler(config=browser_config)
            await self._crawler.start()

    async def stop(self) -> None:
        if self._crawler is not None:
            await self._crawler.close()
            self._crawler = None

    async def crawl(self, url: str, css_selector: str | None = None):
        """Crawl a single URL, honoring global concurrency and per-domain delay."""
        if self._crawler is None:
            await self.start()
        run_config = CrawlerRunConfig(
            cache_mode=CacheMode.BYPASS,
            page_timeout=self._page_timeout_ms,
            wait_until="domcontentloaded",
            css_selector=css_selector,
        )
        async with self._semaphore:
            await self._respect_domain_delay(url)
            return await self._crawler.arun(url=url, config=run_config)

    async def _respect_domain_delay(self, url: str) -> None:
        domain = domain_of(url) or ""
        lock = self._domain_locks.setdefault(domain, asyncio.Lock())
        async with lock:
            last = self._domain_last_crawl.get(domain)
            if last is not None:
                wait = self._domain_delay - (time.monotonic() - last)
                if wait > 0:
                    await asyncio.sleep(wait)
            self._domain_last_crawl[domain] = time.monotonic()


crawler_service = CrawlerService()

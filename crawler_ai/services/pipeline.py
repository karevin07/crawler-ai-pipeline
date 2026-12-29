"""Crawl orchestration: discovery, crawl, normalize, dedupe, persist, record attempts.

Two entry points share the dedupe and persistence stages: `crawl_urls` fetches the
pages itself, `ingest_items` takes content a connector already has in hand.
"""

import asyncio
import logging
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.models import Article, CrawlAttempt, CrawlRun, utcnow
from crawler_ai.schemas import ArticleResult
from crawler_ai.services import dedupe, registry
from crawler_ai.services.crawler import crawler_service
from crawler_ai.services.discovery import DiscoveredLink
from crawler_ai.services.feed_ingest import try_normalized_from_feed
from crawler_ai.services.normalizer import (
    NormalizedArticle,
    normalize_result,
)
from crawler_ai.services.urlnorm import is_allowed_crawl_url, normalize_url

logger = logging.getLogger(__name__)


def _article_result(
    article: Article | None,
    url: str,
    dedupe_status: str,
    status: str,
    error_message: str | None = None,
    include_markdown: bool = True,
    include_html: bool = False,
    include_content: bool = True,
) -> ArticleResult:
    if article is None:
        return ArticleResult(
            url=url, dedupe_status=dedupe_status, status=status, error_message=error_message
        )
    return ArticleResult(
        article_id=article.id,
        url=url,
        canonical_url=article.canonical_url,
        title=article.title,
        published_at=article.published_at,
        markdown=article.markdown if include_markdown and include_content else None,
        raw_html=article.raw_html if include_html and include_content else None,
        content_hash=article.content_hash,
        dedupe_status=dedupe_status,
        status=status,
        error_message=error_message,
        metadata=article.meta,
    )


class CrawlPipeline:
    """Runs the crawl + dedupe flow for one API request, tracked as one crawl run."""

    def __init__(
        self,
        session: AsyncSession,
        source_id: str | None = None,
        include_markdown: bool = True,
        include_html: bool = False,
        return_existing: bool = True,
        force_refresh: bool = False,
        css_selector: str | None = None,
    ) -> None:
        self.session = session
        self.source_id = source_id
        self.include_markdown = include_markdown
        self.include_html = include_html
        self.return_existing = return_existing
        self.force_refresh = force_refresh
        self.css_selector = css_selector
        self.run: CrawlRun | None = None
        # URL → RSS title hints used by ingest_discovered when page metadata is weak.
        self._feed_title_hints: dict[str, str] = {}
        # RSS pubDate for the same URL. Page metadata wins when it has a time;
        # otherwise this keeps finance rows from landing with a null published_at.
        self._feed_published_hints: dict[str, datetime] = {}
        # Resolved from source_id at the start of a crawl. Held on the pipeline rather
        # than passed in by callers so it cannot disagree with the source_id articles
        # are actually filed under.
        self.overrides = registry.DEFAULT_OVERRIDES

    async def start_run(self, source_count: int, url_count: int) -> CrawlRun:
        self.run = CrawlRun(
            source_count=source_count,
            url_count=url_count,
            status="running",
            started_at=utcnow(),
        )
        self.session.add(self.run)
        await self.session.flush()
        return self.run

    def attach_run(self, run: CrawlRun) -> None:
        """Reuse a pre-created run (e.g. a queued background run) instead of starting one."""
        self.run = run

    async def finish_run(self) -> None:
        run = self.run
        run.finished_at = utcnow()
        if run.failure_count == 0:
            run.status = "success"
        elif run.success_count or run.duplicate_count:
            run.status = "partial_failure"
        else:
            run.status = "failed"
        await self.session.commit()

    async def _resolve_targets(
        self, urls: list[str]
    ) -> tuple[dict[int, ArticleResult], list[tuple[int, str, Article | None]]]:
        """Stage 1, shared by every entry point: safety check, batch dedupe, URL dedupe.

        Returns the results already settled here (keyed by input index) and the targets
        still to be processed as ``(index, url, existing_article)``.
        """
        results: dict[int, ArticleResult] = {}
        pending: list[tuple[int, str, Article | None]] = []
        seen_normalized: set[str] = set()

        for index, url in enumerate(urls):
            if not await is_allowed_crawl_url(url):
                results[index] = await self._record_rejected(url, "url rejected by safety policy")
                continue
            normalized = normalize_url(url)
            if normalized in seen_normalized:
                results[index] = ArticleResult(
                    url=url, dedupe_status="duplicate_url", status="skipped"
                )
                continue
            seen_normalized.add(normalized)
            existing = await dedupe.find_by_normalized_url(self.session, normalized)
            if existing is not None and not self.force_refresh:
                hinted_at = self._feed_published_hints.get(url)
                if hinted_at is not None and existing.published_at is None:
                    existing.published_at = hinted_at
                results[index] = await self._record_duplicate(url, existing, "duplicate_url")
                continue
            pending.append((index, url, existing))

        return results, pending

    async def crawl_urls(self, urls: list[str]) -> list[ArticleResult]:
        """Crawl a list of article URLs and return per-URL results in input order."""
        self.overrides = await registry.get_source_overrides(self.session, self.source_id)
        selector = self.css_selector or self.overrides.css_selector

        # Stage 1: validate, normalize, and check URL-level dedupe before crawling.
        results, to_crawl = await self._resolve_targets(urls)

        # Stage 2: crawl concurrently (crawler enforces concurrency + per-domain delay).
        crawl_outputs = await asyncio.gather(
            *(self._safe_crawl(url, selector) for _, url, _ in to_crawl), return_exceptions=False
        )

        # Stage 3: normalize, second-stage dedupe, persist.
        for (index, url, existing), output in zip(to_crawl, crawl_outputs, strict=True):
            results[index] = await self._process_crawl_output(url, existing, output)

        await self.session.commit()
        return [results[index] for index in sorted(results)]

    async def ingest_discovered(self, links: list[DiscoveredLink]) -> list[ArticleResult]:
        """Prefer RSS entry bodies; fall back to page crawl when the feed is thin.

        Returns results in the same order as ``links``. Used by `/news/extract` and
        background source runs to ingest `content:encoded` without a page fetch.

        When falling back to a page crawl, the RSS entry title is preferred over
        Crawl4AI metadata or first-paragraph guesses.
        """
        from crawler_ai.services.normalizer import clean_title

        self.overrides = await registry.get_source_overrides(self.session, self.source_id)

        feed_items: list[NormalizedArticle] = []
        crawl_links: list[DiscoveredLink] = []
        for link in links:
            item = try_normalized_from_feed(link, self.overrides.min_article_chars)
            if item is not None:
                feed_items.append(item)
            else:
                crawl_links.append(link)

        by_url: dict[str, ArticleResult] = {}
        if feed_items:
            for result in await self.ingest_items(feed_items):
                by_url[result.url] = result
        if crawl_links:
            # Crawl, but stamp RSS titles and pubDates before persist. Page
            # metadata wins when it supplies a publication time.
            self._feed_title_hints = {
                link.url: clean_title(link.title) for link in crawl_links if link.title
            }
            self._feed_published_hints = {
                link.url: link.published_at for link in crawl_links if link.published_at
            }
            try:
                for result in await self.crawl_urls([link.url for link in crawl_links]):
                    by_url[result.url] = result
            finally:
                self._feed_title_hints = {}
                self._feed_published_hints = {}

        return [by_url[link.url] for link in links if link.url in by_url]

    async def ingest_items(self, items: list[NormalizedArticle]) -> list[ArticleResult]:
        """Persist articles that arrive already normalized, bypassing the crawl.

        For sources that hand over content directly — an API connector, a feed with
        full bodies — where there is nothing to fetch. Stage 2 drops out; stages 1 and
        3 are the same code the crawl path runs, so dedupe semantics, attempt records
        and run counters are identical no matter which door an article came in by.

        The caller owns normalization, including the fingerprint: `content_hash` and
        `low_quality` are taken as given, never recomputed. That is deliberate — the
        char-count rule in `normalize_result` is tuned for article pages, and a source
        whose items are legitimately short needs to fingerprint them some other way
        (by stable item id, say) rather than be forced into a null hash.
        """
        results, pending = await self._resolve_targets([item.url for item in items])

        for index, url, existing in pending:
            results[index] = await self._persist_normalized(url, existing, items[index], utcnow())

        await self.session.commit()
        return [results[index] for index in sorted(results)]

    async def _safe_crawl(self, url: str, css_selector: str | None = None):
        try:
            return await crawler_service.crawl(url, css_selector=css_selector)
        except Exception as exc:  # noqa: BLE001 - one bad URL must not fail the run
            logger.exception("crawl failed for %s", url)
            return exc

    async def _process_crawl_output(
        self, url: str, existing: Article | None, output
    ) -> ArticleResult:
        started_at = utcnow()
        if isinstance(output, Exception):
            return await self._record_failure(url, str(output), None, started_at)
        if not output.success:
            return await self._record_failure(
                url,
                output.error_message or "crawl failed",
                getattr(output, "status_code", None),
                started_at,
            )

        normalized = normalize_result(url, output, self.overrides.min_article_chars)
        hinted_at = self._feed_published_hints.get(url)
        if hinted_at is not None and normalized.published_at is None:
            normalized.published_at = hinted_at
        hint = self._feed_title_hints.get(url)
        if hint:
            # RSS titles are curated; prefer them over lead-paragraph fallbacks.
            normalized.title = hint
            if normalized.low_quality and hint and not getattr(normalized, "bot_challenge", False):
                # Title was the only quality failure — re-fingerprint body alone.
                from crawler_ai.services.normalizer import fingerprint

                content_hash, low_quality = fingerprint(
                    normalized.markdown, self.overrides.min_article_chars
                )
                normalized.content_hash = content_hash
                normalized.low_quality = low_quality
        return await self._persist_normalized(url, existing, normalized, started_at)

    async def _persist_normalized(
        self, url: str, existing: Article | None, normalized: NormalizedArticle, started_at
    ) -> ArticleResult:
        """Stage 3: content-level dedupe, then update or insert. Source-agnostic."""
        if existing is not None:
            return await self._update_existing(url, existing, normalized, started_at)

        duplicate = await dedupe.find_duplicate_content(
            self.session, normalized.canonical_url, normalized.content_hash
        )
        if duplicate is not None:
            return await self._record_duplicate(url, duplicate, "duplicate_content")

        return await self._insert_new(url, normalized, started_at)

    async def _update_existing(
        self, url: str, existing: Article, normalized: NormalizedArticle, started_at
    ) -> ArticleResult:
        """force_refresh path: re-crawled a known URL; detect content updates."""
        existing.last_seen_at = utcnow()
        # RSS title hints / better extraction should land even when the body hash
        # is unchanged — otherwise force_refresh cannot repair blank/lead titles.
        if normalized.title and normalized.title != existing.title:
            existing.title = normalized.title
        # A null hash means the page was too thin to fingerprint, so we cannot tell
        # whether it changed — re-store it rather than call it unchanged.
        if normalized.content_hash is not None and normalized.content_hash == existing.content_hash:
            await self.session.flush()
            return await self._record_duplicate(url, existing, "duplicate_url")
        existing.title = normalized.title or existing.title
        existing.canonical_url = normalized.canonical_url or existing.canonical_url
        existing.published_at = normalized.published_at or existing.published_at
        existing.markdown = normalized.markdown
        existing.content_hash = normalized.content_hash
        existing.meta = normalized.metadata
        existing.crawled_at = utcnow()
        existing.status = self._article_status(normalized)
        await self._record_attempt(url, normalized.normalized_url, "success", existing, started_at)
        self.run.success_count += 1
        return self._result(existing, url, "updated", "success")

    async def _insert_new(
        self, url: str, normalized: NormalizedArticle, started_at
    ) -> ArticleResult:
        status = self._article_status(normalized)
        article = Article(
            source_id=self.source_id,
            url=url,
            normalized_url=normalized.normalized_url,
            canonical_url=normalized.canonical_url,
            domain=normalized.domain,
            title=normalized.title,
            published_at=normalized.published_at,
            markdown=normalized.markdown,
            raw_html=normalized.raw_html if self.include_html else None,
            content_hash=normalized.content_hash,
            meta=normalized.metadata,
            status=status,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(article)
                await self.session.flush()
        except IntegrityError:
            # Lost a race with a concurrent request that stored the same article.
            duplicate = await dedupe.find_by_normalized_url(
                self.session, normalized.normalized_url
            ) or await dedupe.find_duplicate_content(
                self.session, normalized.canonical_url, normalized.content_hash
            )
            if duplicate is not None:
                return await self._record_duplicate(url, duplicate, "duplicate_content")
            raise
        await self._record_attempt(url, normalized.normalized_url, "success", article, started_at)
        self.run.success_count += 1
        return self._result(article, url, "new", status)

    async def _record_duplicate(
        self, url: str, article: Article, dedupe_status: str
    ) -> ArticleResult:
        article.last_seen_at = utcnow()
        await self._record_attempt(url, normalize_url(url), dedupe_status, article, utcnow())
        self.run.duplicate_count += 1
        return self._result(
            article, url, dedupe_status, "success", include_content=self.return_existing
        )

    async def _record_failure(
        self, url: str, error: str, http_status: int | None, started_at
    ) -> ArticleResult:
        attempt = await self._record_attempt(url, normalize_url(url), "failed", None, started_at)
        attempt.http_status = http_status
        attempt.error_message = error[:2000]
        self.run.failure_count += 1
        return ArticleResult(url=url, dedupe_status="failed", status="failed", error_message=error)

    async def _record_rejected(self, url: str, reason: str) -> ArticleResult:
        attempt = await self._record_attempt(url, None, "skipped", None, utcnow())
        attempt.error_message = reason
        self.run.failure_count += 1
        return ArticleResult(
            url=url, dedupe_status="failed", status="rejected", error_message=reason
        )

    async def _record_attempt(
        self,
        url: str,
        normalized_url: str | None,
        status: str,
        article: Article | None,
        started_at,
    ) -> CrawlAttempt:
        attempt = CrawlAttempt(
            run_id=self.run.id if self.run else None,
            article_id=article.id if article is not None else None,
            source_id=self.source_id,
            url=url,
            normalized_url=normalized_url,
            status=status,
            started_at=started_at,
            finished_at=utcnow(),
        )
        self.session.add(attempt)
        await self.session.flush()
        return attempt

    def _result(
        self,
        article: Article | None,
        url: str,
        dedupe_status: str,
        status: str,
        include_content: bool = True,
    ) -> ArticleResult:
        return _article_result(
            article,
            url,
            dedupe_status,
            status,
            include_markdown=self.include_markdown,
            include_html=self.include_html,
            include_content=include_content,
        )

    @staticmethod
    def _article_status(normalized: NormalizedArticle) -> str:
        """Classify stored articles for search and inspection.

        Captcha/CDN interstitials → bot_challenge. Thin pages or blank titles →
        low_quality. Never mark blank-title or captcha rows as success.
        """
        if getattr(normalized, "bot_challenge", False):
            return "bot_challenge"
        if normalized.low_quality or not (normalized.title or "").strip():
            return "low_quality"
        return "success"

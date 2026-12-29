"""Dedupe state machine of CrawlPipeline: new / duplicate_url / duplicate_content / updated."""

from datetime import UTC, datetime

from sqlalchemy import func, select

from crawler_ai.models import Article, CrawlAttempt, Source
from crawler_ai.services.discovery import DiscoveredLink
from crawler_ai.services.pipeline import CrawlPipeline
from tests.conftest import FakeCrawlResult, long_markdown, normalized_item

URL_A = "https://news.example.com/2026/07/first-story"
URL_B = "https://news.example.com/2026/07/second-story"
URL_C = "https://news.example.com/2026/07/third-story"

PAYWALL = "Subscribe to continue reading this article."


async def run_pipeline(session, urls, **kwargs):
    """Drive one full run the way the API does, returning (run, results)."""
    pipeline = CrawlPipeline(session, **kwargs)
    await pipeline.start_run(source_count=0, url_count=len(urls))
    results = await pipeline.crawl_urls(urls)
    await pipeline.finish_run()
    return pipeline.run, results


async def run_ingest(session, items, **kwargs):
    """Drive one run through the no-crawl entry point, returning (run, results)."""
    pipeline = CrawlPipeline(session, **kwargs)
    await pipeline.start_run(source_count=0, url_count=len(items))
    results = await pipeline.ingest_items(items)
    await pipeline.finish_run()
    return pipeline.run, results


async def add_source(session, source_id: str, **config):
    """Register a source, with any keyword args as its per-source config overrides."""
    session.add(
        Source(
            id=source_id,
            name=source_id,
            discovery_url="https://news.example.com/feed",
            config=config,
        )
    )
    await session.commit()


async def count_articles(session) -> int:
    return (await session.execute(select(func.count()).select_from(Article))).scalar_one()


class TestUrlDedupe:
    async def test_new_url_is_stored(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(
            markdown=long_markdown("first"), metadata={"title": "First"}
        )
        run, results = await run_pipeline(session, [URL_A])

        assert [r.dedupe_status for r in results] == ["new"]
        assert results[0].status == "success"
        assert results[0].title == "First"
        assert run.success_count == 1
        assert await count_articles(session) == 1

    async def test_known_url_in_later_run_is_duplicate(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("first"))
        await run_pipeline(session, [URL_A])

        run, results = await run_pipeline(session, [URL_A])

        assert results[0].dedupe_status == "duplicate_url"
        assert run.duplicate_count == 1
        assert await count_articles(session) == 1

    async def test_repeated_url_within_one_batch_is_skipped(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("first"))

        _, results = await run_pipeline(session, [URL_A, URL_A])

        assert [r.dedupe_status for r in results] == ["new", "duplicate_url"]
        assert results[1].status == "skipped"
        assert await count_articles(session) == 1

    async def test_tracking_params_do_not_defeat_dedupe(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("first"))
        await run_pipeline(session, [URL_A])

        _, results = await run_pipeline(session, [f"{URL_A}?utm_source=newsletter"])

        assert results[0].dedupe_status == "duplicate_url"
        assert await count_articles(session) == 1


class TestContentDedupe:
    async def test_same_content_under_a_new_url_is_duplicate_content(self, session, fake_crawl):
        body = long_markdown("syndicated")
        fake_crawl[URL_A] = FakeCrawlResult(markdown=body)
        fake_crawl[URL_B] = FakeCrawlResult(markdown=body)

        _, first = await run_pipeline(session, [URL_A])
        run, second = await run_pipeline(session, [URL_B])

        assert second[0].dedupe_status == "duplicate_content"
        assert second[0].article_id == first[0].article_id
        assert run.duplicate_count == 1
        assert await count_articles(session) == 1

    async def test_shared_canonical_url_is_duplicate_content(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(
            markdown=long_markdown("original"), metadata={"canonical": URL_A}
        )
        # Different body, but the page declares URL_A as its canonical.
        fake_crawl[URL_B] = FakeCrawlResult(
            markdown=long_markdown("reprint"), metadata={"canonical": URL_A}
        )

        _, first = await run_pipeline(session, [URL_A])
        _, second = await run_pipeline(session, [URL_B])

        assert second[0].dedupe_status == "duplicate_content"
        assert second[0].article_id == first[0].article_id


class TestLowQualityContentIsNotFingerprinted:
    """Regression: thin pages all hash alike, so they must not dedupe on content_hash.

    Before the fix, the first empty page stored its hash (sha256 of "") and every later
    empty page — any source, any URL — came back as a duplicate_content of it.
    """

    async def test_empty_pages_from_different_urls_stay_separate(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown="")
        fake_crawl[URL_B] = FakeCrawlResult(markdown="   \n\n  ")

        _, results = await run_pipeline(session, [URL_A, URL_B])

        assert [r.dedupe_status for r in results] == ["new", "new"]
        assert results[0].article_id != results[1].article_id
        assert await count_articles(session) == 2

    async def test_shared_paywall_text_does_not_collapse_articles(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown=PAYWALL)
        fake_crawl[URL_B] = FakeCrawlResult(markdown=PAYWALL)
        fake_crawl[URL_C] = FakeCrawlResult(markdown=PAYWALL)

        _, results = await run_pipeline(session, [URL_A, URL_B, URL_C])

        assert [r.dedupe_status for r in results] == ["new", "new", "new"]
        assert await count_articles(session) == 3

    async def test_thin_page_is_stored_without_a_hash(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown=PAYWALL)

        _, results = await run_pipeline(session, [URL_A])

        article = await session.get(Article, results[0].article_id)
        assert article.status == "low_quality"
        assert article.content_hash is None

    async def test_captcha_page_is_bot_challenge_not_success(self, session, fake_crawl):
        body = "Let's confirm you are human\n\n" + ("pad " * 100)
        fake_crawl[URL_A] = FakeCrawlResult(
            markdown=body,
            metadata={"title": "Just a moment..."},
        )

        _, results = await run_pipeline(session, [URL_A])

        article = await session.get(Article, results[0].article_id)
        assert article.status == "bot_challenge"
        assert article.content_hash is None

    async def test_blank_title_is_not_success(self, session, fake_crawl):
        body = "\n".join(["![x](https://example.com/y.png)"] * 20 + ["短"] * 100)
        fake_crawl[URL_A] = FakeCrawlResult(markdown=body, metadata={})

        _, results = await run_pipeline(session, [URL_A])

        article = await session.get(Article, results[0].article_id)
        assert article.status == "low_quality"
        assert not (article.title or "").strip()

    async def test_full_length_content_still_dedupes(self, session, fake_crawl):
        """Guard: nulling thin hashes must not switch off content dedupe generally."""
        body = long_markdown("substantial")
        fake_crawl[URL_A] = FakeCrawlResult(markdown=body)
        fake_crawl[URL_B] = FakeCrawlResult(markdown=body)

        _, results = await run_pipeline(session, [URL_A, URL_B])

        assert [r.dedupe_status for r in results] == ["new", "duplicate_content"]
        assert await count_articles(session) == 1


class TestForceRefresh:
    async def test_changed_content_updates_the_article(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("draft"))
        _, first = await run_pipeline(session, [URL_A])

        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("corrected"))
        run, second = await run_pipeline(session, [URL_A], force_refresh=True)

        assert second[0].dedupe_status == "updated"
        assert second[0].article_id == first[0].article_id
        assert run.success_count == 1

        article = await session.get(Article, first[0].article_id)
        assert "corrected" in article.markdown
        assert await count_articles(session) == 1

    async def test_unchanged_content_is_a_duplicate(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("stable"))
        await run_pipeline(session, [URL_A])

        run, results = await run_pipeline(session, [URL_A], force_refresh=True)

        assert results[0].dedupe_status == "duplicate_url"
        assert run.duplicate_count == 1

    async def test_thin_page_that_later_fills_in_is_updated(self, session, fake_crawl):
        """A paywalled page that becomes readable must not stay stuck as low_quality."""
        fake_crawl[URL_A] = FakeCrawlResult(markdown=PAYWALL)
        _, first = await run_pipeline(session, [URL_A])

        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("now readable"))
        _, second = await run_pipeline(session, [URL_A], force_refresh=True)

        assert second[0].dedupe_status == "updated"
        article = await session.get(Article, first[0].article_id)
        assert article.status == "success"
        assert article.content_hash is not None

    async def test_without_force_refresh_a_known_url_is_not_recrawled(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("original"))
        _, first = await run_pipeline(session, [URL_A])

        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("changed"))
        _, second = await run_pipeline(session, [URL_A])

        assert second[0].dedupe_status == "duplicate_url"
        article = await session.get(Article, first[0].article_id)
        assert "original" in article.markdown


class TestFailures:
    async def test_failed_crawl_is_recorded(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(
            success=False, error_message="502 upstream", status_code=502
        )

        run, results = await run_pipeline(session, [URL_A])

        assert results[0].status == "failed"
        assert results[0].error_message == "502 upstream"
        assert run.failure_count == 1
        assert run.status == "failed"
        assert await count_articles(session) == 0

    async def test_crawler_exception_does_not_sink_the_run(self, session, fake_crawl):
        fake_crawl[URL_A] = RuntimeError("browser crashed")
        fake_crawl[URL_B] = FakeCrawlResult(markdown=long_markdown("survivor"))

        run, results = await run_pipeline(session, [URL_A, URL_B])

        assert results[0].status == "failed"
        assert results[1].dedupe_status == "new"
        assert (run.success_count, run.failure_count) == (1, 1)
        assert run.status == "partial_failure"

    async def test_unsafe_url_is_rejected_before_crawling(self, session, fake_crawl):
        _, results = await run_pipeline(session, ["ftp://news.example.com/story"])

        assert results[0].status == "rejected"
        assert "safety policy" in results[0].error_message
        assert await count_articles(session) == 0


class TestIngestItems:
    """ingest_items: same dedupe state machine, entered with content already in hand.

    These run with the `fake_crawl` fixture but register no stubs, so any URL that
    reached the crawler would come back `failed` — a `new` result is proof stage 2
    was skipped entirely.
    """

    async def test_item_is_stored_without_crawling(self, session, fake_crawl):
        run, results = await run_ingest(
            session, [normalized_item(URL_A, "post body", title="Post")]
        )

        assert results[0].dedupe_status == "new"
        assert results[0].title == "Post"
        assert run.success_count == 1

        article = await session.get(Article, results[0].article_id)
        assert article.markdown == "post body"

    async def test_known_url_is_duplicate(self, session, fake_crawl):
        await run_ingest(session, [normalized_item(URL_A, "post body")])

        run, results = await run_ingest(session, [normalized_item(URL_A, "post body")])

        assert results[0].dedupe_status == "duplicate_url"
        assert run.duplicate_count == 1
        assert await count_articles(session) == 1

    async def test_same_content_under_a_new_url_is_duplicate_content(self, session, fake_crawl):
        await run_ingest(session, [normalized_item(URL_A, "shared body")])

        _, results = await run_ingest(session, [normalized_item(URL_B, "shared body")])

        assert results[0].dedupe_status == "duplicate_content"
        assert await count_articles(session) == 1

    async def test_caller_supplied_hash_is_what_dedupes(self, session, fake_crawl):
        """The fingerprint is the caller's to choose — here, a stable item id.

        Two posts with different text but the same caller-supplied hash collapse,
        which the markdown-derived hash would never have done.
        """
        await run_ingest(session, [normalized_item(URL_A, "first wording", content_hash="id:99")])

        _, results = await run_ingest(
            session, [normalized_item(URL_B, "reworded entirely", content_hash="id:99")]
        )

        assert results[0].dedupe_status == "duplicate_content"
        assert await count_articles(session) == 1

    async def test_null_hash_leaves_short_items_separate(self, session, fake_crawl):
        """The escape hatch for sources whose items are legitimately short."""
        _, results = await run_ingest(
            session,
            [
                normalized_item(URL_A, "+1", content_hash=None, low_quality=True),
                normalized_item(URL_B, "+1", content_hash=None, low_quality=True),
            ],
        )

        assert [r.dedupe_status for r in results] == ["new", "new"]
        assert await count_articles(session) == 2

    async def test_unsafe_url_is_rejected(self, session, fake_crawl):
        _, results = await run_ingest(session, [normalized_item("ftp://example.com/post", "body")])

        assert results[0].status == "rejected"
        assert await count_articles(session) == 0

    async def test_results_stay_aligned_when_an_earlier_item_is_settled(self, session, fake_crawl):
        """Regression: stage 1 drops items, so stage 3 must index items by input position."""
        _, results = await run_ingest(
            session,
            [
                normalized_item("ftp://example.com/post", "rejected body"),
                normalized_item(URL_B, "kept body", title="Kept"),
            ],
        )

        assert results[0].status == "rejected"
        assert results[1].dedupe_status == "new"
        assert results[1].title == "Kept"

        article = await session.get(Article, results[1].article_id)
        assert article.markdown == "kept body"

    async def test_force_refresh_updates_changed_content(self, session, fake_crawl):
        _, first = await run_ingest(session, [normalized_item(URL_A, "original")])

        _, second = await run_ingest(
            session, [normalized_item(URL_A, "edited")], force_refresh=True
        )

        assert second[0].dedupe_status == "updated"
        assert second[0].article_id == first[0].article_id

        article = await session.get(Article, first[0].article_id)
        assert article.markdown == "edited"

    async def test_every_item_leaves_an_attempt_row(self, session, fake_crawl):
        run, _ = await run_ingest(
            session, [normalized_item(URL_A, "one"), normalized_item(URL_B, "two")]
        )

        attempts = list(
            (
                await session.execute(select(CrawlAttempt).where(CrawlAttempt.run_id == run.id))
            ).scalars()
        )
        assert len(attempts) == 2
        assert {a.status for a in attempts} == {"success"}


class TestPerSourceMinArticleChars:
    """A source whose items are legitimately short can lower the fingerprint threshold.

    At the global 300 the body below is `low_quality` and stored with no content_hash,
    which drops it out of content-level dedupe entirely.
    """

    BODY = "A short but complete post body."

    async def test_short_body_is_thin_without_an_override(self, session, fake_crawl):
        """Control for the two tests below."""
        fake_crawl[URL_A] = FakeCrawlResult(markdown=self.BODY)

        _, results = await run_pipeline(session, [URL_A])

        article = await session.get(Article, results[0].article_id)
        assert article.status == "low_quality"
        assert article.content_hash is None

    async def test_lowered_threshold_fingerprints_the_same_body(self, session, fake_crawl):
        await add_source(session, "shorts", min_article_chars=20)
        fake_crawl[URL_A] = FakeCrawlResult(markdown=self.BODY)

        _, results = await run_pipeline(session, [URL_A], source_id="shorts")

        article = await session.get(Article, results[0].article_id)
        assert article.status == "success"
        assert article.content_hash is not None

    async def test_lowered_threshold_restores_content_dedupe(self, session, fake_crawl):
        """The point of the override: short reposts collapse instead of piling up."""
        await add_source(session, "shorts", min_article_chars=20)
        fake_crawl[URL_A] = FakeCrawlResult(markdown=self.BODY)
        fake_crawl[URL_B] = FakeCrawlResult(markdown=self.BODY)

        _, results = await run_pipeline(session, [URL_A, URL_B], source_id="shorts")

        assert [r.dedupe_status for r in results] == ["new", "duplicate_content"]
        assert await count_articles(session) == 1

    async def test_other_sources_keep_the_global_threshold(self, session, fake_crawl):
        """The override is scoped to the source it is configured on."""
        await add_source(session, "shorts", min_article_chars=20)
        await add_source(session, "normal")
        fake_crawl[URL_A] = FakeCrawlResult(markdown=self.BODY)

        _, results = await run_pipeline(session, [URL_A], source_id="normal")

        article = await session.get(Article, results[0].article_id)
        assert article.content_hash is None

    async def test_invalid_override_falls_back_to_the_global_threshold(self, session, fake_crawl):
        """A typo in one source's config must not change how its articles are stored."""
        await add_source(session, "broken", min_article_chars="quite short")
        fake_crawl[URL_A] = FakeCrawlResult(markdown=self.BODY)

        _, results = await run_pipeline(session, [URL_A], source_id="broken")

        article = await session.get(Article, results[0].article_id)
        assert article.status == "low_quality"
        assert article.content_hash is None


class TestAudit:
    async def test_every_url_leaves_an_attempt_row(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(markdown=long_markdown("kept"))
        fake_crawl[URL_B] = FakeCrawlResult(success=False, error_message="timeout")

        run, _ = await run_pipeline(session, [URL_A, URL_B])

        attempts = list(
            (
                await session.execute(select(CrawlAttempt).where(CrawlAttempt.run_id == run.id))
            ).scalars()
        )
        assert {a.status for a in attempts} == {"success", "failed"}
        assert len(attempts) == 2


class TestRssPublishedAt:
    async def test_page_without_time_keeps_feed_pubdate(self, session, fake_crawl):
        published = datetime(2026, 11, 11, 1, 30, tzinfo=UTC)
        fake_crawl[URL_A] = FakeCrawlResult(
            markdown=long_markdown("udn"), metadata={"title": "page title"}
        )
        pipeline = CrawlPipeline(session)
        await pipeline.start_run(source_count=1, url_count=1)
        results = await pipeline.ingest_discovered(
            [
                DiscoveredLink(
                    url=URL_A, title="RSS title", published_at=published, content_html=None
                )
            ]
        )
        await pipeline.finish_run()

        article = await session.get(Article, results[0].article_id)
        assert article.published_at == published
        assert article.title == "RSS title"

    async def test_page_time_wins_over_feed(self, session, fake_crawl):
        page_time = "2026-11-12T08:00:00+00:00"
        fake_crawl[URL_A] = FakeCrawlResult(
            markdown=long_markdown("cna"),
            metadata={"title": "page", "article:published_time": page_time},
        )
        pipeline = CrawlPipeline(session)
        await pipeline.start_run(source_count=1, url_count=1)
        results = await pipeline.ingest_discovered(
            [
                DiscoveredLink(
                    url=URL_A,
                    title="RSS",
                    published_at=datetime(2026, 11, 1, tzinfo=UTC),
                )
            ]
        )
        await pipeline.finish_run()
        article = await session.get(Article, results[0].article_id)
        assert article.published_at == datetime.fromisoformat(page_time)

    async def test_duplicate_fills_missing_published_at(self, session, fake_crawl):
        fake_crawl[URL_A] = FakeCrawlResult(
            markdown=long_markdown("old"), metadata={"title": "Old"}
        )
        await run_pipeline(session, [URL_A])
        stored = (await session.execute(select(Article).where(Article.url == URL_A))).scalar_one()
        assert stored.published_at is None

        published = datetime(2026, 11, 11, 4, 0, tzinfo=UTC)
        pipeline = CrawlPipeline(session)
        await pipeline.start_run(source_count=1, url_count=1)
        results = await pipeline.ingest_discovered(
            [DiscoveredLink(url=URL_A, title="RSS", published_at=published)]
        )
        await pipeline.finish_run()

        assert results[0].dedupe_status == "duplicate_url"
        await session.refresh(stored)
        assert stored.published_at == published

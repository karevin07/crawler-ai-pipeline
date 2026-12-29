"""A crawl run validates its source before enqueueing."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from crawler_ai.api import runs
from crawler_ai.api.auth import require_auth
from crawler_ai.db import get_session
from crawler_ai.models import Article, CrawlAttempt, CrawlRun, Source

FEED = "https://news.example.com/feed"


@pytest.fixture
def enqueued(monkeypatch):
    """Capture arq enqueues instead of reaching Redis."""
    jobs = []

    class FakePool:
        async def enqueue_job(self, *args):
            jobs.append(args)

    async def _get_arq_pool():
        return FakePool()

    monkeypatch.setattr(runs, "get_arq_pool", _get_arq_pool)
    return jobs


def _client(session=None, *, authenticated=True) -> AsyncClient:
    app = FastAPI()
    app.include_router(runs.router)
    app.dependency_overrides[get_session] = lambda: session
    if authenticated:
        app.dependency_overrides[require_auth] = lambda: None
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def add_source(session, source_id, config):
    session.add(Source(id=source_id, name=source_id, discovery_url=FEED, config=config))
    await session.commit()


class TestCrawlSource:
    async def test_source_url_is_still_required(self, session, enqueued):
        async with _client(session) as client:
            response = await client.post("/runs", json={"limit": 5})

        assert response.status_code == 422
        assert "source_url is required" in response.json()["detail"]

    async def test_unsafe_source_url_is_rejected(self, session, enqueued):
        async with _client(session) as client:
            response = await client.post("/runs", json={"source_url": "ftp://news.example.com"})

        assert response.status_code == 422
        assert "safety policy" in response.json()["detail"]

    async def test_a_normal_run_is_queued(self, session, enqueued):
        async with _client(session) as client:
            response = await client.post("/runs", json={"source_url": FEED, "limit": 5})

        assert response.status_code == 202
        assert response.json()["status"] == "queued"
        assert enqueued[0][2] == FEED

    async def test_an_unknown_source_type_is_422(self, session, enqueued):
        await add_source(session, "weird", {"type": "unsupported"})

        async with _client(session) as client:
            response = await client.post("/runs", json={"source_id": "weird"})

        assert response.status_code == 422
        assert "unknown source type" in response.json()["detail"]

    async def test_an_unknown_source_id_is_still_404(self, session, enqueued):
        async with _client(session) as client:
            response = await client.post("/runs", json={"source_id": "nope", "source_url": FEED})

        assert response.status_code == 404


@pytest.mark.parametrize("path", ["/runs", f"/runs/{uuid4()}/attempts"])
async def test_read_routes_require_auth(path, monkeypatch):
    monkeypatch.setenv("API_TOKENS", "test-token")
    async with _client(authenticated=False) as client:
        assert (await client.get(path)).status_code == 401


async def test_list_runs_filters_and_pages_newest_first(session):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    old = CrawlRun(created_at=now, status="success", params={"source_id": "desk"})
    other = CrawlRun(created_at=now + timedelta(seconds=1), status="success")
    middle = CrawlRun(
        created_at=now + timedelta(seconds=2), status="failed", params={"source_id": "desk"}
    )
    newest = CrawlRun(
        created_at=now + timedelta(seconds=3),
        status="success",
        params={"source_id": "desk", "source_url": FEED},
    )
    session.add_all([newest, middle, other, old])
    await session.commit()

    async with _client(session) as client:
        default = (await client.get("/runs")).json()
        assert default["limit"] == 20 and default["offset"] == 0 and default["total"] == 4
        assert [row["run_id"] for row in default["items"]] == [
            str(run.id) for run in (newest, middle, other, old)
        ]
        filtered = (
            await client.get(
                "/runs", params={"limit": 1, "offset": 1, "status": "success", "source_id": "desk"}
            )
        ).json()
        assert filtered == {"total": 2, "limit": 1, "offset": 1, "items": [default["items"][-1]]}
        assert default["items"][0]["source_url"] == FEED
        assert (await client.get("/runs?limit=101")).status_code == 422
        assert (await client.get("/runs?offset=-1")).status_code == 422


async def test_attempts_retains_unmatched_rows_and_orders_them(session):
    run = CrawlRun(status="partial_failure")
    another_run = CrawlRun(status="running")
    article = Article(
        url=f"{FEED}/story?utm_source=example",
        canonical_url=f"{FEED}/story",
        title="The synthetic story",
        status="success",
        content_hash="sha256:fixture",
        meta={"ingest_source": "rss_content"},
    )
    session.add_all([run, another_run, article])
    await session.flush()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    miss = CrawlAttempt(
        run_id=run.id,
        url=f"{FEED}/missing",
        started_at=now,
        status="failed",
        http_status=404,
        error_message="fixture missing",
    )
    match = CrawlAttempt(
        run_id=run.id,
        article_id=article.id,
        source_id="desk",
        url=f"{FEED}/copy?utm_source=test",
        normalized_url=f"{FEED}/copy",
        started_at=now + timedelta(seconds=1),
        finished_at=now + timedelta(seconds=2),
        status="duplicate_content",
        http_status=200,
    )
    session.add_all([match, miss])
    await session.commit()

    async with _client(session) as client:
        assert (await client.get(f"/runs/{uuid4()}/attempts")).status_code == 404
        empty = (await client.get(f"/runs/{another_run.id}/attempts")).json()
        assert empty == {"run_id": str(another_run.id), "items": []}
        response = await client.get(f"/runs/{run.id}/attempts")
    assert response.status_code == 200
    assert response.json()["run_id"] == str(run.id)
    missed, matched = response.json()["items"]
    assert missed["attempt_id"] == str(miss.id)
    assert missed["http_status"] == 404 and missed["error_message"] == "fixture missing"
    assert missed["article_id"] is None and missed["matched_url"] is None
    assert missed["has_content_hash"] is False
    assert matched == {
        "attempt_id": str(match.id),
        "run_id": str(run.id),
        "article_id": str(article.id),
        "source_id": "desk",
        "url": match.url,
        "normalized_url": match.normalized_url,
        "status": "duplicate_content",
        "http_status": 200,
        "error_message": None,
        "started_at": "2026-01-01T00:00:01Z",
        "finished_at": "2026-01-01T00:00:02Z",
        "article_title": article.title,
        "article_status": "success",
        "matched_url": article.url,
        "matched_canonical_url": article.canonical_url,
        "has_content_hash": True,
        "ingest_source": "rss_content",
    }

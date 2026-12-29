"""Source validation on the /news endpoints."""

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from crawler_ai.api import news
from crawler_ai.api.auth import require_auth
from crawler_ai.db import get_session
from crawler_ai.models import Source
from tests.conftest import FakeCrawlResult, long_markdown

ARTICLE_URL = "https://news.example.com/2026/07/a-story"


def _client(session) -> AsyncClient:
    app = FastAPI()
    app.include_router(news.router)
    app.dependency_overrides[get_session] = lambda: session
    # Auth is covered by test_auth.py; these tests are about source validation.
    app.dependency_overrides[require_auth] = lambda: None
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


class TestSourceUrlSafety:
    """Regression: the SSRF guard is async, so an unawaited call was always truthy.

    `if not is_public_http_url(...)` tested a coroutine object — never false — and the
    source URL went to discovery unchecked, which fetches it. Only `/news/*` was
    affected; `/runs` and the worker awaited it correctly.
    """

    async def test_extract_rejects_an_unsafe_source_url(self, session, fake_crawl):
        async with _client(session) as client:
            response = await client.post(
                "/news/extract", json={"source_url": "ftp://news.example.com/feed"}
            )

        assert response.status_code == 422
        assert "safety policy" in response.json()["detail"]

    async def test_discover_rejects_an_unsafe_source_url(self, session, fake_crawl):
        async with _client(session) as client:
            response = await client.post(
                "/news/discover", json={"url": "ftp://news.example.com/feed"}
            )

        assert response.status_code == 422


class TestUnknownSource:
    async def test_crawl_with_unknown_source_is_404(self, session, fake_crawl):
        """Unvalidated, this reached the insert and blew up as an FK IntegrityError (500)."""
        fake_crawl[ARTICLE_URL] = FakeCrawlResult(markdown=long_markdown("story"))

        async with _client(session) as client:
            response = await client.post(
                "/news/crawl", json={"urls": [ARTICLE_URL], "source_id": "does_not_exist"}
            )

        assert response.status_code == 404
        assert "does_not_exist" in response.json()["detail"]

    async def test_crawl_with_known_source_succeeds(self, session, fake_crawl):
        session.add(Source(id="known", name="Known", discovery_url="https://news.example.com/feed"))
        await session.commit()
        fake_crawl[ARTICLE_URL] = FakeCrawlResult(markdown=long_markdown("story"))

        async with _client(session) as client:
            response = await client.post(
                "/news/crawl", json={"urls": [ARTICLE_URL], "source_id": "known"}
            )

        assert response.status_code == 200
        assert response.json()["results"][0]["dedupe_status"] == "new"

    async def test_crawl_without_source_id_succeeds(self, session, fake_crawl):
        fake_crawl[ARTICLE_URL] = FakeCrawlResult(markdown=long_markdown("story"))

        async with _client(session) as client:
            response = await client.post("/news/crawl", json={"urls": [ARTICLE_URL]})

        assert response.status_code == 200

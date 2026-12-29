"""Config validation on POST /sources."""

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from crawler_ai.api import sources
from crawler_ai.api.auth import require_auth
from crawler_ai.db import get_session

FEED = "https://news.example.com/feed"


def _client(session) -> AsyncClient:
    app = FastAPI()
    app.include_router(sources.router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[require_auth] = lambda: None
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _payload(**config) -> dict:
    return {"id": "s", "name": "S", "discovery_url": FEED, "config": config}


class TestConfigValidation:
    async def test_valid_override_is_stored(self, session):
        async with _client(session) as client:
            response = await client.post("/sources", json=_payload(min_article_chars=30))

        assert response.status_code == 200
        assert response.json()["config"]["min_article_chars"] == 30

    async def test_invalid_override_is_422(self, session):
        """Storing it would be worse: the value is silently ignored at crawl time."""
        async with _client(session) as client:
            response = await client.post("/sources", json=_payload(min_article_chars="short"))

        assert response.status_code == 422
        assert "invalid source config" in response.json()["detail"]

    async def test_unrelated_config_keys_are_accepted(self, session):
        async with _client(session) as client:
            response = await client.post("/sources", json=_payload(notes="flaky after 9pm"))

        assert response.status_code == 200
        assert response.json()["config"]["notes"] == "flaky after 9pm"

    async def test_config_may_be_omitted(self, session):
        async with _client(session) as client:
            response = await client.post(
                "/sources", json={"id": "s", "name": "S", "discovery_url": FEED}
            )

        assert response.status_code == 200

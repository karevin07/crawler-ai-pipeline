import asyncio
import socket

import pytest

from crawler_ai.services.urlnorm import (
    content_hash,
    domain_of,
    is_allowed_crawl_url,
    is_public_http_url,
    normalize_url,
)


class TestNormalizeUrl:
    def test_lowercases_scheme_and_host(self):
        assert normalize_url("HTTPS://Example.COM/News/Item") == "https://example.com/News/Item"

    def test_strips_fragment(self):
        assert normalize_url("https://example.com/a#section") == "https://example.com/a"

    def test_strips_tracking_params_keeps_others(self):
        url = "https://example.com/a?utm_source=x&id=42&fbclid=abc"
        assert normalize_url(url) == "https://example.com/a?id=42"

    def test_sorts_query_params(self):
        assert normalize_url("https://example.com/a?b=2&a=1") == normalize_url(
            "https://example.com/a?a=1&b=2"
        )

    def test_removes_default_port(self):
        assert normalize_url("https://example.com:443/a") == "https://example.com/a"
        assert normalize_url("http://example.com:80/a") == "http://example.com/a"
        assert normalize_url("https://example.com:8443/a") == "https://example.com:8443/a"

    def test_strips_trailing_slash_except_root(self):
        assert normalize_url("https://example.com/news/") == "https://example.com/news"
        assert normalize_url("https://example.com/") == "https://example.com/"
        assert normalize_url("https://example.com") == "https://example.com/"

    def test_strips_credentials(self):
        assert normalize_url("https://user:pass@example.com/a") == "https://example.com/a"


class TestContentHash:
    def test_whitespace_insensitive(self):
        assert content_hash("Hello   world\n") == content_hash("hello world")

    def test_prefix_and_difference(self):
        a, b = content_hash("article one"), content_hash("article two")
        assert a.startswith("sha256:")
        assert a != b


class TestDomainOf:
    def test_extracts_host(self):
        assert domain_of("https://News.Example.com/news/x") == "news.example.com"

    def test_no_host(self):
        assert domain_of("not a url") is None


class TestIsPublicHttpUrl:
    async def test_rejects_non_http_schemes(self):
        assert not await is_public_http_url("file:///etc/passwd")
        assert not await is_public_http_url("ftp://example.com/x")

    async def test_rejects_localhost_and_private(self):
        assert not await is_public_http_url("http://localhost/x")
        assert not await is_public_http_url("http://127.0.0.1/x")
        assert not await is_public_http_url("http://192.0.2.10/x")

    async def test_allows_private_when_enabled(self):
        assert await is_public_http_url("http://127.0.0.1/x", allow_private=True)

    async def test_allows_public_ip(self, monkeypatch):
        def fake_getaddrinfo(*args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.4.4", 0))]

        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
        assert await is_public_http_url("https://news.example.com/x")

    async def test_does_not_block_the_event_loop(self, monkeypatch):
        """The resolve must yield to the loop."""
        monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [])
        ticks = 0

        async def tick() -> None:
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0)

        ticker = asyncio.create_task(tick())
        await asyncio.sleep(0)
        await is_public_http_url("https://news.example.com/x")
        ticker.cancel()

        # A blocking getaddrinfo would have frozen the loop, leaving the ticker stuck.
        assert ticks > 1


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("http://fixtures:8080/feed.xml", True),
        ("http://fixtures:8081/feed.xml", False),
        ("http://db:5432/feed.xml", False),
        ("https://news.example.com/feed.xml", False),
    ],
)
async def test_demo_only_accepts_fixture_origin(monkeypatch, url, allowed):
    monkeypatch.setenv("LOCAL_FIXTURE_ORIGIN", "http://fixtures:8080")
    assert await is_allowed_crawl_url(url) is allowed

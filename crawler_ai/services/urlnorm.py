"""URL normalization, content hashing, and crawl-target safety checks."""

import asyncio
import hashlib
import ipaddress
import re
import socket
from urllib.parse import urlsplit

from crawler_ai.config import get_settings
from crawler_ai.url_keys import normalize_url as normalize_url


def domain_of(url: str) -> str | None:
    host = urlsplit(url).hostname
    return host.lower() if host else None


def content_hash(text: str) -> str:
    """Hash normalized article text so trivial whitespace changes do not change the hash."""
    normalized = re.sub(r"\s+", " ", text).strip().lower()
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


async def is_public_http_url(url: str, allow_private: bool = False) -> bool:
    """Reject non-HTTP schemes and private/loopback/link-local crawl targets (SSRF guard).

    Async because it has to resolve the hostname. `socket.getaddrinfo` blocks, and this
    runs once per URL in a batch, so calling it directly would stall the event loop —
    and with it every other request the process is serving — for the whole resolve.
    `loop.getaddrinfo` hands the lookup to a thread instead.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False
    host = parts.hostname
    if not host:
        return False
    if allow_private:
        return True
    if host == "localhost" or host.endswith((".local", ".internal")):
        return False
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    return True


async def is_allowed_crawl_url(url: str) -> bool:
    """In the demo, accept crawl targets on the fixture origin only."""
    settings = get_settings()
    if not settings.local_fixture_origin:
        return await is_public_http_url(url, settings.allow_private_networks)
    target = urlsplit(url)
    fixture = urlsplit(settings.local_fixture_origin)
    return (
        target.scheme in ("http", "https")
        and bool(target.netloc)
        and (target.scheme, target.netloc) == (fixture.scheme, fixture.netloc)
    )

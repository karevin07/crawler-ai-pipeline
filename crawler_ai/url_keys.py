"""Dependency-free normalized URL key shared by ingestion and offline lookup."""

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAM_PATTERNS = re.compile(
    r"^(utm_\w+|gclid|fbclid|igshid|mc_cid|mc_eid|ref|ref_src|cmpid|ncid|guccounter|guce_referrer\w*)$",
    re.IGNORECASE,
)

DEFAULT_PORTS = {"http": "80", "https": "443"}


def normalize_url(url: str) -> str:
    """Normalize a URL for dedupe lookups.

    Lowercases scheme/host, removes default ports, strips fragments and known
    tracking query parameters, sorts remaining query parameters, and removes a
    trailing slash from non-root paths.
    """
    url = url.strip()
    scheme, netloc, path, query, _fragment = urlsplit(url)
    scheme = scheme.lower()
    netloc = netloc.lower()

    if "@" in netloc:
        netloc = netloc.rsplit("@", 1)[1]
    host, _, port = netloc.partition(":")
    if port and DEFAULT_PORTS.get(scheme) == port:
        netloc = host

    params = [
        (k, v)
        for k, v in parse_qsl(query, keep_blank_values=True)
        if not TRACKING_PARAM_PATTERNS.match(k)
    ]
    query = urlencode(sorted(params))

    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    if not path:
        path = "/"

    return urlunsplit((scheme, netloc, path, query, ""))

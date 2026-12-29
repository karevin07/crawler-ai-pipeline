"""A common read interface over the crawler API and its synthetic snapshot."""

import json
import os
import re
from pathlib import Path

import httpx

from crawler_ai.url_keys import normalize_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = PROJECT_ROOT / "demo" / "snapshot.json"
FIXTURE_ORIGIN = "http://fixtures:8080"
SOURCE_ID = "synthetic-desk"
FEEDS = ("feed.xml", "replay.xml")
LOOKUP_FIELDS = {
    "url": "normalized_url",
    "canonical_url": "canonical_url",
    "content_hash": "content_hash",
}


class ClientError(Exception):
    """A reader error safe to display in the app."""


def first_api_token() -> str:
    return next(
        (part.strip() for part in os.getenv("API_TOKENS", "").split(",") if part.strip()), ""
    )


def api_token() -> str:
    return os.getenv("CRAWLER_API_TOKEN", "").strip() or first_api_token()


class LiveClient:
    def __init__(self, base_url, token, *, transport=None):
        try:
            url = httpx.URL(base_url)
        except httpx.InvalidURL as exc:
            raise ClientError("Set CRAWLER_API_URL to an HTTP or HTTPS API address.") from exc
        if url.scheme not in {"http", "https"} or not url.host or url.userinfo:
            raise ClientError("Set CRAWLER_API_URL to an HTTP or HTTPS API address.")
        if not token:
            raise ClientError("Set CRAWLER_API_TOKEN or API_TOKENS for Live API mode.")
        self.http = httpx.Client(
            base_url=url,
            headers={"Authorization": f"Bearer {token}"},
            trust_env=False,
            timeout=10,
            transport=transport,
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.http.close()

    def request(self, method, path, **kwargs):
        try:
            response = self.http.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            raise ClientError(f"Crawler API returned HTTP {exc.response.status_code}.") from None
        except (httpx.RequestError, ValueError):
            raise ClientError(
                "Could not read a response from the configured crawler API."
            ) from None

    def health(self):
        return self.request("GET", "/health")

    def sources(self):
        return self.request("GET", "/sources")

    def list_runs(self, *, limit=20, offset=0, status=None, source_id=None):
        params = {"limit": limit, "offset": offset}
        params.update(
            {
                key: value
                for key, value in {
                    "status": status,
                    "source_id": source_id,
                }.items()
                if value is not None
            }
        )
        return self.request("GET", "/runs", params=params)

    def attempts(self, run_id):
        return self.request("GET", f"/runs/{run_id}/attempts")["items"]

    def search_articles(self, **filters):
        return self.request("POST", "/articles/search", json=filters)

    def article(self, article_id):
        return self.request("GET", f"/articles/{article_id}")

    def lookup(self, **keys):
        return self.request("POST", "/articles/lookup", json=keys)

    def enqueue(self, feed):
        if feed not in FEEDS:
            raise ValueError("Unknown demo feed.")
        origin = os.getenv("DEMO_FIXTURES_ORIGIN", FIXTURE_ORIGIN).rstrip("/")
        source = os.getenv("DEMO_SOURCE_ID", SOURCE_ID)
        return self.request(
            "POST", "/runs", json={"source_url": f"{origin}/{feed}", "source_id": source}
        )

    def run(self, run_id):
        return self.request("GET", f"/runs/{run_id}")


def validate_snapshot(snapshot):
    """Check the version, collection types, and links the offline reader relies on."""
    if not isinstance(snapshot, dict) or snapshot.get("version") != 1:
        raise ValueError("Unsupported synthetic snapshot version.")
    types = {"health": dict, "sources": list, "runs": list, "attempts": dict, "articles": list}
    if any(not isinstance(snapshot.get(key), kind) for key, kind in types.items()):
        raise ValueError("Incomplete synthetic snapshot.")
    run_ids = {run["run_id"] for run in snapshot["runs"]}
    article_ids = {article["article_id"] for article in snapshot["articles"]}
    if run_ids != snapshot["attempts"].keys():
        raise ValueError("Snapshot attempts must correspond to exported runs.")
    for run_id, rows in snapshot["attempts"].items():
        if any(
            attempt["run_id"] != run_id
            or (attempt["article_id"] is not None and attempt["article_id"] not in article_ids)
            for attempt in rows
        ):
            raise ValueError("Snapshot attempt refers to an unavailable run or article.")
    return snapshot


def _page(items, limit, offset):
    return {
        "total": len(items),
        "limit": limit,
        "offset": offset,
        "items": items[offset : offset + limit],
    }


class SnapshotClient:
    def __init__(self, path=SNAPSHOT_PATH):
        try:
            self.data = validate_snapshot(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, KeyError, TypeError, ValueError):
            raise ClientError("Could not read the bundled synthetic snapshot.") from None

    def health(self):
        return self.data["health"]

    def sources(self):
        return self.data["sources"]

    def list_runs(self, *, limit=20, offset=0, status=None, source_id=None):
        items = [
            run
            for run in self.data["runs"]
            if (status is None or run["status"] == status)
            and (source_id is None or run["source_id"] == source_id)
        ]
        return _page(items, limit, offset)

    def attempts(self, run_id):
        return self.data["attempts"][run_id]

    def search_articles(self, *, query=None, source_id=None, status=None, limit=20, offset=0):
        pattern = None
        if query:
            # The API uses PostgreSQL ILIKE, where % and _ are wildcards.
            pattern = re.compile(re.escape(query).replace("%", ".*").replace("_", "."), re.I | re.S)
        items = [
            row
            for row in self.data["articles"]
            if (source_id is None or row["source_id"] == source_id)
            and (status is None or row["status"] == status)
            and (
                pattern is None
                or any(pattern.search(row[field] or "") for field in ("title", "markdown"))
            )
        ]
        return _page(items, limit, offset)

    def article(self, article_id):
        return next(row for row in self.data["articles"] if row["article_id"] == article_id)

    def lookup(self, **keys):
        for field, stored_field in LOOKUP_FIELDS.items():
            if value := keys.get(field):
                key = value if field == "content_hash" else normalize_url(value)
                for article in self.data["articles"]:
                    if article.get(stored_field) == key:
                        return {
                            "exists": True,
                            "article_id": article["article_id"],
                            "matched_by": field,
                        }
        return {"exists": False, "article_id": None, "matched_by": None}


def all_pages(fetch):
    """Iterate a paginated API that returns its effective limit and total."""
    offset = 0
    while True:
        page = fetch(limit=100, offset=offset)
        items = page["items"]
        yield from items
        offset += len(items)
        if not items or offset >= page["total"]:
            return

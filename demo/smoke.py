"""Exercise the Compose demo through its public HTTP API on an empty database."""

import argparse
import json
import os
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

FIXTURES = "http://fixtures:8080"
SOURCE = "synthetic-desk"
REPAIR = f"{FIXTURES}/news/repair-library"
GARDEN = f"{FIXTURES}/news/pollinator-route.html"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8765")
    args = parser.parse_args()
    tokens = [value.strip() for value in os.getenv("API_TOKENS", "").split(",") if value.strip()]
    require(tokens, "Set API_TOKENS to the bearer token used to start Compose.")
    opener = build_opener(ProxyHandler({}))

    def request(path, body=None, authenticated=True):
        headers = {"Authorization": f"Bearer {tokens[0]}"} if authenticated else {}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        url = f"{args.api.rstrip('/')}{path}"
        with opener.open(Request(url, data=data, headers=headers), timeout=10) as response:
            return response.status, json.load(response)

    def json_body(path, body=None):
        return request(path, body)[1]

    def search(**filters):
        return json_body("/articles/search", {"source_id": SOURCE, **filters})

    def crawl(feed, expected):
        code, queued = request("/runs", {"source_id": SOURCE, "source_url": f"{FIXTURES}/{feed}"})
        require(code == 202 and queued["status"] == "queued", f"Expected a queued run: {queued}")
        run_id = queued["run_id"]
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            run = json_body(f"/runs/{run_id}")
            if run["status"] not in {"queued", "running"}:
                counts = tuple(
                    run[key] for key in ("success_count", "duplicate_count", "failure_count")
                )
                require(
                    run["status"] == "success" and counts == expected and run["finished_at"],
                    f"Unexpected outcome for {feed}: {run}",
                )
                print(f"{feed} → {run_id}: queued → success; saved/duplicate/failed = {counts}")
                return
            time.sleep(0.5)
        raise SystemExit(f"Run {run_id} did not finish in 120 seconds.")

    require(json_body("/health")["database"] == "ok", "PostgreSQL health check failed.")
    try:
        request("/sources", authenticated=False)
    except HTTPError as exc:
        require(exc.code == 401, f"Expected unauthenticated request to return 401: {exc}")
        print("Unauthenticated GET /sources → 401")
    else:
        raise SystemExit("GET /sources allowed a request without a bearer token.")
    require(search()["total"] == 0, "Start with an empty demo database to verify these counts.")

    crawl("feed.xml", (3, 2, 0))
    crawl("replay.xml", (0, 1, 0))

    good = search(status="success", query="Cedar Bay", excerpt_chars=120)
    thin = search(status="low_quality")
    require(good["total"] == 2 and thin["total"] == 1, f"Unexpected search results: {good}, {thin}")
    require(all(row["excerpt"] for row in good["items"]), "Search excerpts are missing.")
    thin_article = json_body(f"/articles/{thin['items'][0]['article_id']}")
    require(thin_article["content_hash"] is None, "The thin article should have no fingerprint.")

    repair = json_body("/articles/lookup", {"url": REPAIR + "?utm_term=smoke#notes"})
    garden = json_body("/articles/lookup", {"canonical_url": GARDEN + "?utm_source=smoke"})
    require(repair["matched_by"] == "url", f"Normalized URL lookup failed: {repair}")
    require(garden["matched_by"] == "canonical_url", f"Canonical lookup failed: {garden}")

    repair_article = json_body(f"/articles/{repair['article_id']}")
    garden_article = json_body(f"/articles/{garden['article_id']}")
    require(
        repair_article["normalized_url"] == REPAIR
        and repair_article["metadata"]["ingest_source"] == "rss_content"
        and "fictional Cedar Bay repair library" in repair_article["markdown"]
        and repair_article["published_at"] == "2026-09-05T09:00:00Z",
        "RSS normalization did not preserve the expected body, URL, and publication time.",
    )
    require(
        garden_article["canonical_url"] == GARDEN
        and "student volunteers" in garden_article["markdown"],
        "HTML crawl did not preserve the canonical URL and article text.",
    )
    fingerprint = json_body("/articles/lookup", {"content_hash": repair_article["content_hash"]})
    require(
        fingerprint["matched_by"] == "content_hash"
        and fingerprint["article_id"] == repair["article_id"],
        f"Fingerprint lookup failed: {fingerprint}",
    )

    print("Search → 2 success, 1 low_quality (no fingerprint)")
    print("Article detail → RSS text and timestamp, HTML text and canonical URL")
    print("Lookup → normalized URL, canonical URL, and content fingerprint")


if __name__ == "__main__":
    main()

"""Export the synthetic fixture runs and articles after running demo/smoke.py."""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from dashboard.client import (
    FEEDS,
    FIXTURE_ORIGIN,
    SNAPSHOT_PATH,
    SOURCE_ID,
    ClientError,
    LiveClient,
    all_pages,
    first_api_token,
    validate_snapshot,
)

PRIVATE_TEXT = re.compile(r"(?i)(?:\bBearer\s|/home/|/Users/|/tmp/|file://|[a-z]:\\)")
URL_FIELDS = {
    "url",
    "source_url",
    "normalized_url",
    "canonical_url",
    "matched_url",
    "matched_canonical_url",
    "discovery_url",
}


def fixture_url(url):
    if not url:
        return True
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" == FIXTURE_ORIGIN and (
        parts.path in {f"/{feed}" for feed in FEEDS} or parts.path.startswith("/news/")
    )


def export_snapshot(client):
    sources = client.sources()
    if {source["id"] for source in sources} != {SOURCE_ID}:
        raise ValueError("Export requires a dedicated synthetic demo database.")
    runs = list(all_pages(client.list_runs))
    if {run["source_url"] for run in runs} != {f"{FIXTURE_ORIGIN}/{feed}" for feed in FEEDS}:
        raise ValueError("Run both synthetic feeds with demo/smoke.py before exporting.")
    if any(run["source_id"] != SOURCE_ID or run["status"] != "success" for run in runs):
        raise ValueError("Export requires completed, successful synthetic runs.")
    attempts = {run["run_id"]: client.attempts(run["run_id"]) for run in runs}
    articles = [
        client.article(summary["article_id"]) for summary in all_pages(client.search_articles)
    ]
    if not articles or any(article["source_id"] != SOURCE_ID for article in articles):
        raise ValueError("Only synthetic demo articles can be exported.")
    for source in sources:
        source["config"] = {
            key: value
            for key, value in (source["config"] or {}).items()
            if key == "article_url_patterns"
        }
    for article in articles:
        ingest = (article["metadata"] or {}).get("ingest_source")
        article["metadata"] = {"ingest_source": ingest} if ingest == "rss_content" else {}
    for record in [
        *sources,
        *runs,
        *articles,
        *(row for rows in attempts.values() for row in rows),
    ]:
        if any(not fixture_url(value) for key, value in record.items() if key in URL_FIELDS):
            raise ValueError("Snapshot contains a URL outside the synthetic fixture origin.")
    return validate_snapshot(
        {
            "version": 1,
            "health": client.health(),
            "sources": sources,
            "runs": runs,
            "attempts": attempts,
            "articles": articles,
        }
    )


def write_snapshot(client, path, token):
    snapshot = export_snapshot(client)
    output = json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n"
    if (token and token in output) or PRIVATE_TEXT.search(output):
        raise ValueError("Snapshot contains credential-like text or a local path.")
    path.write_text(output, encoding="utf-8")
    return snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8765")
    parser.add_argument("--output", type=Path, default=SNAPSHOT_PATH)
    args = parser.parse_args()
    token = first_api_token()
    try:
        with LiveClient(args.api, token) as client:
            result = write_snapshot(client, args.output, token)
    except (ClientError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Exported {len(result['runs'])} runs and {len(result['articles'])} synthetic articles.")


if __name__ == "__main__":
    main()

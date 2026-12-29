import json
from copy import deepcopy

import httpx
import pytest

from dashboard.client import (
    FIXTURE_ORIGIN,
    SNAPSHOT_PATH,
    SOURCE_ID,
    ClientError,
    LiveClient,
    SnapshotClient,
    all_pages,
    api_token,
    validate_snapshot,
)
from demo.export_snapshot import write_snapshot


@pytest.fixture
def example_snapshot():
    story = f"{FIXTURE_ORIGIN}/news/story"
    return {
        "version": 1,
        "health": {"database": "ok"},
        "sources": [{"id": SOURCE_ID, "discovery_url": f"{FIXTURE_ORIGIN}/feed.xml", "config": {}}],
        "runs": [
            {
                "run_id": key,
                "source_id": SOURCE_ID,
                "status": "success",
                "source_url": f"{FIXTURE_ORIGIN}/{feed}",
            }
            for key, feed in [("replay", "replay.xml"), ("first", "feed.xml")]
        ],
        "attempts": {
            "replay": [{"run_id": "replay", "article_id": "story"}],
            "first": [{"run_id": "first", "article_id": "story"}],
        },
        "articles": [
            {
                "article_id": "story",
                "source_id": SOURCE_ID,
                "normalized_url": story,
                "canonical_url": story,
                "content_hash": "sha256:example",
                "status": "success",
                "title": "Seed library",
                "markdown": "Volunteers shared packets.",
                "metadata": {
                    "ingest_source": "rss_content",
                    "unused_provider_response": "discarded",
                },
            }
        ],
    }


@pytest.fixture
def snapshot_client(tmp_path, example_snapshot):
    path = tmp_path / "sample.json"
    path.write_text(json.dumps(example_snapshot))
    return SnapshotClient(path)


def test_lookup_matches_three_shared_keys_in_order(snapshot_client):
    url = snapshot_client.article("story")["normalized_url"]
    for filters, matched_by in [
        ({"url": url + "?utm_source=feed#top", "content_hash": "sha256:example"}, "url"),
        ({"canonical_url": url + "/?utm_medium=example"}, "canonical_url"),
        ({"url": "https://example.test/", "content_hash": "sha256:example"}, "content_hash"),
    ]:
        assert snapshot_client.lookup(**filters) == {
            "exists": True,
            "article_id": "story",
            "matched_by": matched_by,
        }
    assert snapshot_client.lookup(content_hash="sha256:absent")["exists"] is False


def test_snapshot_search_filters_and_pages(snapshot_client):
    assert snapshot_client.search_articles(query="vOLUNTEERS", source_id=SOURCE_ID)["total"] == 1
    assert snapshot_client.search_articles(query="seed", status="low_quality")["total"] == 0
    assert snapshot_client.search_articles(offset=1)["items"] == []
    assert (
        snapshot_client.list_runs(limit=1, offset=1, status="success")["items"][0]["run_id"]
        == "first"
    )
    assert snapshot_client.list_runs(source_id="unknown")["total"] == 0
    assert snapshot_client.attempts("first")[0]["article_id"] == "story"


def test_snapshot_rejects_unknown_version_and_dangling_links(example_snapshot):
    with pytest.raises(ValueError, match="version"):
        validate_snapshot({**example_snapshot, "version": 9})
    example_snapshot["articles"] = []
    with pytest.raises(ValueError, match="unavailable"):
        validate_snapshot(example_snapshot)


def test_live_client_uses_bearer_and_the_public_api():
    def send(request):
        assert request.headers["Authorization"] == "Bearer test-token"
        if request.url.path == "/runs":
            assert request.url.params["status"] == "success"
            assert request.url.params["offset"] == "3"
            return httpx.Response(200, json={"items": []})
        assert request.url.path == "/articles/lookup"
        assert json.loads(request.content) == {"url": "https://example.test/a"}
        return httpx.Response(200, json={"exists": True})

    with LiveClient("http://api:8000", "test-token", transport=httpx.MockTransport(send)) as client:
        assert client.list_runs(status="success", offset=3) == {"items": []}
        assert client.lookup(url="https://example.test/a") == {"exists": True}


def test_live_client_reports_errors_without_echoing_secrets():
    transport = httpx.MockTransport(lambda _: httpx.Response(401, text="private"))
    with (
        LiveClient("http://api:8000", "test-token", transport=transport) as client,
        pytest.raises(ClientError, match=r"^Crawler API returned HTTP 401\.$"),
    ):
        client.sources()


def test_token_uses_override_then_first_configured_value(monkeypatch):
    monkeypatch.setenv("API_TOKENS", ", first , second ")
    monkeypatch.setenv("CRAWLER_API_TOKEN", "override")
    assert api_token() == "override"
    monkeypatch.delenv("CRAWLER_API_TOKEN")
    assert api_token() == "first"


def test_all_pages_advances_by_actual_rows():
    def fetch(limit, offset):
        assert limit == 100
        return {"total": 3, "items": [1, 2, 3][offset : offset + 2]}

    assert list(all_pages(fetch)) == [1, 2, 3]


def test_export_round_trip_discards_unrelated_metadata(tmp_path, snapshot_client):
    path = tmp_path / "snapshot.json"
    write_snapshot(snapshot_client, path, "test-token")
    exported = SnapshotClient(path)
    assert exported.article("story")["metadata"] == {"ingest_source": "rss_content"}
    assert exported.lookup(content_hash="sha256:example")["article_id"] == "story"


@pytest.mark.parametrize("unsafe", ["/Users/local/private.txt", "test-token"])
def test_export_rejects_private_text(tmp_path, snapshot_client, unsafe):
    snapshot_client.data = deepcopy(snapshot_client.data)
    snapshot_client.data["articles"][0]["markdown"] = unsafe
    path = tmp_path / "snapshot.json"
    with pytest.raises(ValueError, match="credential-like"):
        write_snapshot(snapshot_client, path, "test-token")
    assert not path.exists()


def test_bundled_snapshot_represents_the_synthetic_pipeline():
    client = SnapshotClient(SNAPSHOT_PATH)
    assert client.list_runs()["total"] == 2
    assert client.search_articles(status="success")["total"] == 2
    assert client.search_articles(status="low_quality")["total"] == 1
    attempts = [
        attempt for run in client.list_runs()["items"] for attempt in client.attempts(run["run_id"])
    ]
    assert [row["status"] for row in attempts].count("duplicate_content") == 2
    assert any(row["status"] == "duplicate_url" for row in attempts)

# Crawler AI

**English** | [繁體中文](README.zh-TW.md)

Crawler AI turns RSS entries and article pages into a searchable dataset. The demo
follows a fictional community newsletter as it publishes an article in RSS, links to
a full web page, republishes both stories, and posts a notice too short to fingerprint.

> [**Live Demo (Streamlit Community Cloud)**](https://crawler-ai-pipeline-le3mgc95j6x5scqcfnuqux.streamlit.app/)
>
> Explore the offline synthetic snapshot across four dashboard tabs and try all
> three dedupe lookups by normalized URL, canonical URL, and content fingerprint.
> To run Crawl4AI, Redis, and PostgreSQL locally, follow the Docker Compose
> steps in **Run the demo** below.

## Pipeline dashboard

Browse run outcomes, inspect dedupe and quality decisions, and read the stored
articles in a Streamlit dashboard. In Live API mode you can also enqueue the
two synthetic feeds. Every live read and action goes through the FastAPI service.

![Pipeline overview with run counters and a stacked outcome chart](docs/screenshots/dashboard-overview.png)

<details>
<summary>Dedupe audit and article explorer</summary>

![Dedupe audit showing stored outcomes and the interactive lookup form](docs/screenshots/dashboard-dedupe-audit.png)

![Article explorer showing a low-quality item without a content fingerprint](docs/screenshots/dashboard-article-explorer.png)

</details>

### Offline synthetic snapshot

From the repository root, use a Python 3.12+ environment with the dashboard
dependencies installed. Leave `CRAWLER_API_URL` unset to open the bundled
[synthetic snapshot](demo/snapshot.json).

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r dashboard/requirements.txt
streamlit run dashboard/app.py
```

Open `http://localhost:8501`. The snapshot supports run and article filters and
all three lookup keys. It uses the same normalized URL key as the API. The
dashboard entry point for Streamlit Community Cloud is `dashboard/app.py` and
its dependencies are declared alongside it.

## Run the demo

You need Docker with Compose v2, Python 3 for the smoke script, and network access
for the initial image, package, and Chromium downloads. Run these commands from
the repository root in a shell such as Bash or Zsh.

```sh
export API_TOKENS="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export API_PORT=8765
export DASHBOARD_PORT=8501
docker compose -p crawler-ai-demo up --build --wait
python3 demo/smoke.py --api "http://127.0.0.1:$API_PORT"
```

Open the live dashboard at `http://127.0.0.1:8501`. Set `API_PORT` or
`DASHBOARD_PORT` to a free port if needed. The Streamlit server uses the API bearer
token from Compose. For a standalone live dashboard, set `CRAWLER_API_URL` and
`CRAWLER_API_TOKEN` or supply the token through `API_TOKENS`. Compose also accepts
settings from a local `.env` file. See [.env.example](.env.example). The API requires a bearer
token and publishes on host loopback. PostgreSQL, Redis, and the
[fixture site](demo/fixtures/) are on the Compose project's internal network.
The checked-in [source registry](sources.yml) points to that fixture site. In this
stack, the crawler accepts only that origin as a submitted crawl target.

The script expects an empty demo database. It checks that protected routes reject
anonymous requests, starts runs with `POST /runs`, waits for them with
`GET /runs/{id}`, and uses `/articles/search`, `/articles/lookup`, and article detail
to verify the stored data. The OpenAPI UI is at `http://127.0.0.1:8765/docs` with
the default port. Use **Authorize** to enter your bearer token.

| Input | Saved | Duplicates | Failed |
| --- | ---: | ---: | ---: |
| `feed.xml` | 3 | 2 | 0 |
| `replay.xml` | 0 | 1 | 0 |

The first run stores two full articles and one `low_quality` notice. The RSS mirror
has the same body under a different URL. The HTML alternate has different body text
but declares the same canonical URL as the original. In the second run, the
original RSS article arrives with different tracking parameters and matches the
stored normalized URL. All three lookup keys resolve to the expected records. The
short notice stays searchable and has no content fingerprint. Here, the run's
`success_count` measures successful saves, including low-quality rows.

Two authenticated reads drive the run views.

| Endpoint | Response |
| --- | --- |
| `GET /runs` | Newest-first run list with `limit` (1–100, default 20), `offset`, `status`, and `source_id` filters |
| `GET /runs/{run_id}/attempts` | Chronological attempts and any matched article's URL, canonical URL, fingerprint presence, and ingest source |

To rebuild the snapshot, run the smoke command first on a fresh synthetic
database. Install the dashboard dependencies in your Python environment, then
export while the API is running and the token is still set.

```sh
python3 -m demo.export_snapshot --api "http://127.0.0.1:$API_PORT"
```

You can inspect the per-URL decisions directly in PostgreSQL. Both canonical and
body matches appear as `duplicate_content` in the audit table. The linked article ID
identifies which stored row matched.

```sh
docker compose -p crawler-ai-demo exec -T db psql -U crawler -d crawler_ai_demo <<'SQL'
SELECT ca.status AS attempt, a.status AS article,
       ca.normalized_url AS incoming_url, a.normalized_url AS matched_url
FROM crawl_attempts AS ca
JOIN articles AS a ON ca.article_id = a.id
ORDER BY ca.started_at;
SQL
```

When finished, remove the demo containers, network, and disposable database volume.
This also resets the demo for a fresh run.

```sh
docker compose -p crawler-ai-demo down --volumes
```

## How ingestion works

1. [FastAPI](crawler_ai/api/runs.py) records a queued run in PostgreSQL and enqueues an
   arq job in Redis. The [worker](crawler_ai/worker.py) updates the run and calls the
   [source runner](crawler_ai/services/runner.py).
2. [Discovery](crawler_ai/services/discovery.py) reads RSS or Atom first and can fall
   back to links from a listing page. The [pipeline](crawler_ai/services/pipeline.py)
   uses substantial feed bodies directly and sends thin entries to Crawl4AI with
   headless Chromium. Both paths store the same article model and audit attempts.
3. The pipeline checks normalized URLs before browser fetches. After extraction, it
   checks the declared canonical URL and a whitespace- and case-normalized SHA-256
   fingerprint. [PostgreSQL constraints](alembic/versions/0001_initial_schema.py)
   back those checks when requests race. Low-quality or challenge pages omit the
   body fingerprint so unrelated placeholder pages do not collapse into one row.
4. [Article search](crawler_ai/api/articles.py) filters by source, status, and text
   and returns excerpts. Lookup uses the three dedupe keys. Run counters summarize
   work and `crawl_attempts` records which article each URL matched.

Feed-first ingestion saves browser work and can use a publisher's supplied body.
The HTML fallback recovers article text when the RSS contains only a teaser.
Exact fingerprints catch repeated normalized text. Edited summaries and near
duplicates can still produce separate rows. The quality threshold is a heuristic
for usable extracted text. Redis in this demo is ephemeral, and the database insert
and queue submission are separate operations. Use the stack for trusted, local
inputs on a disposable database.

## Run checks

The checks build a separate image with development tools and use a separate
Compose project. PostgreSQL listens only inside that project. The integration
fixtures create and reset `crawler_ai_test` and reject database URLs naming a
different database.

```sh
docker compose -p crawler-ai-check run --build --rm test
docker compose -p crawler-ai-check down --volumes
```

This runs Ruff lint and format checks, isort, and pytest. The smoke demo separately
runs the Alembic upgrades and exercises Redis, the worker, and Chromium together.

## License

This project is available under the [MIT License](LICENSE).

All article text in the [demo fixtures](demo/fixtures/) and [snapshot](demo/snapshot.json)
was written as fictional community newsletter material for this project.

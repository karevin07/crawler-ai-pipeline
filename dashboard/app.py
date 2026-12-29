"""Monitor crawler runs and inspect deduplication and article quality."""

import os
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# The Streamlit launcher imports from the script directory. The shared keys and
# Markdown cleaner are in the repository root, including on Community Cloud.
root = str(Path(__file__).resolve().parents[1])
if root not in sys.path:
    sys.path.insert(0, root)

from crawler_ai.services.textclean import clean_markdown  # noqa: E402
from crawler_ai.url_keys import normalize_url  # noqa: E402
from dashboard.client import (  # noqa: E402
    FEEDS,
    FIXTURE_ORIGIN,
    ClientError,
    LiveClient,
    SnapshotClient,
    all_pages,
    api_token,
)

STATUS_LABELS = {"success": "Saved", "duplicate": "Duplicate", "failure": "Failed"}


def duration(run):
    start, finish = run["started_at"], run["finished_at"]
    if not start or not finish:
        return "—"
    seconds = (datetime.fromisoformat(finish) - datetime.fromisoformat(start)).total_seconds()
    return f"{seconds:.2f} s"


def run_name(run):
    path = urlsplit(run["source_url"] or "").path
    return path.rsplit("/", 1)[-1] or "Direct crawl"


def run_label(run):
    return f"{run_name(run)} · {run['status']} · {run['run_id'][:8]}"


def trigger(client):
    st.subheader("Trigger a demo run")
    for left, feed, label in zip(
        st.columns(2), FEEDS, ("Run feed.xml", "Run replay.xml"), strict=True
    ):
        if left.button(label, width="stretch", type="primary" if feed == FEEDS[0] else "secondary"):
            with st.status(f"Running {feed}…", expanded=True):
                run = client.enqueue(feed)
                run_id = run["run_id"]
                st.write(f"Run ID: `{run_id}`")
                deadline = time.monotonic() + 120
                while run["status"] in {"queued", "running"} and time.monotonic() < deadline:
                    time.sleep(0.6)
                    run = client.run(run_id)
                st.session_state["trigger_result"] = (
                    f"{feed}: {run['status']} · {run['success_count']} saved, "
                    f"{run['duplicate_count']} duplicate, {run['failure_count']} failed."
                )
            st.rerun()
    if result := st.session_state.get("trigger_result"):
        st.info(result)


def metric_card(column, label, value, detail):
    with column.container(border=True):
        st.metric(label, value)
        st.caption(detail)


def overview(client, runs):
    if isinstance(client, LiveClient):
        trigger(client)
    total = client.search_articles(limit=1)["total"]
    good = client.search_articles(status="success", limit=1)["total"]
    thin = client.search_articles(status="low_quality", limit=1)["total"]
    duplicates = sum(row["duplicate_count"] for row in runs)
    failed = sum(row["failure_count"] for row in runs)
    decisions = duplicates + failed + sum(row["success_count"] for row in runs)
    savings = f"{duplicates / decisions:.0%}" if decisions else "0%"
    cards = st.columns(4)
    metric_card(
        cards[0],
        "Total runs",
        len(runs),
        f"{sum(r['status'] == 'success' for r in runs)} successful",
    )
    metric_card(cards[1], "Stored articles", total, f"{good} success · {thin} low quality")
    metric_card(cards[2], "Duplicates intercepted", duplicates, f"{savings} of recorded outcomes")
    metric_card(cards[3], "Failed attempts", failed, "Crawl or ingest failures")
    if not runs:
        st.info("Run feed.xml to populate the dashboard.")
        return

    st.subheader("Run outcomes")
    recent = runs[:20]
    ordered = list(reversed(recent))
    figure = go.Figure()
    for (status, label), color in zip(
        STATUS_LABELS.items(), ("#2563eb", "#0f766e", "#b45309"), strict=True
    ):
        figure.add_bar(
            name=label,
            x=[f"{run_name(row)} · {row['run_id'][:8]}" for row in ordered],
            y=[row[f"{status}_count"] for row in ordered],
            marker_color=color,
            hovertemplate="%{x}<br>%{y} " + label.lower() + "<extra></extra>",
        )
    figure.update_layout(
        barmode="stack",
        height=315,
        margin={"l": 8, "r": 8, "b": 8, "t": 12},
        legend={"orientation": "h", "y": 1.1, "traceorder": "normal"},
        yaxis={"title": "Attempts", "rangemode": "tozero", "dtick": 1},
        bargap=0.55,
    )
    st.plotly_chart(figure, config={"displayModeBar": False})
    st.subheader("Recent runs")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Feed": run_name(row),
                    "Run ID": row["run_id"][:8],
                    "Status": row["status"],
                    "Started": row["started_at"],
                    "Elapsed": duration(row),
                    "Saved": row["success_count"],
                    "Duplicate": row["duplicate_count"],
                    "Failed": row["failure_count"],
                }
                for row in recent
            ]
        ),
        hide_index=True,
        width="stretch",
    )


def lookup_tester(client, examples):
    st.subheader("Dedupe Lookup Tester")
    st.caption("Look up an existing article by any of its stored keys.")
    lookup_fields = {
        "Normalized URL": "url",
        "Canonical URL": "canonical_url",
        "Content fingerprint": "content_hash",
    }
    label = st.selectbox("Lookup key", list(lookup_fields))
    field = lookup_fields[label]
    example = examples[field]
    with st.form(f"lookup-{field}"):
        value = st.text_input("Lookup value", value=example, placeholder="Enter a key")
        if st.form_submit_button("Look up", type="primary"):
            try:
                if not value.strip():
                    st.warning("Enter a lookup value.")
                else:
                    value = value.strip()
                    if field != "content_hash":
                        normalize_url(value)  # Check URL syntax before requesting the API.
                    result = client.lookup(**{field: value})
                    if result["exists"]:
                        st.success(f"Matched by {result['matched_by']} · {result['article_id']}")
                    else:
                        st.info("No matching article.")
            except ValueError:
                st.warning("Enter a valid URL.")
            except ClientError as exc:
                st.error(str(exc))


def audit_url(url):
    if url and url.startswith(f"{FIXTURE_ORIGIN}/"):
        return url.removeprefix(FIXTURE_ORIGIN)
    return url


def audit(client, runs):
    panels = st.columns(3)
    explanations = (
        ("Normalized URL", "Drops tracking parameters such as `utm_*` before a page fetch."),
        ("Canonical URL", 'Reads `rel="canonical"` to identify the original article.'),
        (
            "Content fingerprint",
            "Hashes normalized text with SHA-256. Low-quality rows omit the hash.",
        ),
    )
    for panel, (label, description) in zip(panels, explanations, strict=True):
        with panel.container(border=True):
            st.markdown(f"**{label}**")
            st.markdown(description)
    st.subheader("Crawl attempts")
    examples = {"url": "", "canonical_url": "", "content_hash": ""}
    if runs:
        left, right = st.columns([2, 1])
        run_id = left.selectbox(
            "Audit run",
            [run["run_id"] for run in runs],
            index=max(range(len(runs)), key=lambda index: runs[index]["url_count"]),
            format_func={run["run_id"]: run_label(run) for run in runs}.__getitem__,
        )
        attempts = client.attempts(run_id)
        state = right.selectbox(
            "Attempt status",
            ["All", *sorted({row["status"] for row in attempts})],
        )
        visible = [row for row in attempts if state == "All" or row["status"] == state]
        if visible:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Attempt": row["status"],
                            "Article": row["article_status"],
                            "Incoming URL": audit_url(row["url"]),
                            "Normalized URL": audit_url(row["normalized_url"]),
                            "Matched URL": audit_url(row["matched_url"]),
                            "Canonical URL": audit_url(row["matched_canonical_url"]),
                            "Fingerprint": row["has_content_hash"],
                            "Ingest": row["ingest_source"],
                            "HTTP": row["http_status"],
                            "Error": row["error_message"],
                        }
                        for row in visible
                    ]
                ),
                hide_index=True,
                width="stretch",
                column_order=[
                    "Attempt",
                    "Article",
                    "Incoming URL",
                    "Matched URL",
                    "Canonical URL",
                    "Fingerprint",
                ],
                column_config={
                    "Incoming URL": st.column_config.TextColumn(width=300),
                    "Matched URL": st.column_config.TextColumn(width=275),
                    "Canonical URL": st.column_config.TextColumn(width=225),
                    "Fingerprint": st.column_config.CheckboxColumn(width=105),
                },
            )
            st.caption(
                "Fixture URLs are shown as paths. Canonical and fingerprint matches share "
                "the duplicate_content audit status. More fields are available in the column menu."
            )
        else:
            st.info("There are no attempts for this selection.")

        hashed = next((row["article_id"] for row in attempts if row["has_content_hash"]), None)
        if hashed:
            article = client.article(hashed)
            if normalized := article["normalized_url"]:
                separator = "&" if "?" in normalized else "?"
                examples["url"] = f"{normalized}{separator}utm_source=lookup#demo"
            examples["content_hash"] = article["content_hash"]
        examples["canonical_url"] = next(
            (row["matched_canonical_url"] for row in attempts if row["matched_canonical_url"]),
            "",
        )
    else:
        st.info("Audit records appear after your first run.")
    lookup_tester(client, examples)


def explorer(client, sources):
    columns = st.columns([2, 1, 1])
    query = columns[0].text_input("Keyword", placeholder="Search titles and article text")
    source = columns[1].selectbox(
        "Source", [None, *[row["id"] for row in sources]], format_func=lambda x: x or "All"
    )
    status = columns[2].selectbox("Article status", ["All", "success", "low_quality"])
    page = client.search_articles(
        query=query.strip() or None,
        source_id=source,
        status=None if status == "All" else status,
        limit=50,
    )
    if not page["items"]:
        st.info("No articles match these filters.")
        return
    st.caption(f"Showing {len(page['items'])} of {page['total']} matching articles")
    titles = {row["article_id"]: row["title"] or row["url"] for row in page["items"]}
    article = client.article(st.selectbox("Article", list(titles), format_func=titles.__getitem__))
    with st.container(border=True):
        st.subheader(article["title"] or "Untitled article")
        ingest_source = (article["metadata"] or {}).get("ingest_source") or "HTML fallback"
        st.caption(
            f"{article['status']} · {ingest_source} · {article['source_id'] or 'Direct crawl'}"
        )
        left, right = st.columns(2)
        left.write("**Normalized URL**")
        left.code(article["normalized_url"] or "None", language=None, wrap_lines=True)
        right.write("**Canonical URL**")
        right.code(article["canonical_url"] or "None", language=None, wrap_lines=True)
        st.write("**Content fingerprint**")
        missing = "None (omitted for low_quality)" if article["status"] == "low_quality" else "None"
        st.code(article["content_hash"] or missing, language=None, wrap_lines=True)
        st.markdown(clean_markdown(article["markdown"]) or "No extracted text.")


def source_registry(sources):
    if not sources:
        st.info("No sources are registered.")
    for source in sources:
        with st.container(border=True):
            st.subheader(source["name"])
            st.caption(
                f"{source['id']} · {source['category'] or 'Uncategorized'} · "
                f"{'Enabled' if source['enabled'] else 'Disabled'}"
            )
            st.write("**Discovery URL**")
            st.code(source["discovery_url"], language=None, wrap_lines=True)
            st.write("**Source configuration**")
            st.json(source["config"] or {})


def render(client):
    runs = list(all_pages(client.list_runs))
    sources = client.sources()
    tabs = st.tabs(
        [
            "Pipeline Overview & Trigger",
            "Dedupe & Quality Audit",
            "Article Explorer",
            "Source Registry",
        ]
    )
    with tabs[0]:
        overview(client, runs)
    with tabs[1]:
        audit(client, runs)
    with tabs[2]:
        explorer(client, sources)
    with tabs[3]:
        source_registry(sources)


def main():
    st.set_page_config(page_title="Crawler AI · Pipeline Observability", layout="wide")
    st.markdown(
        """<style>
        .block-container { max-width: 1440px; padding-top: 2.6rem; }
        [data-testid="stMetricValue"] { color: #1e3a8a; }
        [data-testid="stTabs"] [role="tabpanel"] { padding-top: 0.7rem; }
        </style>""",
        unsafe_allow_html=True,
    )
    st.title("Crawler AI · Pipeline Observability")
    st.caption(
        "Track run outcomes and inspect which articles the crawler saves, matches, or flags."
    )
    try:
        if base_url := os.getenv("CRAWLER_API_URL", "").strip():
            with LiveClient(base_url, api_token()) as client:
                health = client.health()
                st.success(f"Live API mode · PostgreSQL {health['database']}")
                render(client)
        else:
            st.info(
                "**Offline Synthetic Snapshot mode.** Explore a saved synthetic crawl. "
                "Start the local Docker Compose stack to run Crawl4AI, Redis, and PostgreSQL live."
            )
            render(SnapshotClient())
    except ClientError as exc:
        st.error(str(exc))


main()

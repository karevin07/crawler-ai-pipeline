# Changelog

This file records notable changes to Crawler AI. Its format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.0.0] - 2026-12-29

### Added

- RSS- and Atom-first article ingestion, with Crawl4AI and headless Chromium
  to extract articles when feed entries provide only a teaser or a link.
- Redis-backed background jobs, PostgreSQL article storage, Alembic migrations,
  and per-attempt audit records.
- Deduplication by normalized URL, canonical URL, and SHA-256 content
  fingerprint. Quality triage omits fingerprints for low-quality content.
- Bearer-authenticated FastAPI endpoints for crawl runs, run and attempt
  listings, article search, and deduplication lookup.
- A Streamlit dashboard with a live API mode and an offline synthetic snapshot,
  plus four tabs for run activity, deduplication, articles, and source settings.
- A reproducible Docker Compose demo, 144 tests, and GitHub Actions checks
  for Ruff, isort, and pytest.
- MIT licensing and English and Traditional Chinese documentation.

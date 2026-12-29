"""Per-source config overrides: parsing sources.config into SourceOverrides."""

import logging

import pytest

from crawler_ai.models import Source
from crawler_ai.services import registry

FEED = "https://news.example.com/feed"


class TestParseOverrides:
    def test_absent_config_yields_defaults(self):
        assert registry.parse_overrides(None) is registry.DEFAULT_OVERRIDES
        assert registry.parse_overrides({}) is registry.DEFAULT_OVERRIDES

    def test_known_keys_are_read(self):
        overrides = registry.parse_overrides(
            {
                "min_article_chars": 40,
                "article_url_patterns": ["https://x.example/*/post/*"],
                "css_selector": ".article-body",
            }
        )

        assert overrides.min_article_chars == 40
        assert overrides.article_url_patterns == ["https://x.example/*/post/*"]
        assert overrides.css_selector == ".article-body"

    def test_unrelated_keys_are_ignored(self):
        """sources.config is a catch-all for every non-column key in a sources.yml entry."""
        overrides = registry.parse_overrides({"notes": "flaky after 9pm", "owner": "demo"})

        assert overrides.min_article_chars is None

    def test_out_of_range_value_falls_back_to_defaults(self, caplog):
        with caplog.at_level(logging.WARNING):
            overrides = registry.parse_overrides({"min_article_chars": -5}, "bad_source")

        assert overrides.min_article_chars is None
        assert "bad_source" in caplog.text

    def test_wrong_type_falls_back_to_defaults(self, caplog):
        """One bad config must not take crawling down — log it and use the global default."""
        with caplog.at_level(logging.WARNING):
            overrides = registry.parse_overrides({"min_article_chars": "quite short"}, "bad_source")

        assert overrides.min_article_chars is None

    def test_a_valid_key_is_not_saved_by_an_invalid_neighbour(self):
        """Whole-config fallback: a bad value discards the good ones alongside it."""
        overrides = registry.parse_overrides(
            {"min_article_chars": "quite short", "article_url_patterns": ["https://x.example/*"]}
        )

        assert overrides.article_url_patterns is None


class TestSourceType:
    def test_default_and_explicit_crawls_are_supported(self):
        registry.validate_source_type(None)
        registry.validate_source_type({"type": "crawl"})

    def test_unknown_type_raises(self):
        with pytest.raises(registry.SourceConfigError, match="unknown source type"):
            registry.validate_source_type({"type": "unsupported"})


class TestGetSourceOverrides:
    async def test_no_source_id_yields_defaults(self, session):
        assert await registry.get_source_overrides(session, None) is registry.DEFAULT_OVERRIDES

    async def test_unknown_source_yields_defaults(self, session):
        assert await registry.get_source_overrides(session, "nope") is registry.DEFAULT_OVERRIDES

    async def test_config_is_read_from_the_row(self, session):
        session.add(Source(id="s", name="S", discovery_url=FEED, config={"min_article_chars": 25}))
        await session.commit()

        assert (await registry.get_source_overrides(session, "s")).min_article_chars == 25

    async def test_article_url_patterns_still_resolve(self, session):
        """Discovery's existing accessor now reads through the same typed view."""
        patterns = ["https://news.example.com/2026/*"]
        session.add(
            Source(id="s", name="S", discovery_url=FEED, config={"article_url_patterns": patterns})
        )
        await session.commit()

        assert await registry.get_article_url_patterns(session, "s") == patterns

    async def test_sources_yml_extra_keys_land_in_config(self, session):
        """sync_sources routes every non-column key into config, so overrides go in the yml."""
        await registry.sync_sources(
            session,
            [{"id": "s", "name": "S", "discovery_url": FEED, "min_article_chars": 30}],
        )

        assert (await registry.get_source_overrides(session, "s")).min_article_chars == 30

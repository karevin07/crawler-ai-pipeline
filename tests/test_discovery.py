from crawler_ai.services.discovery import (
    DiscoveredLink,
    filter_article_links,
    looks_like_article_url,
    parse_feed,
)

RSS_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Example Feed</title>
    <item>
      <title>First article</title>
      <link>https://example.com/news/first-article-title</link>
      <pubDate>Fri, 04 Jul 2026 08:00:00 GMT</pubDate>
    </item>
    <item>
      <title>Second article</title>
      <link>https://example.com/news/second-article-title</link>
    </item>
  </channel>
</rss>
"""


class TestParseFeed:
    def test_parses_rss_items(self):
        links = parse_feed(RSS_SAMPLE)
        assert len(links) == 2
        assert links[0].url == "https://example.com/news/first-article-title"
        assert links[0].title == "First article"
        assert links[0].published_at is not None
        assert links[1].published_at is None

    def test_non_feed_returns_empty(self):
        assert parse_feed(b"<html><body>not a feed</body></html>") == []


class TestLooksLikeArticleUrl:
    def test_accepts_dated_paths(self):
        assert looks_like_article_url("https://example.com/2026/07/04/big-news", "example.com")

    def test_accepts_slug_paths(self):
        assert looks_like_article_url(
            "https://example.com/news/some-long-article-slug", "example.com"
        )

    def test_rejects_other_domain(self):
        assert not looks_like_article_url(
            "https://other.example.com/news/some-article-slug", "example.com"
        )

    def test_rejects_non_article_sections(self):
        assert not looks_like_article_url("https://example.com/tag/ai", "example.com")
        assert not looks_like_article_url("https://example.com/author/jane", "example.com")
        assert not looks_like_article_url("https://example.com/about", "example.com")


class TestFilterArticleLinks:
    def test_patterns_dedupe_and_limit(self):
        links = [
            DiscoveredLink(url="https://example.com/news/story-one-here"),
            DiscoveredLink(url="https://example.com/news/story-one-here?utm_source=rss"),
            DiscoveredLink(url="https://other.example.com/news/story-two-here"),
            DiscoveredLink(url="https://example.com/news/story-three-here"),
            DiscoveredLink(url="https://example.com/news/story-four-here"),
        ]
        kept = filter_article_links(
            links,
            "https://example.com/news",
            url_patterns=["https://example.com/news/*"],
            limit=2,
        )
        assert [link.url for link in kept] == [
            "https://example.com/news/story-one-here",
            "https://example.com/news/story-three-here",
        ]

    def test_relative_links_resolved(self):
        links = [DiscoveredLink(url="/news/relative-story-slug")]
        kept = filter_article_links(links, "https://example.com/section", None, 10)
        assert kept[0].url == "https://example.com/news/relative-story-slug"

    def test_source_url_itself_excluded(self):
        links = [DiscoveredLink(url="https://example.com/news-topic-page")]
        kept = filter_article_links(links, "https://example.com/news-topic-page", None, 10)
        assert kept == []

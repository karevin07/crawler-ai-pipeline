"""RSS content:encoded ingest preferred over page crawl."""

from datetime import UTC, datetime

from crawler_ai.services.discovery import DiscoveredLink, parse_feed
from crawler_ai.services.feed_ingest import html_fragment_to_markdown, try_normalized_from_feed


def test_parse_feed_keeps_content_html():
    body = "detail. " * 40
    atom = f"""<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>Garden library</title>
        <link href="https://news.example.com/article/1"/>
        <content type="html">&lt;p&gt;Volunteers logged each tool.&lt;/p&gt;
          &lt;p&gt;{body}&lt;/p&gt;</content>
      </entry>
    </feed>
    """.encode()
    links = parse_feed(atom)
    assert len(links) == 1
    assert links[0].content_html
    assert "Volunteers" in links[0].content_html


def test_html_fragment_to_markdown_keeps_paragraphs():
    md = html_fragment_to_markdown("<p>first supply chain</p><p>second semiconductor</p>")
    assert "first supply chain" in md
    assert "second semiconductor" in md


def test_try_normalized_from_feed_success():
    link = DiscoveredLink(
        url="https://news.example.com/article/1",
        title="Garden library lends tools",
        published_at=datetime(2026, 11, 10, tzinfo=UTC),
        content_html="<p>" + ("Volunteers logged each tool. " * 30) + "</p>",
    )
    item = try_normalized_from_feed(link, min_article_chars=100)
    assert item is not None
    assert item.title.startswith("Garden library")
    assert item.bot_challenge is False
    assert item.low_quality is False
    assert item.metadata.get("ingest_source") == "rss_content"


def test_thin_feed_body_returns_none_for_crawl_fallback():
    link = DiscoveredLink(
        url="https://news.example.com/article/2",
        title="short",
        content_html="<p>too short</p>",
    )
    assert try_normalized_from_feed(link, min_article_chars=300) is None

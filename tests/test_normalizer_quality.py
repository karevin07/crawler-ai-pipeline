"""Title recovery, blank-title policy, and captcha / soft-block detection."""

from types import SimpleNamespace

from crawler_ai.services.normalizer import (
    detect_bot_challenge,
    normalize_result,
)


def _result(*, markdown="", html=None, metadata=None, title=None):
    return SimpleNamespace(
        markdown=markdown,
        html=html,
        metadata=metadata or {},
        title=title,
    )


class TestDetectBotChallenge:
    def test_human_confirm(self):
        assert detect_bot_challenge(
            "Just a moment...",
            "Let's confirm you are human\n\nComplete the security check before continuing.",
        )

    def test_curly_apostrophe_variant(self):
        assert detect_bot_challenge(None, "Let\u2019s confirm you are human")

    def test_real_article_is_not_flagged(self):
        assert not detect_bot_challenge(
            "河灣社區成立修繕圖書館",
            "# 河灣社區成立修繕圖書館\n\n" + ("內文細節。 " * 40),
        )


class TestNormalizeResultQuality:
    def test_captcha_page_is_bot_challenge_not_success_quality(self):
        body = "Let's confirm you are human\n\n" + ("padding " * 80)
        art = normalize_result(
            "https://news.example.com/blocked",
            _result(markdown=body, metadata={"title": "Just a moment..."}),
        )
        assert art.bot_challenge is True
        assert art.low_quality is True
        assert art.content_hash is None

    def test_first_body_line_backfills_missing_metadata_title(self):
        body = "正文沒有標題標記，但內容很長。 " * 40
        art = normalize_result(
            "https://news.example.com/news/123456",
            _result(markdown=body, metadata={}),
        )
        assert art.title
        assert art.low_quality is False

    def test_unrecoverable_blank_title_is_never_success_quality(self):
        # Long enough to pass the char threshold, but only image/link lines — no title.
        body = "\n".join(
            ["![x](https://example.com/y.png)"] * 5
            + ["[開](https://example.com)"] * 5
            + ["短"] * 80
        )
        art = normalize_result(
            "https://news.example.com/news/1",
            _result(markdown=body, metadata={}),
        )
        assert art.title is None
        assert art.low_quality is True
        assert art.content_hash is None

    def test_empty_body_blank_title_is_low_quality(self):
        art = normalize_result(
            "https://news.example.com/news/1",
            _result(markdown="   ", metadata={}),
        )
        assert art.title is None
        assert art.low_quality is True
        assert art.content_hash is None

    def test_og_title_and_html_title_fill_in(self):
        art = normalize_result(
            "https://news.example.com/2026/11/10/x/",
            _result(
                markdown=("內文。 " * 50),
                metadata={"og:title": "河灣社區公布新步道"},
            ),
        )
        assert art.title == "河灣社區公布新步道"
        assert art.bot_challenge is False

    def test_html_title_tag_fallback(self):
        art = normalize_result(
            "https://news.example.com/news/123456",
            _result(
                markdown=("內文。 " * 50),
                html="<html><head><title>  範例標題  </title></head></html>",
                metadata={},
            ),
        )
        assert art.title == "範例標題"

    def test_markdown_h1_fallback(self):
        art = normalize_result(
            "https://news.example.com/articles/view/1",
            _result(
                markdown="# 社區志工整理圖書館\n\n" + ("細節。 " * 40),
                metadata={},
            ),
        )
        assert art.title == "社區志工整理圖書館"

    def test_see_more_title_is_low_quality(self):
        art = normalize_result(
            "https://news.example.com/articles/tag/x",
            _result(markdown="# 看更多\n\n" + ("細節。 " * 40), metadata={"title": "看更多"}),
        )
        assert art.title is None
        assert art.low_quality is True
        assert art.content_hash is None


def test_relative_canonical_link_takes_precedence_over_og_url():
    page = normalize_result(
        "https://news.example.com/story/print",
        _result(
            html='<link rel="canonical" href="/story?utm_source=print">',
            metadata={"og:url": "https://news.example.com/story/print"},
        ),
    )
    assert page.canonical_url == "https://news.example.com/story"

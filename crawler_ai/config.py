from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+asyncpg://crawler:crawler@127.0.0.1:5432/crawler_ai_demo"
    redis_url: str = "redis://127.0.0.1:6379"
    sources_file: str = "sources.yml"

    # Comma-separated bearer tokens accepted by protected endpoints.
    api_tokens: str = ""
    # Fail-closed: the API refuses to start with no tokens unless this is explicitly
    # set, so an unauthenticated service can never be deployed by accident.
    allow_anonymous: bool = False

    # Background run defaults.
    max_run_articles: int = 100

    # Daily worker crons prune old rows. crawl_attempts is audit history.
    # articles are pruned by last_seen_at (not crawled_at): only articles not
    # seen in this window are removed — they are no longer on any source feed,
    # and leave the active dedupe set intact.
    crawl_attempt_retention_days: int = 90
    article_retention_days: int = 365

    # Article search pagination.
    default_search_limit: int = 20
    max_search_limit: int = 100

    # API request limits.
    max_discover_limit: int = 50
    default_discover_limit: int = 10
    max_urls_per_request: int = 20

    # Crawl behavior.
    crawl_concurrency: int = 3
    per_domain_delay_seconds: float = 1.0
    request_timeout_seconds: float = 30.0
    page_timeout_ms: int = 30_000
    min_article_chars: int = 300

    # Never crawl loopback/private addresses unless explicitly enabled (local dev only).
    allow_private_networks: bool = False
    # Exact HTTP origin for the local fixture service.
    local_fixture_origin: str = ""

    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 CrawlerAINewsAPI/0.1"
    )

    @property
    def api_token_set(self) -> set[str]:
        return {token.strip() for token in self.api_tokens.split(",") if token.strip()}

    @property
    def auth_ready(self) -> bool:
        """Safe to start: tokens configured, or anonymous access explicitly opted in."""
        return bool(self.api_token_set) or self.allow_anonymous


@lru_cache
def get_settings() -> Settings:
    return Settings()

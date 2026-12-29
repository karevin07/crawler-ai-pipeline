import uuid
from datetime import datetime

from pydantic import BaseModel, Field, model_validator


class DiscoverRequest(BaseModel):
    url: str
    limit: int | None = Field(default=None, ge=1)
    source_id: str | None = None


class DiscoveredItem(BaseModel):
    title: str | None = None
    url: str
    canonical_url: str | None = None
    published_at: datetime | None = None
    dedupe_status: str = "unknown"


class DiscoverResponse(BaseModel):
    source_url: str
    items: list[DiscoveredItem]


class CrawlRequest(BaseModel):
    urls: list[str] = Field(min_length=1)
    source_id: str | None = None
    css_selector: str | None = None
    include_markdown: bool = True
    include_html: bool = False
    return_existing: bool = True
    force_refresh: bool = False


class ArticleResult(BaseModel):
    article_id: uuid.UUID | None = None
    url: str
    canonical_url: str | None = None
    title: str | None = None
    published_at: datetime | None = None
    markdown: str | None = None
    raw_html: str | None = None
    content_hash: str | None = None
    dedupe_status: str
    status: str
    error_message: str | None = None
    metadata: dict | None = None


class CrawlResponse(BaseModel):
    run_id: uuid.UUID
    results: list[ArticleResult]


class ExtractRequest(BaseModel):
    source_url: str
    source_id: str | None = None
    css_selector: str | None = None
    limit: int | None = Field(default=None, ge=1)
    include_markdown: bool = True
    include_html: bool = False
    return_existing: bool = True
    force_refresh: bool = False


class ExtractResponse(BaseModel):
    run_id: uuid.UUID
    source_url: str
    discovered_count: int
    crawled_count: int
    duplicate_count: int
    failed_count: int
    results: list[ArticleResult]


class LookupRequest(BaseModel):
    url: str | None = None
    canonical_url: str | None = None
    content_hash: str | None = None


class LookupResponse(BaseModel):
    exists: bool
    article_id: uuid.UUID | None = None
    matched_by: str | None = None


class ArticleDetail(BaseModel):
    article_id: uuid.UUID
    source_id: str | None
    url: str
    normalized_url: str | None
    canonical_url: str | None
    domain: str | None
    title: str | None
    published_at: datetime | None
    crawled_at: datetime
    last_seen_at: datetime
    markdown: str | None
    content_hash: str | None
    status: str
    metadata: dict | None


class HealthResponse(BaseModel):
    status: str
    database: str


# --- Phase 2: background runs ---


class RunRequest(BaseModel):
    source_url: str | None = None
    source_id: str | None = None
    limit: int | None = Field(default=None, ge=1)
    include_markdown: bool = True
    include_html: bool = False
    return_existing: bool = True
    force_refresh: bool = False


class RunStatus(BaseModel):
    run_id: uuid.UUID
    status: str
    source_url: str | None = None
    source_id: str | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    source_count: int
    url_count: int
    success_count: int
    duplicate_count: int
    failure_count: int
    error_message: str | None = None


class RunListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[RunStatus]


class CrawlAttemptDetail(BaseModel):
    attempt_id: uuid.UUID
    run_id: uuid.UUID
    article_id: uuid.UUID | None
    source_id: str | None
    url: str
    normalized_url: str | None
    status: str
    http_status: int | None
    error_message: str | None
    started_at: datetime
    finished_at: datetime | None
    article_title: str | None
    article_status: str | None
    matched_url: str | None
    matched_canonical_url: str | None
    has_content_hash: bool
    ingest_source: str | None


class RunAttemptsResponse(BaseModel):
    run_id: uuid.UUID
    items: list[CrawlAttemptDetail]


# --- Phase 2: source management ---


class SourceUpsertRequest(BaseModel):
    id: str
    name: str
    category: str | None = None
    discovery_url: str
    enabled: bool = True
    config: dict | None = None


class SourceResponse(BaseModel):
    id: str
    name: str
    category: str | None
    discovery_url: str
    enabled: bool
    config: dict | None
    created_at: datetime
    updated_at: datetime


# --- Phase 2: article search ---


class ArticleSearchRequest(BaseModel):
    query: str | None = None
    source_id: str | None = None
    # Comma-separated source IDs.
    source_ids: str | None = None
    domain: str | None = None
    category: str | None = None
    status: str | None = None
    published_after: datetime | None = None
    published_before: datetime | None = None
    # Articles first crawled at/after this time. Useful for "what's new since yesterday",
    # since published_at is missing for some sources.
    crawled_after: datetime | None = None
    # When > 0, each item carries a cleaned plain-text excerpt of up to this many chars.
    excerpt_chars: int = Field(default=0, ge=0, le=4000)
    # Include metadata captured during extraction.
    include_metadata: bool = False
    limit: int | None = Field(default=None, ge=1)
    offset: int = Field(default=0, ge=0)


class ArticleSummary(BaseModel):
    article_id: uuid.UUID
    source_id: str | None
    url: str
    canonical_url: str | None
    domain: str | None
    title: str | None
    published_at: datetime | None
    crawled_at: datetime
    status: str
    category: str | None = None
    excerpt: str | None = None
    metadata: dict | None = None


class ArticleSearchResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[ArticleSummary]


# --- Phase 2: LLM enrichment (store results produced by an external service) ---


class EnrichmentUpsertRequest(BaseModel):
    summary: str | None = None
    topics: list | None = None
    entities: dict | None = None
    importance_score: float | None = Field(default=None, ge=0)
    sentiment: str | None = None
    model: str | None = None

    @model_validator(mode="after")
    def require_content(self) -> "EnrichmentUpsertRequest":
        # `model` is only metadata; at least one actual enrichment output must be present.
        has_content = (
            bool(self.summary and self.summary.strip())
            or bool(self.topics)
            or bool(self.entities)
            or self.importance_score is not None
            or bool(self.sentiment and self.sentiment.strip())
        )
        if not has_content:
            raise ValueError(
                "enrichment must set at least one of: "
                "summary, topics, entities, importance_score, sentiment"
            )
        return self


class EnrichmentResponse(BaseModel):
    article_id: uuid.UUID
    summary: str | None
    topics: list | None
    entities: dict | None
    importance_score: float | None
    sentiment: str | None
    model: str | None
    processed_at: datetime

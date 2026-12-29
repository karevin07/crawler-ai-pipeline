import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    discovery_url: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Article(Base):
    __tablename__ = "articles"
    __table_args__ = (
        Index(
            "articles_normalized_url_unique",
            "normalized_url",
            unique=True,
            postgresql_where=text("normalized_url is not null"),
        ),
        Index(
            "articles_canonical_url_unique",
            "canonical_url",
            unique=True,
            postgresql_where=text("canonical_url is not null"),
        ),
        Index(
            "articles_content_hash_unique",
            "content_hash",
            unique=True,
            postgresql_where=text("content_hash is not null"),
        ),
        # Search orders every result set by crawled_at; without this the whole table
        # is sorted to return one page.
        Index("articles_crawled_at_idx", "crawled_at"),
        # The daily prune cron scans on last_seen_at.
        Index("articles_last_seen_at_idx", "last_seen_at"),
        # Search filters. `status` is left unindexed on purpose: it has a handful of
        # distinct values, so a btree on it would not pay for its write cost.
        Index("articles_source_id_idx", "source_id"),
        Index("articles_domain_idx", "domain"),
        Index("articles_published_at_idx", "published_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_id: Mapped[str | None] = mapped_column(ForeignKey("sources.id"))
    url: Mapped[str] = mapped_column(Text)
    normalized_url: Mapped[str | None] = mapped_column(Text)
    canonical_url: Mapped[str | None] = mapped_column(Text)
    domain: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    crawled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    markdown: Mapped[str | None] = mapped_column(Text)
    raw_html: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict | None] = mapped_column("metadata", JSONB)
    status: Mapped[str] = mapped_column(Text, default="success")


class ArticleEnrichment(Base):
    __tablename__ = "article_enrichments"

    article_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True
    )
    summary: Mapped[str | None] = mapped_column(Text)
    topics: Mapped[list | None] = mapped_column(JSONB)
    entities: Mapped[dict | None] = mapped_column(JSONB)
    importance_score: Mapped[float | None] = mapped_column(Numeric)
    sentiment: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CrawlRun(Base):
    __tablename__ = "crawl_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # queued, running, success, partial_failure, failed
    status: Mapped[str] = mapped_column(Text, default="running")
    source_count: Mapped[int] = mapped_column(Integer, default=0)
    url_count: Mapped[int] = mapped_column(Integer, default=0)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    # The request that created this run (source_url, source_id, limit), kept so a
    # queued run can report back what it was asked to do.
    params: Mapped[dict | None] = mapped_column(JSONB)


class CrawlAttempt(Base):
    __tablename__ = "crawl_attempts"
    __table_args__ = (
        Index("crawl_attempts_run_id_idx", "run_id"),
        Index("crawl_attempts_url_idx", "normalized_url"),
        # The daily prune cron scans on started_at.
        Index("crawl_attempts_started_at_idx", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("crawl_runs.id"))
    article_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("articles.id"))
    source_id: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    normalized_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    http_status: Mapped[int | None] = mapped_column(Integer)
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

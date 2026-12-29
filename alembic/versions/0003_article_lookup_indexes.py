"""article and crawl_attempt lookup indexes

Revision ID: 0003
Revises: 0002
Create Date: 2026-07-14

articles carried only its three partial unique indexes, which serve dedupe and
nothing else. Every other access path was a sequential scan: article search sorts
the whole table to return one page of crawled_at DESC, and both daily prune crons
scan every row to find the few past their retention cutoff.

Built CONCURRENTLY. A plain CREATE INDEX holds a lock that blocks INSERT for the
duration, and the crawl worker writes to both tables continuously — on a table with
real volume that would stall crawling. CONCURRENTLY cannot run inside a transaction,
hence the autocommit block.

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (index_name, table, columns)
INDEXES: list[tuple[str, str, list[str]]] = [
    # Ordering key for every article search.
    ("articles_crawled_at_idx", "articles", ["crawled_at"]),
    # Scanned by the prune_old_articles cron.
    ("articles_last_seen_at_idx", "articles", ["last_seen_at"]),
    # Article search filters. `status` is deliberately not indexed: too few distinct
    # values for a btree to beat a scan, and it would cost on every write.
    ("articles_source_id_idx", "articles", ["source_id"]),
    ("articles_domain_idx", "articles", ["domain"]),
    ("articles_published_at_idx", "articles", ["published_at"]),
    # Scanned by the prune_crawl_attempts cron.
    ("crawl_attempts_started_at_idx", "crawl_attempts", ["started_at"]),
]


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, columns in INDEXES:
            op.create_index(name, table, columns, postgresql_concurrently=True, if_not_exists=True)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, _columns in reversed(INDEXES):
            op.drop_index(name, table_name=table, postgresql_concurrently=True, if_exists=True)

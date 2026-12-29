"""rename crawl_runs.metrics to crawl_runs.params

Revision ID: 0004
Revises: 0003
Create Date: 2026-07-14

The column never held metrics. `POST /runs` stores the request that created the run
(source_url, source_id, limit) in it, and `GET /runs/{id}` reads them back out to
report what the run was asked to do — the run's own counters live in dedicated
columns. Named `params` so it says so.

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("crawl_runs", "metrics", new_column_name="params")


def downgrade() -> None:
    op.alter_column("crawl_runs", "params", new_column_name="metrics")

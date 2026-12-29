"""crawl_run background fields

Revision ID: 0002
Revises: 0001
Create Date: 2026-07-05

Adds fields needed for queued background runs: a created_at (enqueue) timestamp,
a nullable started_at (set when a worker picks the run up), and a run-level
error_message.

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "crawl_runs",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    # started_at becomes nullable: queued runs have not started yet.
    op.alter_column(
        "crawl_runs", "started_at", existing_type=sa.DateTime(timezone=True), nullable=True
    )
    op.add_column("crawl_runs", sa.Column("error_message", sa.Text(), nullable=True))
    # Drop the server_default now that existing rows are backfilled; the app sets it.
    op.alter_column("crawl_runs", "created_at", server_default=None)


def downgrade() -> None:
    op.drop_column("crawl_runs", "error_message")
    op.alter_column(
        "crawl_runs", "started_at", existing_type=sa.DateTime(timezone=True), nullable=False
    )
    op.drop_column("crawl_runs", "created_at")

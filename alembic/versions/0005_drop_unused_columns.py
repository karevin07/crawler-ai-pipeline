"""drop unused articles.error_message and crawl_attempts.metrics

Revision ID: 0005
Revises: 0004
Create Date: 2026-07-14

Both columns have existed since 0001 and no code has ever written to either, so every
row holds NULL and dropping them loses nothing:

- `articles.error_message` — an article row only exists when its crawl succeeded, so
  there is never an error to record on it. Failures are recorded per URL in
  `crawl_attempts.error_message` (which is written, and stays).
- `crawl_attempts.metrics` — never populated. `crawl_runs` carries the aggregate
  counters; per-attempt timing is already in started_at/finished_at.

Both are also gone from the API: `error_message` no longer appears in the
`GET /articles/{id}` response, where it was always null.

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("articles", "error_message")
    op.drop_column("crawl_attempts", "metrics")


def downgrade() -> None:
    op.add_column("articles", sa.Column("error_message", sa.Text(), nullable=True))
    op.add_column("crawl_attempts", sa.Column("metrics", JSONB(), nullable=True))

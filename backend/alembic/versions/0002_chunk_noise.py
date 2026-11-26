"""Add chunks.noise: why a chunk is excluded from search (NULL = searchable).

Values: "garbled" or "boilerplate" (see ingest/quality.py and D-031).
Existing rows are filled in by `python -m ingest.mark_noise`.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE chunks ADD COLUMN noise TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE chunks DROP COLUMN noise")

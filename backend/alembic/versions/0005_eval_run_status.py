"""eval_runs: status, error and finished_at, so a long run can be followed from /admin.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE eval_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'done'")  # running | done | failed
    op.execute("ALTER TABLE eval_runs ADD COLUMN error TEXT")
    op.execute("ALTER TABLE eval_runs ADD COLUMN finished_at TIMESTAMPTZ")


def downgrade() -> None:
    op.execute("ALTER TABLE eval_runs DROP COLUMN finished_at")
    op.execute("ALTER TABLE eval_runs DROP COLUMN error")
    op.execute("ALTER TABLE eval_runs DROP COLUMN status")

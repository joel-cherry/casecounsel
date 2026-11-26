"""messages.created_at defaults to clock_timestamp() instead of now().

now() is the time the *transaction* started, so the user's message and the
assistant's reply (saved in one transaction) got identical timestamps and could
come back in either order. clock_timestamp() is the actual time of each insert.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE messages ALTER COLUMN created_at SET DEFAULT clock_timestamp()")


def downgrade() -> None:
    op.execute("ALTER TABLE messages ALTER COLUMN created_at SET DEFAULT now()")

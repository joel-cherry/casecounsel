"""Add lexeme_stats: how many searchable chunks contain each word (D-034).

The keyword search uses it to drop very common words ("section", "court")
from the query, a simple stand-in for BM25's IDF. It's a materialized view:
refreshed by `python -m ingest` and `python -m ingest.mark_noise`
(REFRESH MATERIALIZED VIEW lexeme_stats).

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ts_stat lists every lexeme (stemmed word) with `ndoc` = number of chunks containing it.
    op.execute("""
        CREATE MATERIALIZED VIEW lexeme_stats AS
        SELECT word, ndoc FROM ts_stat('SELECT tsv FROM chunks WHERE noise IS NULL')
    """)
    op.execute("CREATE UNIQUE INDEX ix_lexeme_stats_word ON lexeme_stats (word)")


def downgrade() -> None:
    op.execute("DROP MATERIALIZED VIEW IF EXISTS lexeme_stats")

"""Initial schema: pgvector extension + all tables from docs/ARCHITECTURE.md §4.

Written as plain SQL so it reads like the architecture doc. `alembic check`
confirms it matches core/models.py.

Revision ID: 0001
Revises:
Create Date: 2026-11-23
"""

from collections.abc import Sequence

from alembic import op

from core.config import settings

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # pgvector adds the `vector` column type and the `<=>` cosine-distance operator.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.execute("""
        CREATE TABLE documents (
          id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          doc_key         TEXT NOT NULL UNIQUE,
          content_hash    TEXT NOT NULL UNIQUE,
          source          TEXT NOT NULL,
          title           TEXT,
          case_type       TEXT,
          citations       TEXT[],
          court           TEXT,
          judges          TEXT[],
          decision_date   DATE,
          parties         JSONB,
          acts_referenced TEXT[],
          cases_cited     TEXT[],
          outcome         TEXT,
          reportable      BOOLEAN,
          area_of_law     TEXT[],
          metadata_source JSONB,
          source_file     TEXT NOT NULL,
          page_count      INTEGER,
          ocr_pages       INTEGER NOT NULL DEFAULT 0,
          full_text       TEXT,
          created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_documents_court ON documents (court)")
    op.execute("CREATE INDEX ix_documents_decision_date ON documents (decision_date)")
    op.execute("CREATE INDEX ix_documents_area_of_law ON documents USING gin (area_of_law)")

    op.execute("""
        CREATE TABLE paragraphs (
          id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          document_id   BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
          seq           INTEGER NOT NULL,
          label         TEXT,
          section_type  TEXT NOT NULL,
          page_start    INTEGER,
          text          TEXT NOT NULL,
          CONSTRAINT uq_paragraphs_document_seq UNIQUE (document_id, seq)
        )
    """)

    # The vector size is fixed here from EMBEDDING_DIM. Changing the embedding model
    # to one with a different size needs a new migration and a full re-embed.
    op.execute(f"""
        CREATE TABLE chunks (
          id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          document_id    BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
          section_type   TEXT NOT NULL,
          para_seq_start INTEGER NOT NULL,
          para_seq_end   INTEGER NOT NULL,
          text           TEXT NOT NULL,
          token_count    INTEGER,
          embedding      vector({int(settings.embedding_dim)}),
          tsv            tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
        )
    """)
    op.execute(
        "CREATE INDEX ix_chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops)"
    )
    op.execute("CREATE INDEX ix_chunks_tsv ON chunks USING gin (tsv)")
    op.execute("CREATE INDEX ix_chunks_document_id ON chunks (document_id)")

    op.execute("""
        CREATE TABLE index_info (
          key   TEXT PRIMARY KEY,
          value TEXT NOT NULL
        )
    """)

    op.execute("""
        CREATE TABLE ingest_jobs (
          id          UUID PRIMARY KEY,
          status      TEXT NOT NULL,
          files       JSONB NOT NULL,
          created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
          updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)

    op.execute("""
        CREATE TABLE conversations (
          id          UUID PRIMARY KEY,
          created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)

    op.execute("""
        CREATE TABLE messages (
          id                  UUID PRIMARY KEY,
          conversation_id     UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
          role                TEXT NOT NULL,
          content             JSONB NOT NULL,
          filters             JSONB,
          query_plan          JSONB,
          retrieved_chunk_ids BIGINT[],
          context_chunk_ids   BIGINT[],
          cited_chunk_ids     BIGINT[],
          dropped             JSONB,
          scores              JSONB,
          models              JSONB,
          latency_ms          JSONB,
          created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_messages_conversation_id ON messages (conversation_id)")

    op.execute("""
        CREATE TABLE eval_runs (
          id           UUID PRIMARY KEY,
          config       JSONB,
          metrics      JSONB,
          per_question JSONB,
          created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)


def downgrade() -> None:
    for table in [
        "eval_runs",
        "messages",
        "conversations",
        "ingest_jobs",
        "index_info",
        "chunks",
        "paragraphs",
        "documents",
    ]:
        op.execute(f"DROP TABLE IF EXISTS {table}")

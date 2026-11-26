"""Database tables, as SQLAlchemy ORM classes.

This mirrors docs/ARCHITECTURE.md §4. The tables are *created* by the Alembic
migration in `alembic/versions/`, not by this file. Run `alembic check` to
confirm the migration and these classes still agree.

Quick glossary:
- documents   one row per judgment (metadata + full text)
- paragraphs  the unit of citation and highlighting (¶12 / passage 7)
- chunks      the unit of retrieval (a few paragraphs + embedding + keyword index)
- index_info  key/value facts about the index, e.g. which embedding model built it
- ingest_jobs status of background ingestion jobs
- conversations / messages   chat history + full audit trail per answer
- eval_runs   saved evaluation results
"""

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from core.config import settings


class Base(DeclarativeBase):
    """Parent class for all tables."""

    # Every `Mapped[datetime]` column becomes TIMESTAMPTZ (timezone-aware).
    type_annotation_map = {datetime: DateTime(timezone=True)}


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # Dataset rows: the CNR. Uploads: a slug of the filename. The golden eval set refers to this.
    doc_key: Mapped[str] = mapped_column(Text, unique=True)
    # sha256 of the normalised text: makes ingestion idempotent and removes duplicates.
    content_hash: Mapped[str] = mapped_column(Text, unique=True)
    source: Mapped[str] = mapped_column(Text)  # hf_indian_court_decisions | upload
    title: Mapped[str | None] = mapped_column(Text)
    case_type: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    court: Mapped[str | None] = mapped_column(Text)
    judges: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    decision_date: Mapped[date | None] = mapped_column(Date)
    parties: Mapped[dict | None] = mapped_column(JSONB)
    acts_referenced: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    cases_cited: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    outcome: Mapped[str | None] = mapped_column(Text)
    reportable: Mapped[bool | None] = mapped_column(Boolean)
    area_of_law: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    metadata_source: Mapped[dict | None] = mapped_column(JSONB)
    source_file: Mapped[str] = mapped_column(Text)
    page_count: Mapped[int | None] = mapped_column(Integer)
    ocr_pages: Mapped[int] = mapped_column(Integer, server_default="0")
    full_text: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        Index("ix_documents_court", "court"),
        Index("ix_documents_decision_date", "decision_date"),
        Index("ix_documents_area_of_law", "area_of_law", postgresql_using="gin"),
    )


class Paragraph(Base):
    __tablename__ = "paragraphs"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)  # our 1..N order, always present
    label: Mapped[str | None] = mapped_column(Text)  # printed number ("12", "12.1") or NULL
    # header | headnote | facts | issues | arguments | reasoning | holding | other
    section_type: Mapped[str] = mapped_column(Text)
    page_start: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("document_id", "seq", name="uq_paragraphs_document_seq"),)


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    section_type: Mapped[str] = mapped_column(Text)
    para_seq_start: Mapped[int] = mapped_column(Integer)
    para_seq_end: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int | None] = mapped_column(Integer)
    # None = searchable; "garbled" / "boilerplate" = kept for the case viewer but never retrieved (D-031).
    noise: Mapped[str | None] = mapped_column(Text)
    # Vector size must match the embedding model (EMBEDDING_DIM). Noise chunks aren't embedded.
    embedding = mapped_column(Vector(settings.embedding_dim), nullable=True)
    # Postgres fills this in automatically from `text` for keyword search.
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('english', text)", persisted=True))

    __table_args__ = (
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
        Index("ix_chunks_document_id", "document_id"),
    )


class IndexInfo(Base):
    __tablename__ = "index_info"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class IngestJob(Base):
    __tablename__ = "ingest_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    status: Mapped[str] = mapped_column(Text)  # queued | running | done | failed
    files: Mapped[list] = mapped_column(JSONB)  # per-file status and errors
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(Text)  # user | assistant
    content: Mapped[dict] = mapped_column(JSONB)
    filters: Mapped[dict | None] = mapped_column(JSONB)
    # Audit trail: what the pipeline saw and did for this answer.
    query_plan: Mapped[dict | None] = mapped_column(JSONB)
    retrieved_chunk_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    context_chunk_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    cited_chunk_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    dropped: Mapped[dict | None] = mapped_column(JSONB)
    scores: Mapped[dict | None] = mapped_column(JSONB)
    models: Mapped[dict | None] = mapped_column(JSONB)
    latency_ms: Mapped[dict | None] = mapped_column(JSONB)
    # clock_timestamp(), not now(): both messages of an exchange are saved in one transaction,
    # and now() would give them the same time (migration 0004).
    created_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())

    __table_args__ = (Index("ix_messages_conversation_id", "conversation_id"),)


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    config: Mapped[dict | None] = mapped_column(JSONB)
    metrics: Mapped[dict | None] = mapped_column(JSONB)
    # A list with one result per question, appended as the run goes (so it doubles as progress).
    per_question: Mapped[list | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, server_default="done")  # running | done | failed
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column()

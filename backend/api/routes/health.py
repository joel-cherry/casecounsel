"""GET /health: is the API up, can it reach the database, and is the schema in place?"""

import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from core.config import settings
from core.db import get_session
from core.models import Base

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)

# Tables we expect the migrations to have created.
EXPECTED_TABLES = sorted(Base.metadata.tables.keys())


@router.get("/health")
def health(session: Session = Depends(get_session)) -> JSONResponse:
    """Report API, database, pgvector and schema status.

    Returns HTTP 200 when everything is ready, 503 when the database is unreachable
    or tables are missing (so Docker/monitoring can tell "up" from "ready").
    """
    try:
        session.execute(text("SELECT 1"))
        pgvector_version = session.execute(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        ).scalar()
        present = set(
            session.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            ).scalars()
        )
        migration = session.execute(text("SELECT version_num FROM alembic_version")).scalar()
        document_count = session.execute(text("SELECT count(*) FROM documents")).scalar()
    except SQLAlchemyError as exc:
        log.exception("Health check failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "database": "unreachable", "detail": str(exc.__class__.__name__)},
        )

    missing = [t for t in EXPECTED_TABLES if t not in present]
    ok = pgvector_version is not None and not missing
    return JSONResponse(
        status_code=200 if ok else 503,
        content={
            "status": "ok" if ok else "degraded",
            "database": "ok",
            "pgvector": pgvector_version,
            "migration": migration,
            "missing_tables": missing,
            "documents": document_count,
            "embedding": {"model": settings.embedding_model, "dim": settings.embedding_dim},
        },
    )

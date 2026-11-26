"""Database connection.

- `engine` is the connection pool to Postgres.
- `SessionLocal()` opens a session (a unit of work) for ORM queries.
- `get_session` is a FastAPI dependency that gives each request its own session
  and always closes it afterwards.
"""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from core.config import settings

# pool_pre_ping checks a pooled connection is still alive before using it,
# which avoids errors after the database restarts.
engine = create_engine(settings.database_url, pool_pre_ping=True)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: `def route(session: Session = Depends(get_session))`."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

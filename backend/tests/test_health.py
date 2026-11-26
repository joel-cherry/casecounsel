"""Milestone 1 smoke tests. They need the database, so run them inside the stack:

    docker compose exec api pytest -v
"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)
ALEMBIC_HEAD = ScriptDirectory.from_config(Config(str(Path(__file__).parents[1] / "alembic.ini"))).get_current_head()


def test_root_says_hello():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["name"] == "CaseCounsel API"


def test_health_reports_database_and_schema_ready():
    response = client.get("/health")
    body = response.json()

    assert response.status_code == 200, body
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["pgvector"], "pgvector extension should be installed"
    assert body["missing_tables"] == []
    assert body["migration"] == ALEMBIC_HEAD, "run: alembic upgrade head"

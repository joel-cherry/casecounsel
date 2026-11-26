"""Unexpected errors come back as JSON with CORS headers, so the web app can show them (api/errors.py)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from api.main import app
from core.db import get_session

client = TestClient(app)
ORIGIN = {"Origin": "http://localhost:3000"}


@pytest.fixture
def broken_session():
    """Make every route's database session fail with the given exception."""

    def use(exc: Exception):
        def failing_session():
            raise exc
            yield  # makes this a generator dependency, like the real get_session

        app.dependency_overrides[get_session] = failing_session

    yield use
    app.dependency_overrides.pop(get_session, None)


def test_database_down_is_a_503_with_a_clear_message(broken_session):
    broken_session(OperationalError("SELECT 1", {}, Exception('could not connect to server: Connection refused')))
    response = client.get("/documents", headers=ORIGIN)
    assert response.status_code == 503
    assert "database isn't reachable" in response.json()["detail"]
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_unexpected_error_is_a_json_500_with_an_error_id(broken_session):
    broken_session(RuntimeError("boom"))
    response = client.get("/documents", headers=ORIGIN)
    assert response.status_code == 500
    detail = response.json()["detail"]
    assert "Something went wrong" in detail and "error " in detail and "boom" not in detail
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_planned_errors_are_untouched():
    assert client.get("/conversations/00000000-0000-0000-0000-000000000000").status_code == 404

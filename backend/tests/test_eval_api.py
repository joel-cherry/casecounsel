"""POST /eval/run and GET /eval/runs: auth, one-at-a-time, and the summary shape (the run itself is faked)."""

import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

import api.routes.eval as eval_routes
from api.main import app
from core.config import settings
from core.db import SessionLocal
from core.models import EvalRun
from eval import run as eval_run

client = TestClient(app)
ADMIN = {"X-Admin-Token": settings.admin_token.get_secret_value()}


@pytest.fixture
def fake_run(monkeypatch, tmp_path):
    """A 2-question golden file, and a 'run' that just writes fixed metrics."""
    golden = tmp_path / "golden.jsonl"
    golden.write_text('{"id": "q1", "question": "a"}\n{"id": "q2", "question": "b"}\n', encoding="utf-8")
    monkeypatch.setattr(eval_run, "GOLDEN_PATH", golden)
    finished = threading.Event()
    created: list = []

    def fake_background(run_id, mode, limit):
        with SessionLocal() as s:
            row = s.get(EvalRun, run_id)
            row.per_question = [{"id": "q1", "question": "a", "status": "answered"}]
            row.metrics = {"retrieval": {"after_rerank": {"recall@10": 0.5, "mrr": 0.4}}, "gate": {}}
            row.status = "done"
            s.commit()
        finished.set()

    monkeypatch.setattr(eval_routes, "_run_in_background", fake_background)
    yield finished, created
    with SessionLocal() as s:
        s.execute(delete(EvalRun).where(EvalRun.id.in_(created)))
        s.commit()


def test_eval_routes_need_admin():
    assert client.post("/eval/run", json={"mode": "retrieval"}).status_code == 401
    assert client.get("/eval/runs").status_code == 401


def test_start_run_and_read_it_back(fake_run):
    finished, created = fake_run
    response = client.post("/eval/run", json={"mode": "retrieval", "limit": 1}, headers=ADMIN)
    assert response.status_code == 202
    body = response.json()
    created.append(body["eval_run_id"])
    assert body["questions"] == 1
    assert finished.wait(5)

    runs = client.get("/eval/runs", headers=ADMIN).json()
    mine = next(r for r in runs if r["id"] == body["eval_run_id"])
    assert mine["status"] == "done" and mine["mode"] == "retrieval" and mine["done"] == 1
    assert mine["headline"]["recall@10"] == 0.5

    detail = client.get(f"/eval/runs/{body['eval_run_id']}", headers=ADMIN).json()
    assert detail["config"]["low_confidence_threshold"] == settings.low_confidence_threshold
    assert detail["per_question"][0]["id"] == "q1"


def test_only_one_run_at_a_time(fake_run):
    with eval_run.running_lock:
        response = client.post("/eval/run", json={"mode": "retrieval"}, headers=ADMIN)
    assert response.status_code == 409

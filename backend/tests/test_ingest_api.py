"""POST /ingest and GET /ingest/{id}: file checks, job bookkeeping and auth.

The indexing itself (ingest_file) is replaced by a fake, so no models or LLM calls
are needed; the real pipeline is covered by the ingestion tests and the CLI.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

import core.embeddings
import ingest.jobs as jobs
from api.main import app
from api.routes.ingest import safe_filename
from core.config import settings
from core.db import SessionLocal
from core.models import IngestJob

client = TestClient(app)
ADMIN = {"X-Admin-Token": settings.admin_token.get_secret_value()}
PDF_BYTES = b"%PDF-1.4\n% a tiny fake pdf body\n"


class FakeEmbedder:
    model_name = settings.embedding_model
    dim = settings.embedding_dim


@pytest.fixture
def fake_indexing(monkeypatch, tmp_path):
    """Uploads go to a temp folder; 'indexing' just records which files it was given."""
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(core.embeddings, "get_embedder", lambda: FakeEmbedder())
    seen: list[str] = []

    def fake_ingest_file(session, path, embedder, use_llm=True):
        seen.append(path.name)
        if "broken" in path.name:
            raise ValueError("cannot parse")
        return {"status": "done", "document_id": 1, "title": path.stem}

    monkeypatch.setattr(jobs, "ingest_file", fake_ingest_file)
    created: list[str] = []
    yield seen, created
    with SessionLocal() as s:
        s.execute(delete(IngestJob).where(IngestJob.id.in_(created)))
        s.commit()


def test_safe_filename():
    assert safe_filename("../../etc/passwd.txt") == "passwd.txt"
    assert safe_filename("C:\\Users\\x\\My Judgment (2019).PDF") == "My_Judgment_(2019).pdf"
    assert safe_filename("???.txt") == "upload.txt"


def test_upload_requires_admin_token():
    files = [("files", ("a.txt", b"text", "text/plain"))]
    assert client.post("/ingest", files=files).status_code == 401
    assert client.get("/ingest").status_code == 401


def test_upload_runs_job_and_reports_each_file(fake_indexing):
    seen, created = fake_indexing
    files = [
        ("files", ("good.txt", b"A judgment text.", "text/plain")),
        ("files", ("good.pdf", PDF_BYTES, "application/pdf")),
        ("files", ("broken.txt", b"Will fail while indexing.", "text/plain")),
        ("files", ("fake.pdf", b"not really a pdf", "application/pdf")),
        ("files", ("notes.docx", b"x", "application/octet-stream")),
        ("files", ("empty.txt", b"", "text/plain")),
    ]
    response = client.post("/ingest", files=files, data={"use_llm": "false"}, headers=ADMIN)
    assert response.status_code == 202
    job_id = response.json()["id"]
    created.append(job_id)

    # TestClient runs background tasks before returning, so the job is already finished.
    job = client.get(f"/ingest/{job_id}", headers=ADMIN).json()
    by_name = {f["name"]: f for f in job["files"]}
    assert job["status"] == "done"
    assert by_name["good.txt"]["status"] == by_name["good.pdf"]["status"] == "done"
    assert by_name["broken.txt"]["status"] == "failed" and "cannot parse" in by_name["broken.txt"]["message"]
    assert by_name["fake.pdf"]["message"] == "Not a valid PDF file."
    assert by_name["notes.docx"]["status"] == "failed"
    assert by_name["empty.txt"]["message"] == "The file is empty."
    assert sorted(seen) == ["broken.txt", "good.pdf", "good.txt"]  # rejected files never reach indexing
    assert any(j["id"] == job_id for j in client.get("/ingest", headers=ADMIN).json())


def test_upload_with_no_acceptable_file_is_400(fake_indexing):
    response = client.post("/ingest", files=[("files", ("x.docx", b"x", "application/octet-stream"))], headers=ADMIN)
    assert response.status_code == 400
    assert "x.docx" in response.json()["detail"]


def test_same_name_twice_in_one_upload_keeps_both(fake_indexing):
    seen, created = fake_indexing
    files = [("files", ("same.txt", b"one", "text/plain")), ("files", ("same.txt", b"two", "text/plain"))]
    response = client.post("/ingest", files=files, data={"use_llm": "false"}, headers=ADMIN)
    created.append(response.json()["id"])
    assert len(set(seen)) == 2


def test_interrupted_jobs_are_marked_failed(fake_indexing):
    _, created = fake_indexing
    with SessionLocal() as s:
        job = IngestJob(status="running", files=[{"name": "a.txt", "status": "running", "message": None},
                                                 {"name": "b.txt", "status": "done", "message": None}])
        s.add(job)
        s.commit()
        created.append(str(job.id))
    assert jobs.fail_interrupted_jobs() >= 1
    with SessionLocal() as s:
        job = s.get(IngestJob, job.id)
        assert job.status == "failed"
        assert [f["status"] for f in job.files] == ["failed", "done"]

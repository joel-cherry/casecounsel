"""GET /documents, /documents/facets, /documents/{id} and DELETE /documents/{id} against the real database."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from api.main import app
from core.config import settings
from core.db import SessionLocal
from core.models import Document, Paragraph

client = TestClient(app)
ADMIN = {"X-Admin-Token": settings.admin_token.get_secret_value()}


@pytest.fixture
def some_document_id() -> int:
    with SessionLocal() as s:
        doc_id = s.scalar(select(Document.id).where(Document.court.is_not(None)).order_by(Document.id).limit(1))
    if doc_id is None:
        pytest.skip("no ingested documents; run `python -m ingest` first")
    return doc_id


def test_list_documents_pages_and_filters(some_document_id):
    page = client.get("/documents", params={"page_size": 5}).json()
    assert page["total"] >= 1 and len(page["items"]) <= 5

    court = client.get(f"/documents/{some_document_id}").json()["court"]
    filtered = client.get("/documents", params={"court": court, "page_size": 100}).json()
    assert filtered["total"] >= 1
    assert all(item["court"] == court for item in filtered["items"])


def test_year_filter_is_inclusive(some_document_id):
    doc = client.get(f"/documents/{some_document_id}").json()
    if not doc["year"]:
        pytest.skip("document has no date")
    same_year = client.get("/documents", params={"year_from": doc["year"], "year_to": doc["year"], "page_size": 100}).json()
    assert all(item["year"] == doc["year"] for item in same_year["items"])
    assert same_year["total"] >= 1


def test_facets_have_counts(some_document_id):
    facets = client.get("/documents/facets").json()
    assert facets["total"] >= 1
    assert facets["courts"] and all(c["count"] > 0 for c in facets["courts"])
    assert facets["year_min"] <= facets["year_max"]


def test_document_detail_has_ordered_paragraphs(some_document_id):
    doc = client.get(f"/documents/{some_document_id}").json()
    seqs = [p["seq"] for p in doc["paragraphs"]]
    assert seqs == sorted(seqs) and seqs[0] == 1
    assert {"label", "section_type", "text", "noise"} <= doc["paragraphs"][0].keys()


def test_unknown_document_is_404():
    assert client.get("/documents/999999999").status_code == 404


def test_delete_needs_admin_token_and_removes_paragraphs():
    with SessionLocal() as s:
        doc = Document(doc_key=f"test_{uuid.uuid4().hex}", content_hash=uuid.uuid4().hex, source="upload",
                       source_file="test.txt", title="Test v. Delete", area_of_law=["other"])
        s.add(doc)
        s.flush()
        s.add(Paragraph(document_id=doc.id, seq=1, section_type="facts", text="Some text."))
        s.commit()
        doc_id = doc.id

    assert client.delete(f"/documents/{doc_id}").status_code == 401
    assert client.delete(f"/documents/{doc_id}", headers={"X-Admin-Token": "wrong"}).status_code == 401
    response = client.delete(f"/documents/{doc_id}", headers=ADMIN)
    assert response.status_code == 200 and response.json()["deleted"] == doc_id

    with SessionLocal() as s:
        assert s.get(Document, doc_id) is None
        assert s.scalar(select(Paragraph.id).where(Paragraph.document_id == doc_id)) is None  # cascaded

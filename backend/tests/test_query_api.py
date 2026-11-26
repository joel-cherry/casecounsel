"""POST /query and GET /conversations end to end, with a fake LLM and fake retrieval (no network, no models).

Retrieval returns real chunks from the database, so source building, paragraph
lookups, verification, numbering, saving and the API shape are all exercised.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text

import generation.answer as answer_module
from api.main import app
from core.db import SessionLocal
from core.llm import LLMResult, LLMUnavailable
from core.models import Conversation, Message
from generation.schemas import Answer, Citation, Claim, Precedent
from generation.sources import split_paragraphs
from retrieval.hybrid import Candidate
from retrieval.retrieve import RetrievalResult
from retrieval.understand import basic_plan

client = TestClient(app)


def _candidates(session) -> list[Candidate]:
    rows = session.execute(text(
        "SELECT c.id AS chunk_id, c.document_id, d.title, d.court, d.decision_date, d.citations, c.section_type, "
        "c.para_seq_start, c.para_seq_end, c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.noise IS NULL AND c.section_type = 'reasoning' AND c.text LIKE '[¶%' ORDER BY c.id LIMIT 2"
    )).all()
    if len(rows) < 2:
        pytest.skip("no ingested chunks; run `python -m ingest` first")
    return [Candidate(**r._asdict(), vec_rank=i + 1, kw_rank=None, similarity=0.8, rrf=0.03, rerank_score=0.9 - i / 10)
            for i, r in enumerate(rows)]


@pytest.fixture
def fake_pipeline(monkeypatch):
    """Patch understanding, retrieval and the LLM. Yields a dict to steer the fakes."""
    with SessionLocal() as s:
        candidates = _candidates(s)
    state = {"low_confidence": False, "llm_calls": 0, "llm_error": None, "created": []}

    monkeypatch.setattr(answer_module, "make_plan", lambda q, history=None: (basic_plan(q), "basic (test)"))

    def fake_retrieve(question, filters, plan, session):
        return RetrievalResult(plan=plan, candidates=candidates, top=[] if state["low_confidence"] else candidates,
                               low_confidence=state["low_confidence"], timing_ms={"search": 1})
    monkeypatch.setattr(answer_module, "retrieve", fake_retrieve)

    def fake_llm(system, prompt, schema, models, thinking):
        state["llm_calls"] += 1
        if state["llm_error"]:
            raise state["llm_error"]
        marker, para_text = split_paragraphs(candidates[0].text)[0]
        real = Citation(case_ref="D1", para=marker.lstrip("¶"), quote=" ".join(para_text.split()[:12]))
        fake = Citation(case_ref="D1", para=marker.lstrip("¶"), quote="the court awarded the tenant ten lakh rupees as damages")
        answer = Answer(
            answerable=True,
            issues=[Claim(text="An issue.", citations=[real])],
            precedents=[Precedent(case_ref="D1", how_decided=[Claim(text="In [D1] the court held this.", citations=[real])],
                                  why_relevant=[Claim(text="Similar facts.", citations=[real, fake])])],
            analysis=[Claim(text="Invented claim.", citations=[fake])],
            next_steps=[Claim(text="Talk to an advocate.", citations=[])],
            model_confidence="medium",
        )
        return LLMResult(value=answer, model="fake-model", latency_ms=5)
    monkeypatch.setattr(answer_module, "ask_structured", fake_llm)

    yield state
    with SessionLocal() as s:  # remove the conversations the test created
        s.execute(delete(Conversation).where(Conversation.id.in_(state["created"])))
        s.commit()


def _post(state, **body):
    response = client.post("/query", json={"question": "My landlord locked me out.", **body})
    if response.status_code == 200:
        state["created"].append(uuid.UUID(response.json()["conversation_id"]))
    return response


def test_query_returns_verified_answer(fake_pipeline):
    r = _post(fake_pipeline)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "answered"
    assert body["disclaimer"].startswith("CaseCounsel provides general legal information")
    answer = body["answer"]
    assert answer["analysis"] == []  # its only citation was invented -> dropped
    assert answer["next_steps"][0]["general_guidance"] is True
    precedent = answer["precedents"][0]
    assert precedent["how_decided"][0]["citations"] == [1]
    assert "[D1]" not in precedent["how_decided"][0]["text"]  # case ref replaced by the case name
    assert precedent["why_relevant"][0]["citations"] == [1]  # the fake citation was removed, the real one kept
    assert [s["n"] for s in body["sources"]] == [1]  # same paragraph cited 4 times -> one numbered source
    assert body["sources"][0]["url"].startswith(f"/case/{precedent['document_id']}")

    with SessionLocal() as s:  # the audit trail was saved
        saved = s.scalars(select(Message).where(Message.id == uuid.UUID(body["message_id"]))).one()
        assert saved.models == {"query": "basic (test)", "answer": "fake-model"}
        assert len(saved.dropped["items"]) == 3  # fake quote x2, plus the analysis claim
        assert saved.cited_chunk_ids == [body["sources"][0]["chunk_id"]]


def test_follow_up_and_conversation_history(fake_pipeline):
    first = _post(fake_pipeline).json()
    second = _post(fake_pipeline, conversation_id=first["conversation_id"])
    assert second.status_code == 200 and second.json()["conversation_id"] == first["conversation_id"]
    history = client.get(f"/conversations/{first['conversation_id']}").json()
    assert [m["role"] for m in history["messages"]] == ["user", "assistant", "user", "assistant"]
    assert client.get(f"/conversations/{uuid.uuid4()}").status_code == 404
    assert _post(fake_pipeline, conversation_id=str(uuid.uuid4())).status_code == 404


def test_low_confidence_skips_the_llm(fake_pipeline):
    fake_pipeline["low_confidence"] = True
    body = _post(fake_pipeline).json()
    assert body["status"] == "low_confidence"
    assert body["answer"] is None and body["possibly_related"]
    assert fake_pipeline["llm_calls"] == 0
    assert body["disclaimer"]


def test_busy_llm_gives_friendly_503(fake_pipeline):
    fake_pipeline["llm_error"] = LLMUnavailable("all busy")
    r = _post(fake_pipeline)
    assert r.status_code == 503
    assert "try again" in r.json()["detail"]


def test_input_validation():
    assert client.post("/query", json={"question": ""}).status_code == 422
    assert client.post("/query", json={"question": "ok?", "filters": {"year_from": 1200}}).status_code == 422


def _stream(state, **body) -> list[dict]:
    import json

    response = client.post("/query/stream", json={"question": "My landlord locked me out.", **body})
    assert response.status_code == 200 and response.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(line) for line in response.text.splitlines() if line]
    if "result" in events[-1]:
        state["created"].append(uuid.UUID(events[-1]["result"]["conversation_id"]))
    return events


def test_stream_reports_stages_then_the_same_result(fake_pipeline):
    events = _stream(fake_pipeline)
    assert [e.get("stage") for e in events[:-1]] == ["understand", "search", "generate", "verify"]
    assert events[2]["passages"] == 2 and events[2]["judgments"] >= 1
    result = events[-1]["result"]
    assert result["status"] == "answered" and [s["n"] for s in result["sources"]] == [1]


def test_stream_low_confidence_skips_generate(fake_pipeline):
    fake_pipeline["low_confidence"] = True
    events = _stream(fake_pipeline)
    assert [e.get("stage") for e in events[:-1]] == ["understand", "search"]
    assert events[-1]["result"]["status"] == "low_confidence"


def test_stream_errors_arrive_as_an_event(fake_pipeline):
    fake_pipeline["llm_error"] = LLMUnavailable("all busy")
    assert _stream(fake_pipeline)[-1]["error"]["status"] == 503
    fake_pipeline["llm_error"] = None
    assert _stream(fake_pipeline, conversation_id=str(uuid.uuid4()))[-1]["error"]["status"] == 404

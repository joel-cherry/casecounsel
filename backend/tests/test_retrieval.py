"""Milestone 3: retrieval building blocks, plus one database test of the hybrid search."""

from datetime import date

import pytest
from sqlalchemy import text

from core.db import SessionLocal
from retrieval.hybrid import Candidate, Filters, choose_keywords, filter_sql, hybrid_search
from retrieval.rerank import pick_diverse
from retrieval.understand import basic_plan


def _candidate(chunk_id: int, document_id: int) -> Candidate:
    return Candidate(
        chunk_id=chunk_id, document_id=document_id, title="A v. B", court="X", decision_date=date(2020, 1, 1),
        citations=None, section_type="reasoning", para_seq_start=1, para_seq_end=1, text="...",
        vec_rank=1, kw_rank=None, similarity=0.5, rrf=0.01,
    )


def test_choose_keywords_drops_common_and_unknown_words():
    counts = {"section": 6000, "court": 8000, "landlord": 120, "evict": 90, "notic": 1400, "zzz": 0}
    # 10,000 chunks, max 15% -> "section" (60%) and "court" (80%) go; "zzz" matches nothing.
    assert choose_keywords(counts, 10_000, 0.15, 12) == ["evict", "landlord", "notic"]
    assert choose_keywords(counts, 10_000, 0.15, 2) == ["evict", "landlord"]  # rarest first


def test_choose_keywords_keeps_two_rarest_if_all_common():
    assert choose_keywords({"court": 8000, "order": 5000, "section": 6000}, 10_000, 0.15, 12) == ["order", "section"]
    assert choose_keywords({}, 10_000, 0.15, 12) == []


def test_pick_diverse_caps_chunks_per_case():
    ranked = [_candidate(i, doc) for i, doc in enumerate([1, 1, 1, 1, 2, 2, 3, 4, 5], start=1)]
    picked = pick_diverse(ranked, top_n=5, max_per_case=3)
    assert [c.document_id for c in picked] == [1, 1, 1, 2, 2]
    assert len(pick_diverse(ranked, top_n=8, max_per_case=1)) == 5  # only 5 distinct cases


def test_filter_sql():
    where, params = filter_sql(Filters())
    assert where == "TRUE" and params == {}
    where, params = filter_sql(Filters(courts=["Supreme Court of India"], year_from=1990, areas=["tax"]))
    assert "d.court = ANY(:courts)" in where and "make_date(:year_from" in where and "area_of_law &&" in where
    assert params == {"courts": ["Supreme Court of India"], "year_from": 1990, "areas": ["tax"]}


def test_basic_plan_uses_question_for_both_searches():
    plan = basic_plan("  my landlord\n evicted me  ")
    assert plan.semantic_query == plan.keyword_query == "my landlord evicted me"


def test_basic_plan_keeps_context_for_short_follow_ups():
    history = ["User asked: My husband left me. Can I claim maintenance?", "Assistant answered: Discussed ..."]
    follow_up = basic_plan("What if he remarried?", history)
    assert follow_up.semantic_query == "My husband left me. Can I claim maintenance? What if he remarried?"
    assert "Follow-up: What if he remarried?" in follow_up.standalone_question
    # A long message is a new question in its own right, searched alone.
    long = "My employer has not paid my salary for the last three months and now says I must resign first " * 2
    assert basic_plan(long, history).semantic_query == " ".join(long.split())


@pytest.fixture
def session():
    with SessionLocal() as s:
        yield s


def test_hybrid_search_applies_filters_and_skips_noise(session):
    row = session.execute(text(
        "SELECT c.embedding::text AS vec, d.court FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.noise IS NULL AND c.embedding IS NOT NULL AND d.court <> 'Supreme Court of India' LIMIT 1"
    )).first()
    if row is None:
        pytest.skip("no ingested chunks; run `python -m ingest` first")
    vector = [float(x) for x in row.vec.strip("[]").split(",")]

    results = hybrid_search(session, vector, "appeal dismissed", Filters(courts=[row.court]), limit=20)
    assert results, "the chunk we took the vector from should at least find itself"
    assert all(c.court == row.court for c in results)
    # Results are in fused (RRF) order, but the vector search's #1 must be the chunk itself.
    vector_first = next(c for c in results if c.vec_rank == 1)
    assert vector_first.similarity > 0.99

    ids = [c.chunk_id for c in results]
    noisy = session.execute(text("SELECT count(*) FROM chunks WHERE noise IS NOT NULL AND id = ANY(:ids)"), {"ids": ids})
    assert noisy.scalar() == 0

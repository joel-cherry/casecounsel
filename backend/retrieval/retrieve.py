"""The full retrieval step: question -> plan -> hybrid search -> rerank -> diverse top N.

    from retrieval.retrieve import retrieve
    result = retrieve("My landlord locked me out without notice")
    for c in result.top:
        print(c.rerank_score, c.title, c.text[:80])

Milestone 4's /query endpoint calls this, then sends `result.top` to the LLM.
"""

import time
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from core.config import settings
from core.db import SessionLocal
from core.embeddings import get_embedder
from retrieval.hybrid import Candidate, Filters, hybrid_search
from retrieval.rerank import pick_diverse, rerank
from retrieval.understand import QueryPlan, basic_plan


@dataclass
class RetrievalResult:
    plan: QueryPlan
    candidates: list[Candidate]  # everything the hybrid search returned (reranked if rerank ran)
    top: list[Candidate]  # the diverse top N: what the LLM will read
    low_confidence: bool  # best score under LOW_CONFIDENCE_THRESHOLD (or nothing found)
    timing_ms: dict[str, int] = field(default_factory=dict)


def retrieve(
    question: str,
    filters: Filters | None = None,
    plan: QueryPlan | None = None,
    use_reranker: bool = True,
    session: Session | None = None,
) -> RetrievalResult:
    timing: dict[str, int] = {}

    def lap(stage: str, started: float) -> float:
        timing[stage] = round((time.perf_counter() - started) * 1000)
        return time.perf_counter()

    t = time.perf_counter()
    plan = plan or basic_plan(question)
    query_vector = get_embedder().embed_query(plan.semantic_query)
    t = lap("embed", t)

    own_session = session is None
    session = session or SessionLocal()
    try:
        candidates = hybrid_search(session, query_vector, plan.keyword_query, filters, settings.rerank_candidates)
    finally:
        if own_session:
            session.close()
    t = lap("search", t)

    if use_reranker:
        ranked = rerank(plan.semantic_query, candidates)
        lap("rerank", t)
        best = ranked[0].rerank_score if ranked else 0.0
        low_confidence = best < settings.low_confidence_threshold
    else:
        ranked = candidates  # already in RRF order
        low_confidence = not ranked

    top = pick_diverse(ranked, settings.rerank_top_n, settings.max_chunks_per_case)
    return RetrievalResult(plan=plan, candidates=ranked, top=top, low_confidence=low_confidence, timing_ms=timing)

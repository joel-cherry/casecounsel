"""The whole query pipeline (docs/ARCHITECTURE.md §6):

    understand -> retrieve -> confidence gate -> generate -> verify -> assemble -> save

    from generation.answer import answer_question
    response = answer_question("My landlord locked me out", conversation_id=None, filters=None)

Returns a plain dict shaped like the POST /query response (§7). Every answer,
including low-confidence ones, is saved to `messages` with an audit trail: the
query plan, which chunks were retrieved / shown to the LLM / cited, what the
verifier dropped and why, the models used and per-stage timings (NFR-7).
"""

import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import settings
from core.llm import LLMBlocked, ask_structured
from core.models import Conversation, Message
from generation.prompts import ANSWER_SYSTEM, build_answer_prompt
from generation.schemas import Answer
from generation.sources import CaseSource, build_sources
from generation.verify import VerificationResult, VerifiedClaim, verify_answer
from retrieval.hybrid import Filters
from retrieval.retrieve import RetrievalResult, retrieve
from retrieval.understand import QueryPlan, make_plan

log = logging.getLogger(__name__)

DISCLAIMER = (
    "CaseCounsel provides general legal information drawn from past judgments. "
    "It is not legal advice and is not a substitute for consulting a licensed advocate."
)
LOW_CONFIDENCE_MESSAGE = (
    "I couldn't find strong precedent for this in the cases I have. The judgments below might be "
    "related, but they don't clearly address your situation. Consider rephrasing with more detail "
    "(what happened, where, and when), or consult an advocate."
)
DECLINED_MESSAGE = "The AI model declined to answer this question, so no answer was generated."
HISTORY_TURNS = 3  # earlier exchanges passed to query understanding
CASE_REF_RE = re.compile(r"\[(D\d+)\]")

# Called as each stage starts, e.g. on_stage("search", {}) - used to stream progress to the web app.
StageCallback = Callable[[str, dict], None]


def _no_progress(stage: str, info: dict) -> None:
    pass


class ConversationNotFound(Exception):
    pass


# ------------------------------------------------------------------ helpers


def _history(session: Session, conversation_id: uuid.UUID) -> list[str]:
    """Last few exchanges as one-liners for query understanding."""
    rows = session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(HISTORY_TURNS * 2)
    ).all()
    lines = []
    for m in reversed(rows):
        if m.role == "user":
            lines.append(f"User asked: {m.content.get('text', '')}")
        else:
            summary = m.content.get("summary") or m.content.get("status", "")
            lines.append(f"Assistant answered: {summary}")
    return lines


def _short_title(title: str, limit: int = 70) -> str:
    return title if len(title) <= limit else title[: limit - 1].rstrip() + "…"


def _possibly_related(retrieval: RetrievalResult, limit: int = 3) -> list[dict]:
    seen, related = set(), []
    for c in retrieval.candidates:
        if c.document_id in seen:
            continue
        seen.add(c.document_id)
        related.append({
            "document_id": c.document_id,
            "title": c.title,
            "court": c.court,
            "year": c.year,
            "score": round(c.rerank_score, 3) if c.rerank_score is not None else None,
            "url": f"/case/{c.document_id}",
        })
        if len(related) == limit:
            break
    return related


class _Assembler:
    """Turns verified claims into the API shape, numbering citations [1], [2], ... as it goes."""

    def __init__(self, cases: dict[str, CaseSource]):
        self.cases = cases
        self.sources_out: list[dict] = []
        self.numbers: dict[tuple[int, str], int] = {}  # (document_id, para key) -> n

    def claim(self, claim: VerifiedClaim) -> dict:
        numbers = []
        for c in claim.citations:
            key = (c.case.document_id, c.para.key)
            if key not in self.numbers:
                n = len(self.sources_out) + 1
                self.numbers[key] = n
                anchor = f"#para-{c.para.seq}" if c.para.seq else ""
                self.sources_out.append({
                    "n": n,
                    "document_id": c.case.document_id,
                    "chunk_id": c.para.chunk_id,
                    "title": c.case.title,
                    "court": c.case.court,
                    "year": c.case.year,
                    "para_label": c.para.label,
                    "para_seq": c.para.seq,
                    "section": c.para.section_type,
                    "quote": c.quote,
                    "url": f"/case/{c.case.document_id}{anchor}",
                })
            if self.numbers[key] not in numbers:
                numbers.append(self.numbers[key])
        out = {"text": self.case_names(claim.text), "citations": numbers}
        if claim.general_guidance:
            out["general_guidance"] = True
        return out

    def case_names(self, text: str) -> str:
        """ "In [D2] the court..." -> "In Ramdeo v. Umrao Singh the court..." """
        def name(m: re.Match) -> str:
            case = self.cases.get(m.group(1))
            return _short_title(case.title) if case else m.group(0)
        return CASE_REF_RE.sub(name, text)


def _assemble_answer(result: VerificationResult, cases: dict[str, CaseSource]) -> tuple[dict, list[dict]]:
    a = _Assembler(cases)
    answer = {
        "issues": [a.claim(c) for c in result.issues],
        "precedents": [
            {
                "document_id": p.case.document_id,
                "title": p.case.title,
                "citation": p.case.citations[0] if p.case.citations else None,
                "court": p.case.court,
                "year": p.case.year,
                "outcome": p.case.outcome,
                "how_decided": [a.claim(c) for c in p.how_decided],
                "why_relevant": [a.claim(c) for c in p.why_relevant],
                "url": f"/case/{p.case.document_id}",
            }
            for p in result.precedents
        ],
        "analysis": [a.claim(c) for c in result.analysis],
        "next_steps": [a.claim(c) for c in result.next_steps],
        "model_confidence": result.model_confidence,
    }
    return answer, a.sources_out


def _summary(answer: dict | None, status: str) -> str:
    """One line describing an answer, used as conversation history for follow-ups."""
    if not answer or status != "answered":
        return status
    titles = ", ".join(p["title"] for p in answer["precedents"][:3])
    first = (answer["analysis"] or answer["issues"] or [{"text": ""}])[0]["text"]
    return f"Discussed {titles}. {first}"[:400]


# ------------------------------------------------------------------ main entry


@dataclass
class PipelineRun:
    """Everything one pass of the pipeline produced. Nothing is saved yet."""

    plan: QueryPlan
    retrieval: RetrievalResult
    status: str  # answered | low_confidence | declined
    answer: dict | None  # API-shaped answer (only when answered)
    sources: list[dict]
    cases: dict[str, CaseSource]  # what the LLM read (empty if the gate stopped it)
    verification: VerificationResult | None  # None if the LLM wasn't called or declined
    dropped: list[dict]
    stats: dict
    models: dict
    timing: dict[str, int]


def run_pipeline(session: Session, question: str, filters: Filters | None = None,
                 history: list[str] | None = None, plan: QueryPlan | None = None,
                 on_stage: StageCallback = _no_progress) -> PipelineRun:
    """understand -> retrieve -> gate -> generate -> verify -> assemble. Used by the API and the eval.

    Pass `plan` to skip the LLM understanding step (the eval's `--plan basic`).
    `on_stage(name, info)` is called as each stage starts: understand, search, generate, verify.
    Raises LLMUnavailable/LLMError if generation fails.
    """
    started = time.perf_counter()
    timing: dict[str, int] = {}

    def lap(stage: str, since: float) -> float:
        timing[stage] = round((time.perf_counter() - since) * 1000)
        return time.perf_counter()

    filters = filters or Filters()

    # 1. Understand  2. Retrieve (hybrid + rerank)
    t = time.perf_counter()
    on_stage("understand", {})
    plan, plan_model = (plan, "given") if plan is not None else make_plan(question, history or [])
    t = lap("understand", t)
    on_stage("search", {"searching_for": plan.standalone_question})
    retrieval = retrieve(question, filters, plan=plan, session=session)
    timing.update(retrieval.timing_ms)
    t = time.perf_counter()

    models = {"query": plan_model}
    dropped: list[dict] = []
    stats: dict = {}
    answer_out, sources_out, cases, verification = None, [], {}, None

    # 3. Confidence gate: weak retrieval -> don't ask the LLM to stretch it.
    if retrieval.low_confidence or not retrieval.top:
        status = "low_confidence"
    else:
        cases = build_sources(session, retrieval.top)
        prompt = build_answer_prompt(plan.standalone_question or question, plan.legal_issues, cases)
        t = lap("build_context", t)
        on_stage("generate", {"passages": len(retrieval.top), "judgments": len(cases)})
        try:
            llm = ask_structured(
                ANSWER_SYSTEM, prompt, Answer, models=settings.llm_answer_model, thinking=settings.llm_answer_thinking
            )
        except LLMBlocked as exc:
            log.warning("Answer declined: %s", exc)
            status, llm = "declined", None
            dropped.append({"where": "answer", "reason": str(exc), "text": ""})
        t = lap("generate", t)

        if llm is not None:
            models["answer"] = llm.model
            if llm.attempts:
                models["answer_unavailable"] = llm.attempts
            # 4. Verify  5. Assemble
            on_stage("verify", {})
            verification = verify_answer(llm.value, cases)
            dropped, stats, status = verification.dropped, verification.stats, verification.status
            if status == "answered":
                answer_out, sources_out = _assemble_answer(verification, cases)
            t = lap("verify", t)

    timing["total"] = round((time.perf_counter() - started) * 1000)
    return PipelineRun(plan=plan, retrieval=retrieval, status=status, answer=answer_out, sources=sources_out,
                       cases=cases, verification=verification, dropped=dropped, stats=stats, models=models,
                       timing=timing)


def answer_question(
    session: Session,
    question: str,
    conversation_id: uuid.UUID | None = None,
    filters: Filters | None = None,
    on_stage: StageCallback = _no_progress,
) -> dict:
    """Run the pipeline and save the exchange. Raises LLMUnavailable/LLMError if generation fails."""
    # Conversation: continue an existing one, or start a new one.
    if conversation_id is not None:
        conversation = session.get(Conversation, conversation_id)
        if conversation is None:
            raise ConversationNotFound(str(conversation_id))
        history = _history(session, conversation_id)
    else:
        conversation = Conversation()
        session.add(conversation)
        session.flush()
        history = []
    filters = filters or Filters()

    run = run_pipeline(session, question, filters, history, on_stage=on_stage)
    plan, retrieval, status = run.plan, run.retrieval, run.status
    message = {
        "answered": None,
        "low_confidence": LOW_CONFIDENCE_MESSAGE,
        "declined": DECLINED_MESSAGE,
    }[status]
    response = {
        "conversation_id": str(conversation.id),
        "message_id": None,  # filled in after saving
        "status": status,
        "message": message,
        "answer": run.answer,
        "sources": run.sources,
        "possibly_related": _possibly_related(retrieval) if status != "answered" else [],
        "query_plan": {
            "standalone_question": plan.standalone_question,
            "legal_issues": plan.legal_issues,
            "relevant_acts": plan.relevant_acts,
            "area_of_law": plan.area_of_law,
        },
        "suggested_filters": plan.suggested_filters.model_dump(exclude_defaults=True),
        "disclaimer": DISCLAIMER,
        "timing_ms": run.timing,
    }

    # 6. Save both sides of the exchange, with the audit trail.
    session.add(Message(conversation_id=conversation.id, role="user", content={"text": question},
                        filters=asdict(filters)))
    assistant = Message(
        conversation_id=conversation.id,
        role="assistant",
        content={**{k: response[k] for k in ("status", "message", "answer", "sources", "possibly_related",
                                              "query_plan", "disclaimer")}, "summary": _summary(run.answer, status)},
        filters=asdict(filters),
        query_plan=plan.model_dump(),
        retrieved_chunk_ids=[c.chunk_id for c in retrieval.candidates],
        context_chunk_ids=[c.chunk_id for c in retrieval.top],
        cited_chunk_ids=sorted({s["chunk_id"] for s in run.sources}),
        dropped={"items": run.dropped, "stats": run.stats},
        scores={str(c.chunk_id): {"rerank": c.rerank_score, "rrf": c.rrf} for c in retrieval.candidates},
        models=run.models,
        latency_ms=run.timing,
    )
    session.add(assistant)
    session.commit()
    response["message_id"] = str(assistant.id)
    return response

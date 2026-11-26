"""Query understanding: turn the user's question into a QueryPlan.

Two versions, interchangeable because everything after this step only reads the plan:

- `basic_plan`: no LLM. The question itself is used for both searches.
- `llm_plan`:   the LLM rewrites the user's story into legal language (issues,
  facts, acts with old and new names, area of law), writes better search text,
  and turns follow-up questions into standalone ones.

`make_plan` uses the LLM and falls back to `basic_plan` if the LLM is down, so
a busy API slows answers down but never stops search from working.

Why it matters: "My husband deserted me. Can I claim maintenance?" shares few
words with judgments that say "maintenance under Section 125 Cr.P.C." (D-034).
"""

import logging

from pydantic import BaseModel, Field

from core.config import settings
from core.llm import LLMError, ask_structured
from ingest.metadata import AREAS

log = logging.getLogger(__name__)


class SuggestedFilters(BaseModel):
    """Filters the plan *suggests*. Shown to the user, never applied automatically (D-008)."""

    courts: list[str] = Field(default_factory=list)
    year_from: int | None = None
    year_to: int | None = None


class QueryPlan(BaseModel):
    standalone_question: str = Field(description="The user's question, rewritten to make sense on its own.")
    legal_issues: list[str] = Field(default_factory=list, description="The legal questions a court would ask.")
    key_facts: list[str] = Field(default_factory=list, description="Facts that matter legally.")
    relevant_acts: list[str] = Field(
        default_factory=list,
        description='Statutes and sections, with old and new names, e.g. "IPC s. 420", "BNS s. 318".',
    )
    area_of_law: list[str] = Field(default_factory=list, description="1-3 areas from the allowed list.")
    semantic_query: str = Field(
        description="2-3 sentences describing the legal issue the way a judgment would, for a vector search."
    )
    keyword_query: str = Field(
        description="10-20 distinctive legal terms and section numbers, space-separated, no AND/OR/quotes."
    )
    suggested_filters: SuggestedFilters = Field(default_factory=SuggestedFilters)


FOLLOW_UP_MAX_WORDS = 20  # a shorter message mid-conversation is treated as a follow-up


def basic_plan(question: str, history: list[str] | None = None) -> QueryPlan:
    """No-LLM plan: search with the question as typed.

    In a conversation, a short message is usually a follow-up ("what if he remarried?")
    that means nothing on its own, so it is searched together with the previous question.
    """
    question = " ".join(question.split())
    previous = next((h.removeprefix("User asked: ") for h in reversed(history or []) if h.startswith("User asked: ")),
                    None)
    if previous and len(question.split()) < FOLLOW_UP_MAX_WORDS:
        return QueryPlan(standalone_question=f"{previous} Follow-up: {question}",
                         semantic_query=f"{previous} {question}", keyword_query=f"{previous} {question}")
    return QueryPlan(standalone_question=question, semantic_query=question, keyword_query=question)


PLAN_SYSTEM = f"""You help search a database of Indian court judgments (High Courts and the Supreme Court).
A member of the public describes their situation in everyday words. Turn it into a search plan.

Rules:
- legal_issues: the questions a court would have to decide, in legal terms.
- relevant_acts: the statutes and sections that usually govern this, as "Act s. N". When a criminal-law
  provision was renamed in 2024, give both: IPC <-> BNS, CrPC <-> BNSS, Evidence Act <-> BSA
  (e.g. "CrPC s. 125" and "BNSS s. 144"). Only well-known, clearly applicable provisions.
- area_of_law: 1-3 values, only from this list: {", ".join(AREAS)}.
- semantic_query: 2-3 sentences describing the dispute the way a judgment would describe it.
- keyword_query: 10-20 distinctive words a relevant judgment would contain (legal terms, section numbers,
  short act names like "Cr.P.C."), space-separated. No AND/OR, no quotes.
- standalone_question: if earlier conversation is given, rewrite the new question so it makes sense alone.
- suggested_filters: only if the user explicitly mentions a court or a time period; otherwise leave empty.
- Keep the facts as the user gave them, including any country, state or city they name. Never replace
  a place outside India with India: a question about another country stays about that country.
- Do not answer the question or give advice. Only plan the search."""


def _plan_prompt(question: str, history: list[str]) -> str:
    if not history:
        return f"User's situation:\n{question}"
    earlier = "\n".join(f"- {turn}" for turn in history[-6:])
    return f"Earlier in this conversation:\n{earlier}\n\nNew question:\n{question}"


def llm_plan(question: str, history: list[str] | None = None) -> tuple[QueryPlan, str]:
    """(plan, model used). Raises LLMError if the LLM can't be used."""
    result = ask_structured(
        PLAN_SYSTEM,
        _plan_prompt(question, history or []),
        QueryPlan,
        models=settings.llm_query_model,
        thinking=settings.llm_query_thinking,
        timeout_seconds=settings.llm_query_timeout_seconds,
    )
    plan = result.value
    plan.area_of_law = [a for a in plan.area_of_law if a in AREAS]  # drop anything off the list
    if not plan.semantic_query.strip():
        plan.semantic_query = plan.standalone_question or question
    if not plan.keyword_query.strip():
        plan.keyword_query = question
    return plan, result.model


def make_plan(question: str, history: list[str] | None = None) -> tuple[QueryPlan, str]:
    """LLM plan if possible, else the basic plan. Returns (plan, how it was made)."""
    try:
        return llm_plan(question, history)
    except LLMError as exc:
        log.warning("Query understanding fell back to the basic plan: %s", exc)
        return basic_plan(question, history), "basic (LLM unavailable)"

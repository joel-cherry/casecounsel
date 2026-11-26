"""LLM-as-judge for citation faithfulness (ARCHITECTURE §11, D-040).

The verifier (generation/verify.py) proves each quote is really in the cited
paragraph. It can't tell whether the *sentence* around it says what the paragraph
says. This judge reads every (claim, cited paragraph) pair of an answer and rates it:

    supported    the paragraph backs what the claim says about the case
    partial      it backs some of it, or the claim overstates it
    unsupported  the paragraph doesn't say this

One LLM call per answer, with all its pairs. Use a different model from the one
that wrote the answer if you can (LLM_JUDGE_MODEL), and spot-check the CSV export:
a judge is a measuring tool with its own errors.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import settings
from core.llm import ask_structured
from core.models import Paragraph


@dataclass
class JudgePair:
    pair_id: str  # "P1", "P2", ...
    section: str  # issues | precedent | analysis | next_steps
    claim: str
    source_n: int
    case_title: str
    paragraph: str


class Verdict(BaseModel):
    pair_id: str
    verdict: Literal["supported", "partial", "unsupported"]
    reason: str = Field(description="One short sentence.")


class Verdicts(BaseModel):
    verdicts: list[Verdict]


JUDGE_SYSTEM = """You check citations in answers written by a legal research assistant.
Each item is a CLAIM from the answer and the court PARAGRAPH it cites.

Judge only what the claim says about the case or the law: what the court found, held, said or did.
Ignore parts that only talk about the reader's own situation or give advice.

- supported: the paragraph clearly backs that part of the claim.
- partial: the paragraph backs some of it, or the claim states it more broadly or strongly than the paragraph does.
- unsupported: the paragraph does not say this, or says something different.

Be strict and literal. Return one verdict per pair_id."""


def collect_pairs(session: Session, answer: dict, sources: list[dict]) -> list[JudgePair]:
    """Every (claim, cited paragraph) pair in an API-shaped answer."""
    by_n = {s["n"]: s for s in sources}
    claims: list[tuple[str, dict]] = [("issues", c) for c in answer.get("issues", [])]
    for p in answer.get("precedents", []):
        claims += [("precedent", c) for c in p.get("how_decided", []) + p.get("why_relevant", [])]
    claims += [("analysis", c) for c in answer.get("analysis", [])]
    claims += [("next_steps", c) for c in answer.get("next_steps", [])]

    pairs: list[JudgePair] = []
    texts: dict[tuple[int, int], str] = {}
    for section, claim in claims:
        for n in claim.get("citations", []):
            src = by_n.get(n)
            if src is None:
                continue
            key = (src["document_id"], src["para_seq"])
            if key not in texts:
                texts[key] = session.scalar(
                    select(Paragraph.text).where(Paragraph.document_id == key[0], Paragraph.seq == key[1])
                ) or ""
            pairs.append(JudgePair(f"P{len(pairs) + 1}", section, claim["text"], n, src["title"], texts[key]))
    return pairs


def judge_pairs(pairs: list[JudgePair]) -> tuple[dict[str, Verdict], str]:
    """Returns {pair_id: Verdict} and the judge model used. Raises core.llm.LLMError."""
    if not pairs:
        return {}, ""
    blocks = "\n\n".join(
        f"[{p.pair_id}]\nCLAIM: {p.claim}\nPARAGRAPH (from {p.case_title}):\n{' '.join(p.paragraph.split()[:450])}"
        for p in pairs
    )
    result = ask_structured(JUDGE_SYSTEM, blocks, Verdicts, models=settings.llm_judge_model, thinking="low")
    return {v.pair_id: v for v in result.value.verdicts}, result.model

"""Draft golden-set questions from corpus judgments, for a human to review (ARCHITECTURE §11, D-040).

    python -m eval.draft                     # ~60 judgments -> eval/golden_draft.jsonl
    python -m eval.draft --n 10              # fewer, to try it out
    python -m eval.draft --label-only        # redo just the "also relevant" step on an existing draft

Two LLM steps per judgment:
1. WRITE: from the judgment's facts and ending, the LLM writes the situation as the
   affected person would describe it: everyday words, no names, no section numbers,
   no copied phrases, no hint of the result. Judgments that are purely procedural
   (an adjournment, condoning a delay) are marked unusable and skipped.
2. LABEL: the question is run through retrieval, and the LLM marks which of the other
   top judgments a lawyer would also cite for it. Without this, a good result that
   isn't the source judgment would count as a miss ("pooled" relevance labels).

A leak check flags any 5-word phrase copied from the judgment and any digits.
The output is a *draft*: read it, fix or delete questions, then save the kept ones
as eval/golden.jsonl.
"""

import argparse
import json
import random
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import select, text

from core.config import settings
from core.db import SessionLocal
from core.llm import LLMError, LLMUnavailable, ask_structured
from core.models import Document, Paragraph
from retrieval.retrieve import retrieve
from retrieval.understand import make_plan

EVAL_DIR = Path(__file__).parent
DRAFT_PATH = EVAL_DIR / "golden_draft.jsonl"
PAUSE_SECONDS = 3.0  # free-tier friendly
SKIP_AREAS = {"other", "unclassified"}


class DraftQuestion(BaseModel):
    usable: bool = Field(description="False if the judgment only decides a procedural point (adjournment, delay, "
                                      "transfer, withdrawal) that no member of the public would ask about.")
    question: str = Field(description="The situation in the affected person's own words, 1-3 sentences, under 70 words, "
                                      "ending with what they want to know.")
    key_issue: str = Field(description="One sentence: the legal issue the judgment decides (for the reviewer).")


WRITE_SYSTEM = """You help build a test set for a legal-information search tool used by ordinary people in India.
You get an excerpt of a court judgment. Write the question that the person affected (or their relative)
might type BEFORE going to court, describing their situation.

Rules:
- First person, everyday words, the way a non-lawyer talks ("my landlord", "the police", "my employer").
- No names of people, companies, places or courts. No section numbers, Act names, case numbers or dates.
- Do not copy any phrase of 4 or more words from the judgment. Do not use legal Latin or court jargon.
- Do not reveal or hint at how the court decided.
- 1-3 sentences, under 70 words, ending with what they want to know.
- If the judgment only decides a procedural point no member of the public would ask about, set usable=false."""


class RelevantPick(BaseModel):
    ref: str = Field(description="The candidate's ref, e.g. 'C3'.")
    reason: str = Field(description="Why a lawyer would cite it for this situation, in one short sentence.")


class RelevanceLabels(BaseModel):
    relevant: list[RelevantPick] = Field(description="Only candidates that clearly decide the same central legal issue. Often empty.")


LABEL_SYSTEM = """You label search results for a legal test set. Given a person's situation and some candidate
Indian court judgments (title plus a passage), list the candidates that a lawyer would cite as relevant
precedent for the CENTRAL legal issue of the situation. Be strict: sharing a topic is not enough; the
judgment must decide the same kind of question. When unsure, leave it out. An empty list is fine."""


def ask_patiently(*args, tries: int = 3, wait: float = 20.0, **kwargs):
    """ask_structured, but when every model is busy (free tier), wait and try again."""
    for attempt in range(1, tries + 1):
        try:
            return ask_structured(*args, **kwargs)
        except LLMUnavailable:
            if attempt == tries:
                raise
            time.sleep(wait * attempt)


# ------------------------------------------------------------------ picking


def pick_documents(session, n: int, sc_share: float, seed: int) -> list[Document]:
    """Spread the picks over areas of law (round-robin), with about sc_share from the Supreme Court."""
    rows = session.execute(text("""
        SELECT d.id FROM documents d
        WHERE d.source <> 'upload'
          AND (SELECT count(*) FROM chunks c WHERE c.document_id = d.id AND c.noise IS NULL) >= 3
          AND EXISTS (SELECT 1 FROM paragraphs p WHERE p.document_id = d.id AND p.section_type IN ('facts', 'reasoning'))
    """)).scalars().all()
    docs = session.scalars(select(Document).where(Document.id.in_(rows))).all()
    rng = random.Random(seed)
    rng.shuffle(docs)

    def bucket(d: Document) -> str:
        areas = [a for a in (d.area_of_law or []) if a not in SKIP_AREAS]
        return areas[0] if areas else "other"

    picked: list[Document] = []
    n_sc = round(n * sc_share)
    for want_sc, quota in ((True, n_sc), (False, n - n_sc)):
        by_area: dict[str, list[Document]] = defaultdict(list)
        for d in docs:
            if (d.court == "Supreme Court of India") == want_sc and bucket(d) != "other":
                by_area[bucket(d)].append(d)
        taken = 0
        while taken < quota and any(by_area.values()):
            for area in sorted(by_area, key=lambda a: -len(by_area[a])):
                if by_area[area] and taken < quota:
                    picked.append(by_area[area].pop())
                    taken += 1
    return picked


def excerpt(session, doc: Document, facts_words: int = 700, end_words: int = 250) -> str:
    paras = session.scalars(select(Paragraph).where(Paragraph.document_id == doc.id).order_by(Paragraph.seq)).all()
    body = [p for p in paras if p.section_type not in ("header", "headnote")]
    facts = [p.text for p in body if p.section_type == "facts"] or [p.text for p in body[:8]]
    start = " ".join(" ".join(facts).split()[:facts_words])
    end = " ".join(" ".join(p.text for p in body[-4:]).split()[-end_words:])
    return f"Area of law: {', '.join(doc.area_of_law or [])}\n\nFACTS:\n{start}\n\nEND OF JUDGMENT:\n{end}"


# ------------------------------------------------------------------ leak check


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z]+", s.lower())


def copied_phrase(question: str, source_text: str, n: int = 5) -> str | None:
    """The first n-word phrase of the question that also appears in the judgment, if any."""
    q = _words(question)
    source = " " + " ".join(_words(source_text)) + " "
    for i in range(len(q) - n + 1):
        phrase = " ".join(q[i:i + n])
        if f" {phrase} " in source:
            return phrase
    return None


# ------------------------------------------------------------------ labelling


def label_also_relevant(session, question: str, source_key: str) -> list[dict]:
    """Ask the LLM which of the other top-10 retrieved judgments are also relevant."""
    plan, _ = make_plan(question)
    result = retrieve(question, plan=plan, session=session)
    seen, candidates = {source_key}, []
    keys = dict(session.execute(select(Document.id, Document.doc_key)).all())
    for c in result.candidates:
        key = keys[c.document_id]
        if key in seen:
            continue
        seen.add(key)
        candidates.append((f"C{len(candidates) + 1}", key, c))
        if len(candidates) == 10:
            break
    if not candidates:
        return []
    blocks = "\n\n".join(
        f"[{ref}] {c.title} ({c.court}, {c.year})\n{' '.join(c.text.split()[:220])}" for ref, _, c in candidates
    )
    res = ask_patiently(LABEL_SYSTEM, f"SITUATION:\n{question}\n\nCANDIDATES:\n{blocks}", RelevanceLabels,
                         models=settings.llm_metadata_model, thinking="low")
    by_ref = {ref: (key, c) for ref, key, c in candidates}
    return [{"doc_key": by_ref[p.ref][0], "title": by_ref[p.ref][1].title, "reason": p.reason}
            for p in res.value.relevant if p.ref in by_ref]


# ------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eval.draft", description=__doc__.splitlines()[0])
    parser.add_argument("--n", type=int, default=60, help="how many judgments to draft from")
    parser.add_argument("--sc-share", type=float, default=0.17, help="share of Supreme Court judgments (~10 of 60)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", type=Path, default=DRAFT_PATH)
    parser.add_argument("--label-only", action="store_true", help="only (re)label also-relevant on an existing draft")
    parser.add_argument("--resume", action="store_true",
                        help="keep the existing draft file: draft only the picked judgments it doesn't have yet, "
                             "and label only questions whose labelling failed or never ran")
    args = parser.parse_args(argv)

    from core.embeddings import get_embedder
    from retrieval.rerank import get_reranker

    get_embedder(), get_reranker()
    with SessionLocal() as session:
        existing = []
        if (args.label_only or args.resume) and args.out.exists():
            existing = [json.loads(line) for line in args.out.read_text(encoding="utf-8").splitlines() if line.strip()]
        if args.label_only:
            drafts = existing
        else:
            drafts = existing
            have = {d["doc_key"] for d in drafts}
            docs = [d for d in pick_documents(session, args.n, args.sc_share, args.seed) if d.doc_key not in have]
            print(f"Drafting from {len(docs)} judgments ({len(have)} already drafted)")
            for i, doc in enumerate(docs, start=1):
                source = excerpt(session, doc)
                try:
                    res = ask_patiently(WRITE_SYSTEM, source, DraftQuestion, models=settings.llm_metadata_model,
                                        thinking="low")
                except LLMError as exc:
                    print(f"[{i}] {doc.doc_key}: failed ({exc})")
                    time.sleep(PAUSE_SECONDS)
                    continue
                d = res.value
                leak = copied_phrase(d.question, doc.full_text or "")
                flags = [f"copied: '{leak}'"] if leak else []
                if re.search(r"\d", d.question):
                    flags.append("has digits")
                drafts.append({
                    "doc_key": doc.doc_key, "title": doc.title, "court": doc.court,
                    "court_kind": "sc" if doc.court == "Supreme Court of India" else "hc",
                    "area": next((a for a in doc.area_of_law or [] if a not in SKIP_AREAS), "other"),
                    "usable": d.usable, "question": d.question.strip(), "key_issue": d.key_issue, "flags": flags,
                })
                print(f"[{i}] {'OK ' if d.usable else 'SKIP'} {doc.title[:45]!r}: {d.question[:90]}"
                      + (f"  FLAGS {flags}" if flags else ""))
                time.sleep(PAUSE_SECONDS)

        print("\nLabelling also-relevant judgments ...")
        for i, d in enumerate(drafts, start=1):
            if not d["usable"]:
                continue
            failed_before = any(f.startswith("labelling failed") for f in d.get("flags", []))
            if args.resume and "also_relevant" in d and not failed_before:
                continue
            d["flags"] = [f for f in d.get("flags", []) if not f.startswith("labelling failed")]
            try:
                d["also_relevant"] = label_also_relevant(session, d["question"], d["doc_key"])
            except LLMError as exc:
                d["also_relevant"] = []
                d["flags"] = [*d.get("flags", []), f"labelling failed: {exc}"[:120]]
            print(f"[{i}] {len(d['also_relevant'])} also relevant: {[a['title'][:40] for a in d['also_relevant']]}")
            time.sleep(PAUSE_SECONDS)

    args.out.write_text("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in drafts), encoding="utf-8")
    usable = sum(d["usable"] for d in drafts)
    print(f"\nWrote {len(drafts)} drafts ({usable} usable) to {args.out}. Review them, then save eval/golden.jsonl.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

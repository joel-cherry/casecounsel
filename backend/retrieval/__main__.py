"""CLI: show what retrieval finds for a question.

    python -m retrieval "My landlord locked me out without notice"
    python -m retrieval "bail for cheque bounce" --court "Supreme Court of India" --year-from 1990
    python -m retrieval "..." --area tenancy_rent --area property_land
    python -m retrieval "..." --no-rerank        # hybrid (RRF) order only
    python -m retrieval "..." --llm              # let the LLM rewrite the question first (milestone 4)
    python -m retrieval "..." --all --full       # every candidate, full chunk text

Columns: rerank = cross-encoder score (0..1), rrf = fusion score,
vec / kw = rank in the vector / keyword search ("-" = not in that list).
"""

import argparse
import logging
import sys
import textwrap
import time

from core.config import settings
from core.embeddings import get_embedder
from retrieval.hybrid import Candidate, Filters
from retrieval.rerank import get_reranker
from retrieval.retrieve import retrieve
from retrieval.understand import make_plan


def _paras(c: Candidate) -> str:
    """Our paragraph sequence numbers (the case viewer anchors), not the printed ¶ labels."""
    if c.para_seq_start == c.para_seq_end:
        return f"para #{c.para_seq_start}"
    return f"paras #{c.para_seq_start}-{c.para_seq_end}"


def _print_candidate(n: int, c: Candidate, full: bool) -> None:
    rerank = f"{c.rerank_score:.3f}" if c.rerank_score is not None else "  -  "
    vec = str(c.vec_rank) if c.vec_rank else "-"
    kw = str(c.kw_rank) if c.kw_rank else "-"
    print(f"\n{n:>2}. rerank {rerank}  rrf {c.rrf:.4f}  vec {vec:>2}  kw {kw:>2}   [chunk {c.chunk_id}]")
    print(f"    {c.title} | {c.court} | {c.year or 'n.d.'} | {c.section_type} | {_paras(c)}")
    body = c.text if full else c.text[:300] + ("..." if len(c.text) > 300 else "")
    print(textwrap.indent(textwrap.fill(body, width=110), "    "))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m retrieval", description=__doc__.splitlines()[0])
    parser.add_argument("question")
    parser.add_argument("--court", action="append", default=[], help="exact court name; repeat for several")
    parser.add_argument("--year-from", type=int)
    parser.add_argument("--year-to", type=int)
    parser.add_argument("--area", action="append", default=[], help="area of law, e.g. tenancy_rent; repeatable")
    parser.add_argument("--no-rerank", action="store_true", help="skip the cross-encoder")
    parser.add_argument("--llm", action="store_true", help="rewrite the question with the LLM before searching")
    parser.add_argument("--all", action="store_true", help="print every candidate, not just the diverse top N")
    parser.add_argument("--full", action="store_true", help="print full chunk text")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)

    # Load the models first so the timings below match a running API (models stay loaded there).
    started = time.perf_counter()
    get_embedder()
    if not args.no_rerank:
        get_reranker()
    print(f"(models loaded in {time.perf_counter() - started:.1f}s; not counted below)")

    filters = Filters(courts=args.court, year_from=args.year_from, year_to=args.year_to, areas=args.area)
    plan = None
    if args.llm:
        started = time.perf_counter()
        plan, how = make_plan(args.question)
        print(f"Plan by {how} in {time.perf_counter() - started:.1f}s:")
        print(f"  issues:   {plan.legal_issues}")
        print(f"  acts:     {plan.relevant_acts}")
        print(f"  areas:    {plan.area_of_law}")
        print(f"  semantic: {plan.semantic_query}")
        print(f"  keywords: {plan.keyword_query}")
    result = retrieve(args.question, filters, plan=plan, use_reranker=not args.no_rerank)

    in_vec = sum(1 for c in result.candidates if c.vec_rank)
    in_kw = sum(1 for c in result.candidates if c.kw_rank)
    timing = ", ".join(f"{stage} {ms} ms" for stage, ms in result.timing_ms.items())
    print(f"Question: {result.plan.standalone_question}")
    print(f"Filters:  {'none' if filters.is_empty() else filters}")
    print(f"Candidates: {len(result.candidates)} (from vector search {in_vec}, keyword search {in_kw})   {timing}")

    shown = result.candidates if args.all else result.top
    label = "All candidates" if args.all else (
        f"Top {len(result.top)} (max {settings.max_chunks_per_case} per case)"
    )
    print(f"\n{label}, {'reranked' if not args.no_rerank else 'RRF order'}:")
    for n, c in enumerate(shown, start=1):
        _print_candidate(n, c, args.full)

    if not args.no_rerank:
        best = result.candidates[0].rerank_score if result.candidates else 0.0
        verdict = "LOW CONFIDENCE (milestone 4 will answer with the fallback)" if result.low_confidence else "ok"
        print(f"\nBest rerank score {best:.3f} vs threshold {settings.low_confidence_threshold:.2f}: {verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

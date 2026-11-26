"""Run the golden question set and print the metrics (ARCHITECTURE §11, D-040).

    python -m eval.run                          # full: retrieval + answers + citation judge
    python -m eval.run --mode retrieval         # retrieval only: no answer or judge calls (~5 min)
    python -m eval.run --limit 5                # first 5 questions only
    python -m eval.run --ids q003,q017          # just these
    python -m eval.run --show <run id>          # print a saved run again

Every run is saved to `eval_runs` (config, metrics, one row per question) and
compared with the previous run of the same mode, so you can see what a change did.
Full runs also write ~10% of the judged (claim, paragraph) pairs to
data/eval/spotcheck_<run>.csv for you to check by hand.

What is measured (on questions marked expect_answerable unless noted):
  retrieval   recall@5/10/40 and MRR over the expected judgments, before and after rerank;
              hit@10 = the judgment a drafted question came from is in the top 10
  gate        answered vs low_confidence; on the expect_answerable=false questions,
              "fallback accuracy" = share that correctly got no answer
  citations   pre-verify: citations the LLM made that the verifier removed (informational);
              post-verify: shown sources whose quote is NOT in the paragraph (must be 0)
  judge       share of (claim, paragraph) pairs rated supported / partial / unsupported
  latency     p50/p95 per stage and total
  threshold   for each candidate LOW_CONFIDENCE_THRESHOLD: answerable kept vs unanswerable caught
"""

import argparse
import csv
import json
import logging
import random
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import settings
from core.db import SessionLocal
from core.llm import LLMError
from core.models import Document, EvalRun, Paragraph
from eval import metrics as m
from eval.judge import collect_pairs, judge_pairs
from generation.answer import run_pipeline
from generation.verify import quote_matches
from retrieval.hybrid import Filters
from retrieval.retrieve import retrieve
from retrieval.understand import basic_plan, make_plan

log = logging.getLogger(__name__)
GOLDEN_PATH = Path(__file__).parent / "golden.jsonl"
THRESHOLDS = [0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6]
SPOTCHECK_SHARE = 0.10

# One evaluation at a time: it competes with /query for the CPU and the LLM quota.
running_lock = threading.Lock()


def load_golden(path: Path | None = None) -> list[dict]:
    path = path or GOLDEN_PATH  # looked up at call time, so tests can point it elsewhere
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def config_snapshot(mode: str, plan: str, questions: int, golden: Path) -> dict:
    """The settings that affect results, saved with the run so runs can be compared fairly."""
    keys = ["embedding_model", "reranker_model", "rerank_candidates", "rerank_top_n", "max_chunks_per_case",
            "rrf_k", "retrieval_top_k", "keyword_max_df_share", "keyword_max_terms", "low_confidence_threshold",
            "llm_provider", "llm_query_model", "llm_answer_model", "llm_judge_model", "llm_answer_thinking"]
    return {"mode": mode, "plan": plan, "questions": questions, "golden": golden.name,
            **{k: getattr(settings, k) for k in keys}}


# ------------------------------------------------------------------ one question


def _post_verify_failures(session: Session, sources: list[dict]) -> int:
    """Independent re-check of what the user sees: each shown quote must be in its paragraph."""
    failures = 0
    for s in sources:
        text = session.scalar(
            select(Paragraph.text).where(Paragraph.document_id == s["document_id"], Paragraph.seq == s["para_seq"])
        )
        if not text or not quote_matches(s["quote"], text):
            failures += 1
    return failures


def evaluate_question(session: Session, q: dict, mode: str, plan_mode: str, doc_keys: dict[int, str]) -> dict:
    expected = q.get("expected_doc_keys", [])
    rec = {k: q.get(k) for k in ("id", "question", "origin", "area", "court_kind", "expect_answerable")}
    rec["expected"] = expected
    filters = Filters(**q.get("filters", {}))
    started = time.perf_counter()

    if mode == "full":
        given = basic_plan(q["question"]) if plan_mode == "basic" else None
        run = run_pipeline(session, q["question"], filters, plan=given)
        retrieval, timing = run.retrieval, run.timing
        rec.update(status=run.status, models=run.models, verifier=run.stats,
                   dropped_reasons=dict(Counter(d.get("reason", "")[:60] for d in run.dropped)))
        if run.answer:
            rec["sources"] = len(run.sources)
            rec["post_verify_failures"] = _post_verify_failures(session, run.sources)
            pairs = collect_pairs(session, run.answer, run.sources)
            try:
                verdicts, judge_model = judge_pairs(pairs)
                rec["judge_model"] = judge_model
                rec["pairs"] = [{"section": p.section, "claim": p.claim, "case": p.case_title,
                                 "paragraph": p.paragraph[:1500],
                                 "verdict": verdicts[p.pair_id].verdict if p.pair_id in verdicts else "missing",
                                 "reason": verdicts[p.pair_id].reason if p.pair_id in verdicts else ""}
                                for p in pairs]
            except LLMError as exc:
                rec["judge_error"] = str(exc)[:200]
    else:
        t = time.perf_counter()
        plan, how = make_plan(q["question"]) if plan_mode == "llm" else (basic_plan(q["question"]), "basic")
        understand_ms = round((time.perf_counter() - t) * 1000)
        retrieval = retrieve(q["question"], filters, plan=plan, session=session)
        timing = {"understand": understand_ms, **retrieval.timing_ms,
                  "total": round((time.perf_counter() - started) * 1000)}
        rec.update(status="low_confidence" if retrieval.low_confidence else "would_answer", models={"query": how})

    after = m.unique_in_order(doc_keys[c.document_id] for c in retrieval.candidates)
    before = m.unique_in_order(doc_keys[c.document_id] for c in sorted(retrieval.candidates, key=lambda c: -c.rrf))
    rec["best_score"] = round(retrieval.candidates[0].rerank_score or 0.0, 4) if retrieval.candidates else 0.0
    rec["top_docs"] = after[:10]
    if expected:
        rec["before_rerank"] = m.retrieval_scores(before, expected, q.get("source_doc_key"))
        rec["after_rerank"] = m.retrieval_scores(after, expected, q.get("source_doc_key"))
    rec["timing_ms"] = timing
    return rec


# ------------------------------------------------------------------ whole run


def _retrieval_block(recs: list[dict]) -> dict:
    scored = [r for r in recs if "after_rerank" in r]
    return {"n": len(scored),
            "before_rerank": m.average_scores([r["before_rerank"] for r in scored]),
            "after_rerank": m.average_scores([r["after_rerank"] for r in scored])}


def summarise(recs: list[dict], mode: str) -> dict:
    ok = [r for r in recs if "error" not in r]
    answerable = [r for r in ok if r["expect_answerable"]]
    unanswerable = [r for r in ok if not r["expect_answerable"]]
    gave_answer = {"answered", "would_answer"}

    out: dict = {
        "questions": len(recs),
        "errors": len(recs) - len(ok),
        "retrieval": _retrieval_block(answerable),
        "slices": {name: _retrieval_block([r for r in answerable if r.get(field) == value])
                   for name, field, value in [("High Court", "court_kind", "hc"), ("Supreme Court", "court_kind", "sc"),
                                              ("drafted", "origin", "drafted"), ("manual", "origin", "manual")]},
        "gate": {
            "status_counts": dict(Counter(r["status"] for r in ok)),
            "answer_rate_answerable": m.mean([float(r["status"] in gave_answer) for r in answerable]),
            "fallback_accuracy": m.mean([float(r["status"] not in gave_answer) for r in unanswerable]),
            "unanswerable_questions": len(unanswerable),
        },
        "latency_ms": m.latency_summary([r["timing_ms"] for r in ok]),
        "threshold_sweep": m.threshold_sweep([(r["best_score"], bool(r["expect_answerable"])) for r in ok], THRESHOLDS),
    }
    if mode == "full":
        verifier = [r.get("verifier") or {} for r in ok]
        out["citations"] = {
            "pre_verify_total": sum(v.get("citations_total", 0) for v in verifier),
            "pre_verify_removed": sum(v.get("citations_total", 0) - v.get("citations_kept", 0) for v in verifier),
            "paragraph_numbers_corrected": sum(v.get("paras_corrected", 0) for v in verifier),
            "sources_shown": sum(r.get("sources", 0) for r in ok),
            "post_verify_hallucinated": sum(r.get("post_verify_failures", 0) for r in ok),
        }
        out["faithfulness"] = m.faithfulness_summary(
            [p["verdict"] for r in ok for p in r.get("pairs", []) if p["verdict"] != "missing"])
        out["faithfulness"]["judge_errors"] = sum("judge_error" in r for r in ok)
    return out


def _write_spotcheck(run_id: uuid.UUID, recs: list[dict]) -> Path | None:
    pairs = [{"question_id": r["id"], **p} for r in recs for p in r.get("pairs", [])]
    if not pairs:
        return None
    sample = random.Random(str(run_id)).sample(pairs, max(5, min(len(pairs), round(len(pairs) * SPOTCHECK_SHARE))))
    folder = Path(settings.eval_output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"spotcheck_{str(run_id)[:8]}.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["question_id", "section", "case", "claim", "paragraph", "verdict",
                                               "reason", "your_verdict"])
        writer.writeheader()
        for p in sample:
            writer.writerow({k: p.get(k, "") for k in writer.fieldnames})
    return path


def run_eval(mode: str = "full", plan_mode: str = "llm", limit: int | None = None, ids: list[str] | None = None,
             pause_seconds: float = 1.0, golden: Path | None = None, run_id: uuid.UUID | None = None,
             verbose: bool = True) -> uuid.UUID:
    """Evaluate, saving progress after every question. Returns the eval_runs id."""
    golden = golden or GOLDEN_PATH
    questions = load_golden(golden)
    if ids:
        questions = [q for q in questions if q["id"] in ids]
    questions = questions[:limit] if limit else questions

    with running_lock, SessionLocal() as session:
        if run_id is None:
            row = EvalRun(config=config_snapshot(mode, plan_mode, len(questions), golden), per_question=[],
                          status="running")
            session.add(row)
            session.commit()
        else:
            row = session.get(EvalRun, run_id)
        doc_keys = dict(session.execute(select(Document.id, Document.doc_key)).all())
        recs: list[dict] = []
        try:
            for i, q in enumerate(questions, start=1):
                try:
                    rec = evaluate_question(session, q, mode, plan_mode, doc_keys)
                except LLMError as exc:  # every model busy: record it and keep going
                    session.rollback()
                    rec = {"id": q["id"], "question": q["question"], "error": str(exc)[:300],
                           "expect_answerable": q.get("expect_answerable")}
                session.rollback()  # the pipeline only reads; make sure nothing is left open
                recs.append(rec)
                row.per_question = list(recs)  # new list so the JSONB change is saved
                session.commit()
                if verbose:
                    _print_progress(i, len(questions), rec)
                if pause_seconds and mode == "full" and i < len(questions):
                    time.sleep(pause_seconds)
            row.metrics = summarise(recs, mode)
            if mode == "full":
                path = _write_spotcheck(row.id, recs)
                row.metrics["spotcheck_csv"] = str(path) if path else None
            row.status = "done"
        except Exception as exc:  # noqa: BLE001  (saved on the row, then re-raised for the CLI)
            session.rollback()
            row.status, row.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
            raise
        finally:
            row.finished_at = datetime.now(timezone.utc)
            session.commit()
        return row.id


def fail_interrupted_runs() -> int:
    """At API start-up: runs still 'running' were cut off by a restart."""
    with SessionLocal() as session:
        rows = session.scalars(select(EvalRun).where(EvalRun.status == "running")).all()
        for r in rows:
            r.status, r.error = "failed", "The API restarted during this run."
        session.commit()
        return len(rows)


# ------------------------------------------------------------------ printing


def _print_progress(i: int, total: int, rec: dict) -> None:
    if "error" in rec:
        print(f"[{i}/{total}] {rec['id']} ERROR {rec['error'][:90]}", flush=True)
        return
    after = rec.get("after_rerank", {})
    judged = Counter(p["verdict"] for p in rec.get("pairs", []))
    print(f"[{i}/{total}] {rec['id']} {rec['status']:14s} best {rec['best_score']:.2f}"
          + (f"  MRR {after['mrr']:.2f} R@10 {after['recall@10']:.2f}" if after else "  (no expected docs)")
          + (f"  judge {dict(judged)}" if judged else "")
          + f"  {rec['timing_ms'].get('total', 0) / 1000:.1f}s", flush=True)


def _fmt(v) -> str:
    return "-" if v is None else f"{v:.3f}" if isinstance(v, float) else str(v)


def _delta(new, old) -> str:
    if not isinstance(new, (int, float)) or not isinstance(old, (int, float)):
        return ""
    d = new - old
    return "" if abs(d) < 1e-9 else f" ({'+' if d > 0 else ''}{d:.3f})"


def print_report(run: EvalRun, previous: EvalRun | None = None) -> None:
    mt, cfg = run.metrics or {}, run.config or {}
    old = (previous.metrics or {}) if previous else {}
    print(f"\n=== Eval run {run.id}  ({cfg.get('mode')}, {mt.get('questions')} questions, {mt.get('errors', 0)} errors) ===")
    if previous:
        print(f"    (changes) are versus run {str(previous.id)[:8]} from {previous.created_at:%Y-%m-%d %H:%M}")

    r, ro = mt.get("retrieval", {}), old.get("retrieval", {})
    print(f"\nRetrieval, case level ({r.get('n')} answerable questions)")
    print(f"  {'':14s}" + "".join(f"{k:>18s}" for k in ("recall@5", "recall@10", "recall@40", "mrr", "hit@10")))
    for stage in ("before_rerank", "after_rerank"):
        vals, olds = r.get(stage, {}), ro.get(stage, {})
        print(f"  {stage:14s}" + "".join(f"{_fmt(vals.get(k)) + _delta(vals.get(k), olds.get(k)):>18s}"
                                          for k in ("recall@5", "recall@10", "recall@40", "mrr", "hit@10")))
    for name, block in mt.get("slices", {}).items():
        if block.get("n"):
            a = block["after_rerank"]
            print(f"  {name:14s} n={block['n']:<3d} recall@10 {_fmt(a.get('recall@10'))}  mrr {_fmt(a.get('mrr'))}")

    g, go = mt.get("gate", {}), old.get("gate", {})
    print(f"\nConfidence gate (threshold {cfg.get('low_confidence_threshold')})")
    print(f"  statuses: {g.get('status_counts')}")
    print(f"  answerable questions answered: {_fmt(g.get('answer_rate_answerable'))}"
          f"{_delta(g.get('answer_rate_answerable'), go.get('answer_rate_answerable'))}")
    print(f"  fallback accuracy ({g.get('unanswerable_questions')} unanswerable): {_fmt(g.get('fallback_accuracy'))}"
          f"{_delta(g.get('fallback_accuracy'), go.get('fallback_accuracy'))}")

    if "citations" in mt:
        c, f = mt["citations"], mt["faithfulness"]
        print("\nCitations")
        print(f"  pre-verify: {c['pre_verify_removed']} of {c['pre_verify_total']} removed by the verifier "
              f"({c['paragraph_numbers_corrected']} paragraph numbers corrected)")
        print(f"  post-verify hallucinated: {c['post_verify_hallucinated']} of {c['sources_shown']} shown sources (must be 0)")
        if f.get("pairs"):
            fo = old.get("faithfulness", {})
            print(f"  judge ({f['pairs']} claim-paragraph pairs): supported {f['supported']}, partial {f['partial']}, "
                  f"unsupported {f['unsupported']}  -> supported {_fmt(f['supported_rate'])}"
                  f"{_delta(f['supported_rate'], fo.get('supported_rate'))}, "
                  f"supported or partial {_fmt(f['supported_or_partial_rate'])}")
        if mt.get("spotcheck_csv"):
            print(f"  spot-check sample for you: {mt['spotcheck_csv']}")

    print("\nLatency (ms)          p50      p95")
    for stage, v in mt.get("latency_ms", {}).items():
        print(f"  {stage:16s} {_fmt(v['p50']):>8s} {_fmt(v['p95']):>8s}")

    print("\nThreshold sweep (best rerank score only): kept = answerable passing, caught = unanswerable stopped")
    for row in mt.get("threshold_sweep", []):
        print(f"  {row['threshold']:.2f}   kept {_fmt(row['kept'])}   caught {_fmt(row['caught'])}")


def previous_run(session: Session, run: EvalRun) -> EvalRun | None:
    rows = session.scalars(
        select(EvalRun).where(EvalRun.status == "done", EvalRun.created_at < run.created_at)
        .order_by(EvalRun.created_at.desc())
    ).all()
    return next((r for r in rows if (r.config or {}).get("mode") == (run.config or {}).get("mode")), None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eval.run", description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=["full", "retrieval"], default="full")
    parser.add_argument("--plan", choices=["llm", "basic"], default="llm",
                        help="retrieval mode only: LLM query understanding or the question as typed")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--ids", help="comma-separated question ids")
    parser.add_argument("--pause", type=float, default=1.0, help="seconds between questions (full mode)")
    parser.add_argument("--golden", type=Path, default=GOLDEN_PATH)
    parser.add_argument("--show", help="print a saved run instead of running")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    if args.show:
        run_id = uuid.UUID(args.show)
    else:
        from core.embeddings import get_embedder
        from retrieval.rerank import get_reranker

        get_embedder(), get_reranker()  # load before timing anything
        run_id = run_eval(args.mode, args.plan, args.limit, args.ids.split(",") if args.ids else None, args.pause,
                          args.golden)
    with SessionLocal() as session:
        run = session.get(EvalRun, run_id)
        print_report(run, previous_run(session, run))
    return 0


if __name__ == "__main__":
    sys.exit(main())

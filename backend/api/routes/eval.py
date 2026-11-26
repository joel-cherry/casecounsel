"""Evaluation from /admin: start a run, follow its progress, read its metrics.

    POST /eval/run          {"mode": "retrieval" | "full", "limit": null}  -> {eval_run_id, status}
    GET  /eval/runs         recent runs with headline numbers and progress
    GET  /eval/runs/{id}    one run: config, metrics and per-question results

The run itself is eval/run.py (the same as `python -m eval.run`), started in a
background thread because a full run takes 20-40 minutes on the free Gemini tier.
"""

import threading
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import require_admin
from core.db import get_session
from core.models import EvalRun
from eval import run as eval_run

router = APIRouter(prefix="/eval", tags=["admin"], dependencies=[Depends(require_admin)])


class EvalRequest(BaseModel):
    mode: Literal["retrieval", "full"] = Field(
        default="retrieval", description="retrieval: search quality only (no answer calls); full: answers + judge too")
    limit: int | None = Field(default=None, ge=1, description="only the first N questions")


class RunSummary(BaseModel):
    id: uuid.UUID
    status: str
    mode: str | None
    plan: str | None  # llm | basic: how questions were turned into searches
    questions: int | None
    done: int  # questions finished so far
    created_at: datetime
    finished_at: datetime | None
    error: str | None
    headline: dict  # a few key numbers for the runs table


class RunDetail(RunSummary):
    config: dict | None
    metrics: dict | None
    per_question: list[dict]


def _headline(metrics: dict | None) -> dict:
    if not metrics:
        return {}
    after = metrics.get("retrieval", {}).get("after_rerank", {})
    return {
        "recall@10": after.get("recall@10"),
        "mrr": after.get("mrr"),
        "answer_rate": metrics.get("gate", {}).get("answer_rate_answerable"),
        "fallback_accuracy": metrics.get("gate", {}).get("fallback_accuracy"),
        "supported_rate": metrics.get("faithfulness", {}).get("supported_rate"),
        "hallucinated": metrics.get("citations", {}).get("post_verify_hallucinated"),
        "p95_ms": metrics.get("latency_ms", {}).get("total", {}).get("p95"),
    }


def _summary(row: EvalRun) -> dict:
    cfg = row.config or {}
    return {"id": row.id, "status": row.status, "mode": cfg.get("mode"), "plan": cfg.get("plan"), "questions": cfg.get("questions"),
            "done": len(row.per_question or []), "created_at": row.created_at, "finished_at": row.finished_at,
            "error": row.error, "headline": _headline(row.metrics)}


def _run_in_background(run_id: uuid.UUID, mode: str, limit: int | None) -> None:
    try:
        eval_run.run_eval(mode=mode, limit=limit, run_id=run_id, verbose=False)
    except Exception:  # noqa: BLE001  (run_eval already saved the error on the row)
        eval_run.log.exception("Eval run %s failed", run_id)


@router.post("/run", status_code=202)
def start_run(body: EvalRequest, session: Session = Depends(get_session)) -> dict:
    if eval_run.running_lock.locked():
        raise HTTPException(status_code=409, detail="An evaluation is already running. Wait for it to finish.")
    if not eval_run.GOLDEN_PATH.exists():
        raise HTTPException(status_code=400, detail="eval/golden.jsonl not found. Build it with `python -m eval.draft`.")
    total = len(eval_run.load_golden())
    questions = min(total, body.limit) if body.limit else total
    row = EvalRun(config=eval_run.config_snapshot(body.mode, "llm", questions, eval_run.GOLDEN_PATH),
                  per_question=[], status="running")
    session.add(row)
    session.commit()
    threading.Thread(target=_run_in_background, args=(row.id, body.mode, body.limit), name="eval", daemon=True).start()
    return {"eval_run_id": row.id, "status": "running", "questions": questions}


@router.get("/runs")
def list_runs(limit: int = 20, session: Session = Depends(get_session)) -> list[RunSummary]:
    rows = session.scalars(select(EvalRun).order_by(EvalRun.created_at.desc()).limit(min(limit, 100))).all()
    return [RunSummary(**_summary(r)) for r in rows]


@router.get("/runs/{run_id}")
def get_run(run_id: uuid.UUID, pairs: bool = False, session: Session = Depends(get_session)) -> RunDetail:
    """`pairs=true` includes every judged claim and paragraph (large)."""
    row = session.get(EvalRun, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Eval run not found.")
    per_question = row.per_question or []
    if not pairs:
        per_question = [{k: v for k, v in q.items() if k != "pairs"} | {"judged": len(q.get("pairs", []))}
                        for q in per_question]
    return RunDetail(**_summary(row), config=row.config, metrics=row.metrics, per_question=per_question)

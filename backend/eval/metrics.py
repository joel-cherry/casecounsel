"""Scoring functions for the evaluation. Pure Python, no database or LLM, so they're easy to test.

Retrieval is scored at the *case* level: a ranking is the list of distinct judgments
(doc_keys) in the order their best chunk appeared.

    recall@k   share of the expected judgments found in the top k
    MRR        1 / rank of the first expected judgment (0 if none in the list)
    hit@k      was the judgment the question was drafted from in the top k?
"""

import math
from collections.abc import Iterable

K_VALUES = (5, 10, 40)


def unique_in_order(keys: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def recall_at_k(ranked: list[str], expected: list[str], k: int) -> float:
    if not expected:
        return 0.0
    return len(set(ranked[:k]) & set(expected)) / len(set(expected))


def reciprocal_rank(ranked: list[str], expected: list[str]) -> float:
    for i, key in enumerate(ranked, start=1):
        if key in expected:
            return 1.0 / i
    return 0.0


def retrieval_scores(ranked: list[str], expected: list[str], source: str | None) -> dict:
    scores = {f"recall@{k}": recall_at_k(ranked, expected, k) for k in K_VALUES}
    scores["mrr"] = reciprocal_rank(ranked, expected)
    if source:
        scores["hit@10"] = float(source in ranked[:10])
    return scores


def mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile: the smallest value with at least p% of values at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def average_scores(rows: list[dict]) -> dict:
    """Average every key across rows (rows without a key are skipped for that key)."""
    keys = unique_in_order(k for r in rows for k in r)
    return {k: mean([r[k] for r in rows if k in r]) for k in keys}


def threshold_sweep(best_scores: list[tuple[float, bool]], thresholds: Iterable[float]) -> list[dict]:
    """How a LOW_CONFIDENCE_THRESHOLD would split questions, using the best rerank score alone.

    best_scores: (best rerank score, expect_answerable) per question.
    kept     = share of answerable questions that would pass the gate (want high)
    caught   = share of unanswerable questions that would be stopped (want high)
    """
    answerable = [s for s, a in best_scores if a]
    unanswerable = [s for s, a in best_scores if not a]
    rows = []
    for t in thresholds:
        rows.append({
            "threshold": round(t, 2),
            "kept": mean([float(s >= t) for s in answerable]),
            "caught": mean([float(s < t) for s in unanswerable]),
        })
    return rows


def faithfulness_summary(verdicts: list[str]) -> dict:
    n = len(verdicts)
    if not n:
        return {"pairs": 0}
    count = {v: verdicts.count(v) for v in ("supported", "partial", "unsupported")}
    return {
        "pairs": n,
        **count,
        "supported_rate": round(count["supported"] / n, 3),
        "supported_or_partial_rate": round((count["supported"] + count["partial"]) / n, 3),
    }


def latency_summary(timings: list[dict]) -> dict:
    stages = unique_in_order(k for t in timings for k in t)
    return {
        stage: {"p50": percentile([t[stage] for t in timings if stage in t], 50),
                "p95": percentile([t[stage] for t in timings if stage in t], 95)}
        for stage in stages
    }

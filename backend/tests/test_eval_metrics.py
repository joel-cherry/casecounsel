"""Evaluation scoring: recall, MRR, percentiles, threshold sweep, leak check, judge pair collection."""

from eval import metrics as m
from eval.draft import copied_phrase
from eval.run import summarise


def test_recall_and_mrr_are_case_level():
    ranked = m.unique_in_order(["a", "a", "b", "c", "b", "d"])  # chunks -> judgments
    assert ranked == ["a", "b", "c", "d"]
    assert m.recall_at_k(ranked, ["b", "x"], 1) == 0.0
    assert m.recall_at_k(ranked, ["b", "x"], 2) == 0.5
    assert m.reciprocal_rank(ranked, ["c", "d"]) == 1 / 3
    assert m.reciprocal_rank(ranked, ["x"]) == 0.0
    assert m.recall_at_k(ranked, [], 5) == 0.0


def test_retrieval_scores_include_source_hit():
    scores = m.retrieval_scores(["a", "b"], ["b"], source="b")
    assert scores["hit@10"] == 1.0 and scores["recall@5"] == 1.0 and scores["mrr"] == 0.5


def test_percentile_nearest_rank():
    values = [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000]
    assert m.percentile(values, 50) == 500
    assert m.percentile(values, 95) == 1000
    assert m.percentile([], 50) is None


def test_threshold_sweep():
    rows = m.threshold_sweep([(0.9, True), (0.2, True), (0.1, False), (0.5, False)], [0.15, 0.3])
    assert rows[0] == {"threshold": 0.15, "kept": 1.0, "caught": 0.5}
    assert rows[1] == {"threshold": 0.3, "kept": 0.5, "caught": 0.5}


def test_faithfulness_summary():
    s = m.faithfulness_summary(["supported", "supported", "partial", "unsupported"])
    assert s["supported_rate"] == 0.5 and s["supported_or_partial_rate"] == 0.75
    assert m.faithfulness_summary([]) == {"pairs": 0}


def test_copied_phrase_detects_five_word_overlap():
    judgment = "The landlord forcibly dispossessed the tenant without due process of law."
    assert copied_phrase("He dispossessed the tenant without due process, can he?", judgment) == "dispossessed the tenant without due"
    assert copied_phrase("My landlord threw me out without going to court.", judgment) is None


def test_summarise_gate_and_slices():
    recs = [
        {"id": "q1", "status": "answered", "expect_answerable": True, "court_kind": "hc", "origin": "drafted",
         "best_score": 0.8, "timing_ms": {"total": 1000},
         "after_rerank": {"recall@10": 1.0, "mrr": 1.0}, "before_rerank": {"recall@10": 0.0, "mrr": 0.0}},
        {"id": "q2", "status": "low_confidence", "expect_answerable": True, "court_kind": "sc", "origin": "drafted",
         "best_score": 0.1, "timing_ms": {"total": 3000},
         "after_rerank": {"recall@10": 0.0, "mrr": 0.0}, "before_rerank": {"recall@10": 1.0, "mrr": 0.5}},
        {"id": "q3", "status": "low_confidence", "expect_answerable": False, "origin": "manual",
         "best_score": 0.05, "timing_ms": {"total": 2000}},
        {"id": "q4", "error": "busy", "expect_answerable": True},
    ]
    out = summarise(recs, mode="retrieval")
    assert out["errors"] == 1 and out["questions"] == 4
    assert out["retrieval"]["n"] == 2
    assert out["retrieval"]["after_rerank"]["recall@10"] == 0.5
    assert out["gate"]["answer_rate_answerable"] == 0.5
    assert out["gate"]["fallback_accuracy"] == 1.0
    assert out["slices"]["Supreme Court"]["n"] == 1
    assert out["latency_ms"]["total"]["p50"] == 2000

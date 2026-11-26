"""Rerank: score (query, chunk) pairs with a cross-encoder, then keep a diverse top N.

The vector search compares a query vector with chunk vectors computed
separately. A cross-encoder reads the query and the chunk *together*, so it
judges relevance much better, but it's too slow to run on every chunk. So we
run it only on the ~40 fused candidates.

Default model: cross-encoder/ms-marco-MiniLM-L-6-v2 (~2 s for 40 chunks on a
laptop CPU). bge-reranker-base took ~15 s (D-032). Scores go through a sigmoid,
so they're 0..1 for any model and LOW_CONFIDENCE_THRESHOLD means the same thing.
"""

import logging
import re
from functools import lru_cache

from core.config import settings
from retrieval.hybrid import Candidate

log = logging.getLogger(__name__)

MARKER_RE = re.compile(r"\[(?:¶[^\]]*|P\d+)\]\s*")  # our [¶12] / [P7] markers mean nothing to the model


class Reranker:
    def __init__(self, model_name: str, max_length: int):
        import torch
        from sentence_transformers import CrossEncoder  # heavy import, so done lazily

        if settings.embedding_threads > 0:
            torch.set_num_threads(settings.embedding_threads)
        log.info("Loading reranker %s (first run downloads it)...", model_name)
        self.model = CrossEncoder(model_name, device="cpu", max_length=max_length, activation_fn=torch.nn.Sigmoid())
        self.model_name = model_name

    def score(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        pairs = [(query, MARKER_RE.sub("", t)) for t in texts]
        return [float(s) for s in self.model.predict(pairs, batch_size=16, show_progress_bar=False)]


@lru_cache(maxsize=1)
def get_reranker() -> Reranker:
    return Reranker(settings.reranker_model, settings.reranker_max_length)


def rerank(query: str, candidates: list[Candidate]) -> list[Candidate]:
    """Set `rerank_score` on each candidate; return them best first."""
    scores = get_reranker().score(query, [c.text for c in candidates])
    for candidate, score in zip(candidates, scores, strict=True):
        candidate.rerank_score = score
    return sorted(candidates, key=lambda c: c.rerank_score, reverse=True)


def pick_diverse(ranked: list[Candidate], top_n: int, max_per_case: int) -> list[Candidate]:
    """Walk down the ranking, keeping at most `max_per_case` chunks per judgment.

    Stops at `top_n` chunks, so one long judgment can't fill every slot.
    """
    picked: list[Candidate] = []
    per_case: dict[int, int] = {}
    for candidate in ranked:
        if per_case.get(candidate.document_id, 0) >= max_per_case:
            continue
        picked.append(candidate)
        per_case[candidate.document_id] = per_case.get(candidate.document_id, 0) + 1
        if len(picked) == top_n:
            break
    return picked

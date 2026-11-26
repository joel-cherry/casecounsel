"""Hybrid search: vector similarity + keyword search, merged with Reciprocal Rank Fusion.

One SQL query (docs/ARCHITECTURE.md §6.2):

1. `vec`: the 40 chunks whose embeddings are closest to the query vector.
2. `kw`:  the 40 chunks that best match the query words (Postgres full-text search).
3. Each chunk gets an RRF score: sum over the two lists of 1 / (RRF_K + rank).
   A chunk ranked well by *both* searches beats one ranked first by only one.

The user's filters (court, years, area of law) are applied inside both
searches, so filtering never empties the result after the fact. Noise chunks
(D-031) are never returned.
"""

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from core.config import settings


@dataclass
class Filters:
    """Filters the *user* chose. Empty lists / None mean "no filter"."""

    courts: list[str] = field(default_factory=list)
    year_from: int | None = None
    year_to: int | None = None
    areas: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (self.courts or self.year_from or self.year_to or self.areas)


@dataclass
class Candidate:
    """One retrieved chunk, with everything needed to show or cite it."""

    chunk_id: int
    document_id: int
    title: str | None
    court: str | None
    decision_date: date | None
    citations: list[str] | None
    section_type: str
    para_seq_start: int
    para_seq_end: int
    text: str
    vec_rank: int | None  # 1 = closest vector; None = not in the vector top-k
    kw_rank: int | None  # 1 = best keyword match; None = not in the keyword top-k
    similarity: float | None  # cosine similarity (1 = identical direction)
    rrf: float
    rerank_score: float | None = None  # filled in by rerank.py

    @property
    def year(self) -> int | None:
        return self.decision_date.year if self.decision_date else None


def filter_sql(filters: Filters) -> tuple[str, dict]:
    """WHERE conditions on `documents d`, plus their bound parameters."""
    conditions, params = ["TRUE"], {}
    if filters.courts:
        conditions.append("d.court = ANY(:courts)")
        params["courts"] = filters.courts
    if filters.year_from:
        conditions.append("d.decision_date >= make_date(:year_from, 1, 1)")
        params["year_from"] = filters.year_from
    if filters.year_to:
        conditions.append("d.decision_date < make_date(:year_to + 1, 1, 1)")
        params["year_to"] = filters.year_to
    if filters.areas:
        conditions.append("d.area_of_law && CAST(:areas AS text[])")  # && = "has any of"
        params["areas"] = filters.areas
    return " AND ".join(conditions), params


# Stemmed words of the query, with how many searchable chunks contain each one.
TERMS_SQL = """
SELECT t.word, coalesce(s.ndoc, 0) AS ndoc
FROM unnest(tsvector_to_array(to_tsvector('english', :kw))) AS t(word)
LEFT JOIN lexeme_stats s ON s.word = t.word
"""
SEARCHABLE_CHUNKS_SQL = "SELECT count(*) FROM chunks WHERE noise IS NULL"


def choose_keywords(word_counts: dict[str, int], total_chunks: int, max_share: float, max_terms: int) -> list[str]:
    """Pick the query words worth searching for (D-034).

    Postgres's ranking has no IDF: a chunk that says "section" ten times beats
    one that says "maintenance" once. So we drop words found in more than
    `max_share` of all chunks, and words found nowhere, and keep the rarest
    `max_terms`. If every word is common, the two rarest are kept anyway.
    """
    present = sorted((n, w) for w, n in word_counts.items() if n > 0)
    rare = [w for n, w in present if n <= max_share * total_chunks]
    return rare[:max_terms] if rare else [w for _, w in present[:2]]


def keyword_terms(session: Session, keyword_query: str) -> list[str]:
    word_counts = {row.word: row.ndoc for row in session.execute(text(TERMS_SQL), {"kw": keyword_query})}
    total = session.execute(text(SEARCHABLE_CHUNKS_SQL)).scalar() or 1
    return choose_keywords(word_counts, total, settings.keyword_max_df_share, settings.keyword_max_terms)


# The keyword search ORs the chosen words together. AND would need *every* word
# of a plain-English question in one chunk, which rarely happens. The words are
# already stemmed, so they're cast straight to a tsquery ('landlord' | 'evict').
# ts_rank_cd then ranks chunks with more of the words, closer together, higher.
HYBRID_SQL = """
WITH filtered AS (
  SELECT d.id FROM documents d WHERE {where}
),
q AS (
  SELECT CAST(coalesce(string_agg(quote_literal(t), ' | '), '') AS tsquery) AS query
  FROM unnest(CAST(:terms AS text[])) AS t
),
vec AS (
  SELECT id, dist, row_number() OVER (ORDER BY dist) AS rnk
  FROM (
    SELECT c.id, c.embedding <=> CAST(:qvec AS vector) AS dist
    FROM chunks c
    WHERE c.noise IS NULL AND c.embedding IS NOT NULL
      AND c.document_id IN (SELECT id FROM filtered)
    ORDER BY dist
    LIMIT :top_k
  ) v
),
kw AS (
  SELECT id, score, row_number() OVER (ORDER BY score DESC, id) AS rnk
  FROM (
    SELECT c.id, ts_rank_cd(c.tsv, q.query) AS score
    FROM chunks c, q
    WHERE c.tsv @@ q.query AND c.noise IS NULL
      AND c.document_id IN (SELECT id FROM filtered)
    ORDER BY score DESC, c.id
    LIMIT :top_k
  ) k
),
fused AS (
  SELECT coalesce(vec.id, kw.id) AS chunk_id,
         vec.rnk AS vec_rank, kw.rnk AS kw_rank, 1 - vec.dist AS similarity,
         (coalesce(1.0 / (:rrf_k + vec.rnk), 0) + coalesce(1.0 / (:rrf_k + kw.rnk), 0))::float8 AS rrf
  FROM vec FULL OUTER JOIN kw ON vec.id = kw.id
)
SELECT f.chunk_id, c.document_id, d.title, d.court, d.decision_date, d.citations,
       c.section_type, c.para_seq_start, c.para_seq_end, c.text,
       f.vec_rank, f.kw_rank, f.similarity, f.rrf
FROM fused f
JOIN chunks c ON c.id = f.chunk_id
JOIN documents d ON d.id = c.document_id
ORDER BY f.rrf DESC, f.chunk_id
LIMIT :limit
"""


def hybrid_search(
    session: Session,
    query_vector: list[float],
    keyword_query: str,
    filters: Filters | None = None,
    limit: int | None = None,
) -> list[Candidate]:
    """Top chunks by RRF score (best first)."""
    where, params = filter_sql(filters or Filters())
    # pgvector >= 0.8: if filters remove rows found by the HNSW index, keep
    # scanning the index until LIMIT rows survive (instead of returning fewer).
    session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    session.execute(text("SET LOCAL hnsw.ef_search = 100"))
    rows = session.execute(
        text(HYBRID_SQL.format(where=where)),
        params
        | {
            "qvec": str(query_vector),
            "terms": keyword_terms(session, keyword_query),
            "top_k": settings.retrieval_top_k,
            "rrf_k": settings.rrf_k,
            "limit": limit or settings.retrieval_top_k,
        },
    ).all()
    return [Candidate(**row._asdict()) for row in rows]

"""Check what's in the index.

    python -m ingest.stats                                   # counts and breakdowns
    python -m ingest.stats --probe "landlord evicted me without notice"

--probe runs a plain vector nearest-neighbour search: a quick sanity check that
the embeddings make sense. (The real search is `python -m retrieval "..."`.)
"""

import argparse
import sys

from sqlalchemy import text

from core.db import SessionLocal

COUNTS_SQL = {
    "documents": "SELECT count(*) FROM documents",
    "paragraphs": "SELECT count(*) FROM paragraphs",
    "chunks": "SELECT count(*) FROM chunks",
    "chunks marked noise (D-031)": "SELECT count(*) FROM chunks WHERE noise IS NOT NULL",
    "searchable chunks without embedding": "SELECT count(*) FROM chunks WHERE noise IS NULL AND embedding IS NULL",
}
BREAKDOWNS_SQL = {
    "by court": "SELECT court, count(*) FROM documents GROUP BY 1 ORDER BY 2 DESC",
    "by decade": "SELECT (extract(year FROM decision_date)::int / 10 * 10)::text || 's', count(*) "
    "FROM documents GROUP BY 1 ORDER BY 1",
    "by outcome": "SELECT coalesce(outcome, '(unknown)'), count(*) FROM documents GROUP BY 1 ORDER BY 2 DESC",
    "by area of law": "SELECT unnest(area_of_law), count(*) FROM documents GROUP BY 1 ORDER BY 2 DESC",
    "searchable chunks by section": "SELECT section_type, count(*) FROM chunks WHERE noise IS NULL GROUP BY 1 ORDER BY 2 DESC",
    "noise chunks by reason": "SELECT noise, count(*) FROM chunks WHERE noise IS NOT NULL GROUP BY 1 ORDER BY 2 DESC",
}
PROBE_SQL = """
    SELECT d.title, d.court, extract(year FROM d.decision_date)::int AS year, c.section_type,
           1 - (c.embedding <=> CAST(:qvec AS vector)) AS similarity, left(c.text, 160) AS snippet
    FROM chunks c JOIN documents d ON d.id = c.document_id
    WHERE c.noise IS NULL AND c.embedding IS NOT NULL
    ORDER BY c.embedding <=> CAST(:qvec AS vector)
    LIMIT :k
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ingest.stats", description=__doc__.splitlines()[0])
    parser.add_argument("--probe", help="a question to run a plain vector search with")
    parser.add_argument("-k", type=int, default=5)
    args = parser.parse_args(argv)

    with SessionLocal() as session:
        for label, sql in COUNTS_SQL.items():
            print(f"{label:36s} {session.execute(text(sql)).scalar():>8}")
        for label, sql in BREAKDOWNS_SQL.items():
            print(f"\n{label}:")
            for name, count in session.execute(text(sql)):
                print(f"  {str(name):45s} {count:>6}")

        if args.probe:
            from core.embeddings import get_embedder

            qvec = get_embedder().embed_query(args.probe)
            print(f"\nNearest chunks to: {args.probe!r}")
            rows = session.execute(text(PROBE_SQL), {"qvec": str(qvec), "k": args.k})
            for r in rows:
                print(f"\n  {r.similarity:.3f}  {r.title} | {r.court} | {r.year} | {r.section_type}")
                print(f"         {r.snippet}...")
    return 0


if __name__ == "__main__":
    sys.exit(main())

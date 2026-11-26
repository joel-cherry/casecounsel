"""Re-check every chunk and set `chunks.noise` (D-031).

    python -m ingest.mark_noise            # update the database
    python -m ingest.mark_noise --dry-run  # only print what would change

New documents get `noise` set during ingestion. Run this after changing
NOISE_MIN_WORD_SHARE / NOISE_MAX_CAPS_SHARE, or for chunks stored before
milestone 3. A chunk that becomes searchable again but was stored without an
embedding is reported: re-ingest its document to embed it.
"""

import argparse
import sys
from collections import Counter

from sqlalchemy import select, update

from core.db import SessionLocal
from core.models import Chunk
from ingest.pipeline import refresh_search_stats
from ingest.quality import chunk_noise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ingest.mark_noise", description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    changes: Counter[str] = Counter()
    needs_embedding = 0
    with SessionLocal() as session:
        rows = session.execute(select(Chunk.id, Chunk.text, Chunk.noise, Chunk.embedding.is_(None))).all()
        for chunk_id, text, old, missing_vector in rows:
            new = chunk_noise(text)
            changes[f"{old or 'searchable'} -> {new or 'searchable'}"] += 1
            if new is None and missing_vector:
                needs_embedding += 1
            if new != old and not args.dry_run:
                session.execute(update(Chunk).where(Chunk.id == chunk_id).values(noise=new))
        if not args.dry_run:
            session.commit()
            refresh_search_stats(session)  # word counts only cover searchable chunks

    for change, count in sorted(changes.items()):
        print(f"  {change:32s} {count:>6}")
    if needs_embedding:
        print(f"\n{needs_embedding} searchable chunks have no embedding; re-ingest their documents.")
    print("(dry run, nothing written)" if args.dry_run else "done")
    return 0


if __name__ == "__main__":
    sys.exit(main())

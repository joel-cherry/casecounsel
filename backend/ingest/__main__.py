"""CLI: ingest judgments from a file or folder.

    python -m ingest /data/raw/                 # everything in the folder
    python -m ingest /data/raw/ --limit 20      # first 20 documents only
    python -m ingest /data/raw/ --dry-run       # parse + chunk, print stats, write nothing

Inside Docker:  docker compose exec api python -m ingest /data/raw/

Safe to re-run: documents already in the database (same doc_key or same text)
are skipped. A failure in one document is reported and the rest continue.
"""

import argparse
import logging
import sys
import time
from collections import Counter
from pathlib import Path

from core.db import SessionLocal
from ingest.pipeline import already_ingested, ensure_index_info, process, refresh_search_stats, store
from ingest.sources import iter_path

log = logging.getLogger("ingest")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ingest", description=__doc__.splitlines()[0])
    parser.add_argument("path", type=Path, help="file or folder (.parquet, .jsonl, .pdf, .txt)")
    parser.add_argument("--limit", type=int, default=None, help="stop after N documents")
    parser.add_argument("--dry-run", action="store_true", help="parse and chunk only; no embeddings, no DB writes")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if not args.path.exists():
        print(f"Path not found: {args.path}", file=sys.stderr)
        return 2

    from core.embeddings import get_embedder

    embedder = get_embedder()  # also used for token counting in --dry-run
    session = SessionLocal()
    if not args.dry_run:
        ensure_index_info(session, embedder.model_name, embedder.dim)

    totals: Counter[str] = Counter()
    started = time.time()
    for n, raw in enumerate(iter_path(args.path), start=1):
        if args.limit and n > args.limit:
            break
        t0 = time.time()
        try:
            if not args.dry_run and already_ingested(session, raw.doc_key):
                totals["skipped_existing"] += 1
                continue
            doc = process(raw, embedder.count_tokens)
            if not doc.chunks:
                totals["skipped_empty"] += 1
                print(f"[{n}] {raw.doc_key}: no text left after cleaning, skipped")
                continue
            if args.dry_run:
                status = "parsed"
            elif already_ingested(session, raw.doc_key, doc.content_hash):
                totals["skipped_duplicate"] += 1
                continue
            else:
                vectors = embedder.embed_passages(doc.searchable_texts())  # noise chunks aren't embedded
                store(session, doc, doc.vectors_for_all_chunks(vectors))
                status = "stored"
        except Exception as exc:  # keep going; report at the end
            session.rollback()
            totals["failed"] += 1
            log.exception("[%d] %s failed: %s", n, raw.doc_key, exc)
            continue

        totals[status] += 1
        totals["paragraphs"] += doc.notes["paragraphs"]
        totals["chunks"] += doc.notes["chunks"]
        totals["noise_chunks"] += doc.notes["noise_chunks"]
        totals["numbered_docs"] += doc.notes["numbered"]
        totals["unclassified_docs"] += doc.notes["unclassified"]
        totals[f"kind_{raw.kind}"] += 1
        print(
            f"[{n}] {raw.doc_key[:34]:34s} {raw.kind:6s} {doc.notes['paragraphs']:4d} paras "
            f"({'numbered' if doc.notes['numbered'] else 'passages'}) {doc.notes['chunks']:3d} chunks "
            f"max {doc.notes['max_chunk_tokens']:3d} tok  {time.time() - t0:5.1f}s"
        )

    if totals["stored"]:
        refresh_search_stats(session)  # keyword search needs fresh word counts
    session.close()
    done = totals["stored"] + totals["parsed"]
    print("\n=== Summary ===")
    print(f"documents {'parsed' if args.dry_run else 'stored'}: {done}  "
          f"(HC {totals['kind_hc']}, SC {totals['kind_sc']}, uploads {totals['kind_upload']})")
    print(f"skipped: {totals['skipped_existing']} already in DB, {totals['skipped_duplicate']} duplicate text, "
          f"{totals['skipped_empty']} empty;  failed: {totals['failed']}")
    if done:
        print(f"paragraphs: {totals['paragraphs']}  chunks: {totals['chunks']} "
              f"({totals['noise_chunks']} marked noise, not searchable)  "
              f"numbered paragraphs found in {totals['numbered_docs']}/{done} docs  "
              f"area_of_law unclassified: {totals['unclassified_docs']}/{done}")
    print(f"time: {time.time() - started:.0f}s")
    return 1 if totals["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

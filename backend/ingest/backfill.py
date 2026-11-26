"""Fill metadata gaps the rules couldn't, using the LLM (D-024).

    python -m ingest.backfill              # tag every "unclassified" judgment with an area of law
    python -m ingest.backfill --limit 5    # try a few first
    python -m ingest.backfill --dry-run    # print the LLM's choices, write nothing

Only `area_of_law` for now: it powers the area filter in search. The LLM sees the
title plus the start and end of the judgment (where facts and the result usually
are) and must choose from the fixed list in ingest/metadata.py. Where a value came
from is recorded in documents.metadata_source["area_of_law"] = "llm:<model>".

Free-tier friendly: one request every few seconds, and a failure skips that
judgment instead of stopping the run (re-running picks it up again).
"""

import argparse
import sys
import time
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import any_, literal, select
from sqlalchemy.orm.attributes import flag_modified

from core.config import settings
from core.db import SessionLocal
from core.llm import LLMError, ask_structured
from core.models import Document
from ingest.metadata import AREAS

Area = Literal[tuple(AREAS)]  # the LLM can only answer with these values
EXCERPT_WORDS = 1200
PAUSE_SECONDS = 4.0


class AreaGuess(BaseModel):
    areas: list[Area] = Field(description="1-3 areas of law this judgment is mainly about, most important first.")
    reason: str = Field(description="One short sentence explaining the choice.")


SYSTEM = (
    "You classify Indian court judgments by area of law. Choose 1-3 areas from the allowed values that "
    "describe what the case is mainly about (not every law it mentions). Use 'other' only if nothing fits."
)


def excerpt(doc: Document) -> str:
    words = (doc.full_text or "").split()
    if len(words) <= 2 * EXCERPT_WORDS:
        body = " ".join(words)
    else:
        body = " ".join(words[:EXCERPT_WORDS]) + "\n[...]\n" + " ".join(words[-EXCERPT_WORDS:])
    return f"Title: {doc.title}\nCourt: {doc.court}\nCase type: {doc.case_type or 'unknown'}\n\n{body}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ingest.backfill", description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    with SessionLocal() as session:
        docs = session.scalars(
            select(Document).where(literal("unclassified") == any_(Document.area_of_law)).order_by(Document.id).limit(args.limit)
        ).all()
        print(f"{len(docs)} unclassified judgments")
        done = failed = 0
        for n, doc in enumerate(docs, start=1):
            try:
                result = ask_structured(SYSTEM, excerpt(doc), AreaGuess, models=settings.llm_metadata_model,
                                        thinking="low")
            except LLMError as exc:
                failed += 1
                print(f"[{n}] {doc.id} {doc.title[:50]!r}: skipped ({exc})")
                time.sleep(PAUSE_SECONDS)
                continue
            areas = list(dict.fromkeys(result.value.areas))[:3] or ["other"]
            print(f"[{n}] {doc.id} {doc.title[:50]!r}: {areas}  ({result.value.reason[:90]})")
            if not args.dry_run:
                doc.area_of_law = areas
                doc.metadata_source = {**(doc.metadata_source or {}), "area_of_law": f"llm:{result.model}"}
                flag_modified(doc, "metadata_source")
                session.commit()
            done += 1
            time.sleep(PAUSE_SECONDS)
    print(f"\n{'would update' if args.dry_run else 'updated'} {done}, failed {failed}" +
          ("  (re-run to retry the failures)" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""Read an uploaded judgment's metadata (title, court, date, ...) with the LLM (D-038).

Dataset judgments come with metadata columns. An uploaded PDF/TXT has only its
text, and the rules in metadata.py can't reliably find the title or court in
free text. So we show the LLM the first and last pages (where the cause title,
court, bench, date and result usually are) and ask for a fixed set of fields.

If the LLM is unavailable the upload is still indexed with the file name as its
title; the job reports that the metadata is missing. Fields the model can't find
stay empty: the prompt tells it not to guess.
"""

import logging
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from core.config import settings
from core.llm import ask_structured
from ingest.clean import clean_text, strip_page_marks
from ingest.courts import CNR_PREFIX_TO_COURT, SUPREME_COURT
from ingest.metadata import AREAS

log = logging.getLogger(__name__)

HEAD_WORDS = 1500
TAIL_WORDS = 600
KNOWN_COURTS = sorted({SUPREME_COURT, *CNR_PREFIX_TO_COURT.values()})
OUTCOMES = ["allowed", "partly_allowed", "dismissed", "disposed", "other"]


class UploadMetadata(BaseModel):
    title: str | None = Field(description="Short cause title, 'Appellant v. Respondent', e.g. 'State of Kerala v. Ramesh Kumar'. "
                                          "Lead party names only, no 'and others'.")
    court: str | None = Field(description="The court that decided the case.")
    decision_date: str | None = Field(description="Date of the judgment as YYYY-MM-DD, or null if not stated.")
    case_number: str | None = Field(description="Case number as printed, e.g. 'W.P.(C) No. 1234 of 2019'.")
    report_citation: str | None = Field(description="Law report citation if printed, e.g. '(2019) 5 SCC 1'.")
    judges: list[str] = Field(description="Judges on the bench, names only.")
    outcome: Literal[tuple(OUTCOMES)] | None = Field(description="How the case ended for the party who brought it.")
    areas: list[Literal[tuple(AREAS)]] = Field(description="1-3 areas of law the case is mainly about, most important first.")


SYSTEM = (
    "You read the start and end of an Indian court judgment and fill in its metadata. Copy facts exactly as "
    "printed. If a field is not stated in the text, return null (or an empty list); never guess.\n"
    "For `court`, if it is one of these, use this exact name: " + "; ".join(KNOWN_COURTS) + ". "
    "Otherwise use the name as printed."
)


def excerpt(text: str) -> str:
    words = strip_page_marks(clean_text(text)).split()
    if len(words) <= HEAD_WORDS + TAIL_WORDS:
        return " ".join(words)
    return " ".join(words[:HEAD_WORDS]) + "\n[...]\n" + " ".join(words[-TAIL_WORDS:])


def parse_iso_date(value: str | None) -> date | None:
    """Accept only a real date between 1947 and today."""
    try:
        d = date.fromisoformat((value or "").strip())
    except ValueError:
        return None
    return d if 1947 <= d.year and d <= date.today() else None


def extract_upload_metadata(text: str, file_name: str) -> dict:
    """Returns a dict for RawDoc.known_metadata["llm"]. Raises core.llm.LLMError on failure."""
    result = ask_structured(
        SYSTEM,
        f"File name: {file_name}\n\n{excerpt(text)}",
        UploadMetadata,
        models=settings.llm_metadata_model,
        thinking="low",
    )
    m = result.value
    citations = [c.strip() for c in (m.report_citation, m.case_number) if c and c.strip()]
    return {
        "title": (m.title or "").strip() or None,
        "court": (m.court or "").strip() or None,
        "decision_date": parse_iso_date(m.decision_date),
        "citations": citations or None,
        "case_type": None,
        "judges": [j.strip() for j in m.judges if j.strip()] or None,
        "outcome": m.outcome,
        "areas": list(dict.fromkeys(m.areas))[:3],
        "model": result.model,
    }

"""Browse and read judgments.

    GET    /documents?court=&year_from=&year_to=&area=&q=&page=   list, filtered, newest first
    GET    /documents/facets                                    filter options for the sidebar
    GET    /documents/{id}                                      metadata + every paragraph
    DELETE /documents/{id}                       (admin)        remove a judgment from the index

The filters mean the same as in POST /query: `court` and `area` can be repeated
(?court=A&court=B) and match any of the values given.
"""

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import Integer, cast, extract, func, or_, select, text
from sqlalchemy.orm import Session

from api.deps import require_admin
from core.db import get_session
from core.models import Chunk, Document, Paragraph
from ingest.metadata import AREAS
from ingest.pipeline import refresh_search_stats

router = APIRouter(prefix="/documents", tags=["documents"])

YEAR = cast(extract("year", Document.decision_date), Integer)


class DocumentSummary(BaseModel):
    id: int
    doc_key: str
    title: str | None
    court: str | None
    year: int | None
    decision_date: date | None
    citation: str | None  # the first citation, e.g. "(2019) 5 SCC 1" or a case number
    case_type: str | None
    outcome: str | None
    area_of_law: list[str]
    source: str  # hf_indian_court_decisions | upload
    ocr_pages: int
    created_at: datetime


class DocumentList(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[DocumentSummary]


class Facet(BaseModel):
    name: str
    count: int


class Facets(BaseModel):
    total: int
    courts: list[Facet]  # most judgments first
    areas: list[Facet]  # in the fixed order of ingest/metadata.py AREAS
    year_min: int | None
    year_max: int | None


class ParagraphOut(BaseModel):
    seq: int  # our 1..N order: the anchor is #para-{seq}
    label: str | None  # the number printed in the judgment, if it had one
    section_type: str
    page: int | None
    text: str
    # Set when this paragraph sits in a chunk that search skips (OCR noise, party lists; D-031).
    noise: str | None


class DocumentDetail(DocumentSummary):
    citations: list[str]
    judges: list[str]
    parties: dict | None
    acts_referenced: list[str]
    cases_cited: list[str]
    reportable: bool | None
    page_count: int | None
    source_file: str
    metadata_source: dict | None
    paragraphs: list[ParagraphOut]


def _summary(doc: Document) -> dict:
    return {
        "id": doc.id,
        "doc_key": doc.doc_key,
        "title": doc.title,
        "court": doc.court,
        "year": doc.decision_date.year if doc.decision_date else None,
        "decision_date": doc.decision_date,
        "citation": (doc.citations or [None])[0],
        "case_type": doc.case_type,
        "outcome": doc.outcome,
        "area_of_law": doc.area_of_law or [],
        "source": doc.source,
        "ocr_pages": doc.ocr_pages,
        "created_at": doc.created_at,
    }


@router.get("")
def list_documents(
    court: list[str] = Query(default=[]),
    year_from: int | None = Query(default=None, ge=1947, le=2100),
    year_to: int | None = Query(default=None, ge=1947, le=2100),
    area: list[str] = Query(default=[]),
    q: str | None = Query(default=None, max_length=200, description="words in the title, case number or file name"),
    source: str | None = Query(default=None, description="'upload' to list only uploaded judgments"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    session: Session = Depends(get_session),
) -> DocumentList:
    conditions = []
    if court:
        conditions.append(Document.court.in_(court))
    if year_from:
        conditions.append(YEAR >= year_from)
    if year_to:
        conditions.append(YEAR <= year_to)
    if area:
        conditions.append(Document.area_of_law.overlap(area))
    if source:
        conditions.append(Document.source == source)
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append(or_(Document.title.ilike(like), Document.doc_key.ilike(like),
                              Document.source_file.ilike(like), func.array_to_string(Document.citations, " ").ilike(like)))

    total = session.scalar(select(func.count()).select_from(Document).where(*conditions)) or 0
    docs = session.scalars(
        select(Document)
        .where(*conditions)
        .order_by(Document.decision_date.desc().nulls_last(), Document.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return DocumentList(total=total, page=page, page_size=page_size, items=[_summary(d) for d in docs])


@router.get("/facets")
def facets(session: Session = Depends(get_session)) -> Facets:
    """The values the filter sidebar offers, with how many judgments have each."""
    courts = session.execute(
        select(Document.court, func.count())
        .where(Document.court.is_not(None))
        .group_by(Document.court)
        .order_by(func.count().desc(), Document.court)
    ).all()
    # unnest() turns each judgment's list of areas into one row per area.
    area_counts = dict(session.execute(text(
        "SELECT area, count(*) FROM documents, unnest(area_of_law) AS area GROUP BY area"
    )).all())
    years = session.execute(select(func.min(YEAR), func.max(YEAR))).one()
    return Facets(
        total=session.scalar(select(func.count()).select_from(Document)) or 0,
        courts=[Facet(name=name, count=n) for name, n in courts],
        areas=[Facet(name=a, count=area_counts[a]) for a in AREAS if area_counts.get(a)],
        year_min=years[0],
        year_max=years[1],
    )


@router.get("/{document_id}")
def get_document(document_id: int, session: Session = Depends(get_session)) -> DocumentDetail:
    doc = session.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Judgment not found.")
    paragraphs = session.scalars(
        select(Paragraph).where(Paragraph.document_id == document_id).order_by(Paragraph.seq)
    ).all()
    # Which paragraph ranges sit in noise chunks (kept for reading, skipped by search).
    noise_ranges = session.execute(
        select(Chunk.para_seq_start, Chunk.para_seq_end, Chunk.noise)
        .where(Chunk.document_id == document_id, Chunk.noise.is_not(None))
    ).all()

    def noise_for(seq: int) -> str | None:
        return next((reason for start, end, reason in noise_ranges if start <= seq <= end), None)

    return DocumentDetail(
        **_summary(doc),
        citations=doc.citations or [],
        judges=doc.judges or [],
        parties=doc.parties,
        acts_referenced=doc.acts_referenced or [],
        cases_cited=doc.cases_cited or [],
        reportable=doc.reportable,
        page_count=doc.page_count,
        source_file=doc.source_file,
        metadata_source=doc.metadata_source,
        paragraphs=[
            ParagraphOut(seq=p.seq, label=p.label, section_type=p.section_type, page=p.page_start, text=p.text,
                         noise=noise_for(p.seq))
            for p in paragraphs
        ],
    )


@router.delete("/{document_id}", dependencies=[Depends(require_admin)])
def delete_document(document_id: int, session: Session = Depends(get_session)) -> dict:
    """Remove a judgment, its paragraphs and chunks (the database cascades the delete)."""
    doc = session.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Judgment not found.")
    title = doc.title
    session.delete(doc)
    session.commit()
    refresh_search_stats(session)  # keyword search word counts no longer include it
    return {"deleted": document_id, "title": title}

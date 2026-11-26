"""One judgment, end to end: RawDoc -> ProcessedDoc -> rows in Postgres.

    processed = process(raw, count_tokens)      # pure Python, no DB, easy to test
    vectors = embedder.embed_passages(processed.searchable_texts())   # noise chunks skipped
    store(session, processed, processed.vectors_for_all_chunks(vectors))  # one transaction per document

`process` picks the right cleaner for the document kind:
- "hc" / "upload": generic cleaning + paragraph splitting
- "sc": Supreme Court OCR cleanup (sc_cleanup.py) first
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from core.config import settings
from core.models import Chunk, Document, IndexInfo, Paragraph
from ingest import metadata as md
from ingest.chunking import ChunkSpec, ParaRecord, build_chunks
from ingest.clean import clean_text, normalise_whitespace, strip_page_marks
from ingest.courts import SUPREME_COURT, court_from_cnr
from ingest.paragraphs import Para, split_judgment, split_passages
from ingest.quality import chunk_noise
from ingest.sc_cleanup import parse_sc
from ingest.sections import label_sections
from ingest.sources import RawDoc

MARKER_RE = re.compile(r"\[(?:¶[^\]]+|P\d+)\]\s*")


@dataclass
class ProcessedDoc:
    doc_key: str
    content_hash: str
    document: dict  # column values for the `documents` row
    paragraphs: list[ParaRecord]
    chunks: list[ChunkSpec]
    embed_texts: list[str]  # what we feed the embedder (context header + chunk text)
    noise: list[str | None]  # per chunk: None = searchable, else why not (D-031)
    notes: dict = field(default_factory=dict)  # stats for the CLI summary

    def searchable_texts(self) -> list[str]:
        """Embedding inputs for the searchable chunks only (noise chunks aren't embedded)."""
        return [t for t, n in zip(self.embed_texts, self.noise, strict=True) if n is None]

    def vectors_for_all_chunks(self, searchable_vectors: list[list[float]]) -> list[list[float] | None]:
        """Spread the vectors back over all chunks, with None for noise chunks."""
        remaining = iter(searchable_vectors)
        return [next(remaining) if n is None else None for n in self.noise]


def content_hash(text: str) -> str:
    normalised = normalise_whitespace(text).lower()
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ paragraphs


def _records(pieces: list[tuple[str, list[Para]]]) -> list[ParaRecord]:
    """[(section_type, [Para, ...]), ...] -> numbered ParaRecords (seq 1..N)."""
    records: list[ParaRecord] = []
    for section_type, paras in pieces:
        for para in paras:
            records.append(
                ParaRecord(
                    seq=len(records) + 1,
                    label=para.label,
                    section_type=section_type,
                    page=para.page,
                    text=para.text,
                )
            )
    return records


def _judgment_pieces(text: str, start_page: int | None) -> tuple[list[tuple[str, list[Para]]], bool]:
    """Split a judgment body, label its sections; returns (pieces, numbered?)."""
    split = split_judgment(text, settings.para_min_chain, start_page)
    pieces: list[tuple[str, list[Para]]] = []
    if split.header:
        pieces.append(("header", [Para(text=split.header, label=None, page=start_page)]))
    labels = label_sections([p.text for p in split.paragraphs])
    for para, label in zip(split.paragraphs, labels, strict=True):
        pieces.append((label, [para]))
    return pieces, split.numbered


# ------------------------------------------------------------------ per kind


def _process_hc_or_upload(raw: RawDoc) -> tuple[list[ParaRecord], dict, dict]:
    text = clean_text(raw.text)
    start_page = 1 if "⟦p" in text else None
    pieces, numbered = _judgment_pieces(text, start_page)
    paragraphs = _records(pieces)
    plain = strip_page_marks(text)
    meta = raw.known_metadata

    if raw.kind == "hc":
        title, case_no, parties = md.parse_title(meta.get("title"))
        case_type = meta.get("case_type") or md.case_type_from_case_no(case_no)
        document = {
            "title": title,
            "case_type": case_type,
            "citations": [case_no] if case_no else None,
            "court": court_from_cnr(raw.doc_key, meta.get("court_code")),
            "judges": md.parse_judges(meta.get("judge")) or None,
            "decision_date": md.parse_date(meta.get("decision_date")),
            "parties": parties,
            "outcome": meta.get("disposal_nature_normalized") or None,
        }
        source = {"title": "dataset", "court": "cnr_prefix", "date": "dataset", "outcome": "dataset"}
    else:  # upload: metadata read by the LLM if available (ingest/upload_metadata.py, D-038)
        llm = meta.get("llm") or {}
        tag = f"llm:{llm['model']}" if llm else None
        document = {
            "title": llm.get("title") or raw.source_file,
            "case_type": None,
            "citations": llm.get("citations"),
            "court": llm.get("court"),
            "judges": llm.get("judges"),
            "decision_date": llm.get("decision_date"),
            "outcome": llm.get("outcome"),
        }
        source = {"title": tag if llm.get("title") else "filename"}
        for name, key in (("court", "court"), ("date", "decision_date"), ("outcome", "outcome")):
            if llm.get(key):
                source[name] = tag

    document.update(
        acts_referenced=md.acts_referenced(plain) or None,
        cases_cited=md.cases_cited(plain) or None,
        reportable=md.reportable(raw.text),
    )
    source["paragraphs"] = "numbered" if numbered else "passages"
    return paragraphs, document, source | {"_plain": plain}


def _process_sc(raw: RawDoc) -> tuple[list[ParaRecord], dict, dict]:
    parsed = parse_sc(raw.text, raw.doc_key)
    pieces: list[tuple[str, list[Para]]] = []
    page = parsed.start_page
    numbered = False
    for kind, segment in parsed.segments:
        if kind == "judgment":
            judgment_pieces, numbered = _judgment_pieces(segment, page)
            pieces.extend(judgment_pieces)
        else:  # header / headnote
            paras, page = split_passages(segment, page)
            pieces.append((kind, paras))
    paragraphs = _records(pieces)
    plain = " ".join(p.text for p in paragraphs)

    document = {
        "title": parsed.title,
        "case_type": None,
        "citations": [parsed.citation] if parsed.citation else None,
        "court": SUPREME_COURT,
        "judges": parsed.judges or None,
        "decision_date": parsed.decision_date,
        "parties": None,
        "outcome": parsed.outcome,
        "acts_referenced": md.acts_referenced(plain) or None,
        "cases_cited": md.cases_cited(plain) or None,
        "reportable": True,  # everything in the Supreme Court Reports was reported
    }
    source = {
        "title": "heading_regex" if parsed.title else "missing",
        "citation": "cnr",
        "paragraphs": "numbered" if numbered else "passages",
        "boundary": "uncertain" if parsed.boundary_uncertain else "heading",
        "ocr_quality": round(parsed.quality, 3),
    }
    return paragraphs, document, source | {"_plain": plain}


# ------------------------------------------------------------------ main entry


def process(raw: RawDoc, count_tokens: Callable[[str], int]) -> ProcessedDoc:
    paragraphs, document, source = (_process_sc if raw.kind == "sc" else _process_hc_or_upload)(raw)
    plain = source.pop("_plain")

    areas = md.area_of_law(plain, document.get("case_type"))
    source["area_of_law"] = "rules" if areas else "unclassified"
    llm_areas = (raw.known_metadata.get("llm") or {}).get("areas")
    if not areas and llm_areas:  # same policy as ingest.backfill: rules first, LLM fills the gap
        areas = llm_areas
        source["area_of_law"] = f"llm:{raw.known_metadata['llm']['model']}"
    document["area_of_law"] = areas or ["unclassified"]

    chunks = build_chunks(paragraphs, count_tokens, settings.chunk_target_tokens, settings.chunk_max_tokens)
    year = document["decision_date"].year if document.get("decision_date") else raw.known_metadata.get("year")
    header = f"{document.get('title') or ''} | {document.get('court') or ''} | {year or ''}"
    embed_texts = [f"{header} | section: {c.section_type}\n{MARKER_RE.sub('', c.text)}" for c in chunks]
    noise = [chunk_noise(c.text) for c in chunks]

    document.update(
        doc_key=raw.doc_key,
        source=raw.source,
        source_file=raw.source_file,
        page_count=raw.page_count,
        ocr_pages=raw.ocr_pages,
        full_text=plain,
        metadata_source=source,
    )
    return ProcessedDoc(
        doc_key=raw.doc_key,
        content_hash=content_hash(plain),
        document=document,
        paragraphs=paragraphs,
        chunks=chunks,
        embed_texts=embed_texts,
        noise=noise,
        notes={
            "paragraphs": len(paragraphs),
            "numbered": source["paragraphs"] == "numbered",
            "chunks": len(chunks),
            "noise_chunks": sum(1 for n in noise if n),
            "max_chunk_tokens": max((c.token_count for c in chunks), default=0),
            "unclassified": not areas,
        },
    )


# ------------------------------------------------------------------ database


def already_ingested(session: Session, doc_key: str, hash_: str | None = None) -> bool:
    conditions = [Document.doc_key == doc_key]
    if hash_:
        conditions.append(Document.content_hash == hash_)
    return session.scalar(select(Document.id).where(or_(*conditions)).limit(1)) is not None


def ensure_index_info(session: Session, model_name: str, dim: int) -> None:
    """Record which embedding model built the index; refuse to mix models."""
    rows = {r.key: r.value for r in session.scalars(select(IndexInfo))}
    if not rows:
        session.add_all([IndexInfo(key="embedding_model", value=model_name), IndexInfo(key="embedding_dim", value=str(dim))])
        session.commit()
        return
    if rows.get("embedding_model") != model_name or rows.get("embedding_dim") != str(dim):
        raise RuntimeError(
            f"The index was built with {rows.get('embedding_model')} ({rows.get('embedding_dim')} dims) "
            f"but EMBEDDING_MODEL is {model_name} ({dim}). Re-embed everything or switch back."
        )


def refresh_search_stats(session: Session) -> None:
    """Recount which words appear in how many chunks (used by keyword search, D-034).

    Run after adding documents or re-marking noise. Takes a second or two.
    """
    session.execute(text("REFRESH MATERIALIZED VIEW lexeme_stats"))
    session.commit()


def store(session: Session, doc: ProcessedDoc, vectors: list[list[float] | None]) -> int:
    """Insert document + paragraphs + chunks in one transaction. Returns the document id.

    `vectors` has one entry per chunk (None for noise chunks); see
    ProcessedDoc.vectors_for_all_chunks. All-or-nothing: if anything fails,
    nothing for this document is saved.
    """
    if len(vectors) != len(doc.chunks):
        raise ValueError("one vector (or None) per chunk expected")
    try:
        row = Document(content_hash=doc.content_hash, **doc.document)
        session.add(row)
        session.flush()  # assigns row.id
        session.add_all(
            Paragraph(
                document_id=row.id,
                seq=p.seq,
                label=p.label,
                section_type=p.section_type,
                page_start=p.page,
                text=p.text,
            )
            for p in doc.paragraphs
        )
        session.add_all(
            Chunk(
                document_id=row.id,
                section_type=c.section_type,
                para_seq_start=c.para_seq_start,
                para_seq_end=c.para_seq_end,
                text=c.text,
                token_count=c.token_count,
                noise=noise,
                embedding=v,
            )
            for c, noise, v in zip(doc.chunks, doc.noise, vectors, strict=True)
        )
        session.commit()
    except Exception:
        session.rollback()
        raise
    return row.id

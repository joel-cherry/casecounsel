"""Background ingestion jobs for files uploaded through /admin (POST /ingest).

A job is one row in `ingest_jobs`. Its `files` column is a list with one entry
per file, updated as the job runs, which is what /admin shows:

    {"name": "judgment.pdf", "path": "/data/uploads/<job>/judgment.pdf",
     "status": "queued" | "running" | "done" | "skipped" | "failed",
     "message": "...", "document_id": 512, "title": "...", "paragraphs": 40, ...}

The job's own status goes queued -> running -> done (or failed if no file could be
indexed). A problem with one file never stops the others.

Jobs run in the API process (FastAPI BackgroundTasks, D-007), one at a time. If
the API restarts mid-job, `fail_interrupted_jobs` marks it failed at the next
start-up; uploading the files again is safe (duplicates are detected).
"""

import logging
import threading
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.db import SessionLocal
from core.llm import LLMError
from core.models import Document, IngestJob
from ingest.clean import clean_text, strip_page_marks
from ingest.pipeline import already_ingested, content_hash, ensure_index_info, process, refresh_search_stats, store
from ingest.sources import read_pdf, read_txt
from ingest.upload_metadata import extract_upload_metadata

log = logging.getLogger(__name__)

# Embedding is CPU-heavy: two jobs at once would only slow each other (and the chat) down.
_one_job_at_a_time = threading.Lock()


def ingest_file(session: Session, path: Path, embedder, use_llm: bool = True) -> dict:
    """Index one uploaded file. Returns the fields to merge into its `files` entry."""
    raw = read_pdf(path) if path.suffix.lower() == ".pdf" else read_txt(path)
    plain = strip_page_marks(clean_text(raw.text))
    if len(plain.split()) < 50:
        return {"status": "failed", "message": "Almost no text found (is it a scan with OCR turned off?)."}

    # Duplicate check first, so we don't spend an LLM call on a file we already have.
    hash_ = content_hash(plain)
    existing = session.scalar(select(Document.id).where(Document.content_hash == hash_))
    if existing:
        return {"status": "skipped", "message": "Already in the index (same text).", "document_id": existing}
    if already_ingested(session, raw.doc_key):  # same file name, different text
        raw.doc_key = f"{raw.doc_key}_{hash_[:8]}"

    warning = None
    if use_llm:
        try:
            raw.known_metadata["llm"] = extract_upload_metadata(raw.text, raw.source_file)
        except LLMError as exc:
            warning = f"Indexed, but metadata could not be read by the AI model ({exc}). Title is the file name."
            log.warning("%s: %s", path.name, warning)

    doc = process(raw, embedder.count_tokens)
    if not doc.chunks:
        return {"status": "failed", "message": "No paragraphs left after cleaning."}
    vectors = embedder.embed_passages(doc.searchable_texts())
    document_id = store(session, doc, doc.vectors_for_all_chunks(vectors))
    return {
        "status": "done",
        "message": warning,
        "document_id": document_id,
        "title": doc.document.get("title"),
        "court": doc.document.get("court"),
        "pages": raw.page_count,
        "ocr_pages": raw.ocr_pages,
        "paragraphs": doc.notes["paragraphs"],
        "chunks": doc.notes["chunks"],
        "noise_chunks": doc.notes["noise_chunks"],
    }


def _save_files(session: Session, job: IngestJob, files: list[dict], status: str | None = None) -> None:
    job.files = [dict(f) for f in files]  # a new list, so SQLAlchemy notices the JSONB changed
    if status:
        job.status = status
    session.commit()


def run_job(job_id: uuid.UUID, use_llm: bool = True) -> None:
    """Process every queued file of a job. Called by BackgroundTasks after POST /ingest returns."""
    from core.embeddings import get_embedder  # loaded once per process, shared with /query

    with _one_job_at_a_time, SessionLocal() as session:
        job = session.get(IngestJob, job_id)
        if job is None:
            return
        files = [dict(f) for f in job.files]
        _save_files(session, job, files, "running")
        stored = 0
        try:
            embedder = get_embedder()
            ensure_index_info(session, embedder.model_name, embedder.dim)
            for entry in files:
                if entry["status"] != "queued":
                    continue  # rejected at upload time (wrong type, too big)
                entry["status"] = "running"
                _save_files(session, job, files)
                try:
                    entry.update(ingest_file(session, Path(entry["path"]), embedder, use_llm))
                except Exception as exc:  # noqa: BLE001  (report it on this file and go on)
                    session.rollback()
                    log.exception("Upload %s failed", entry["name"])
                    entry.update(status="failed", message=f"{type(exc).__name__}: {exc}"[:300])
                stored += entry["status"] == "done"
                _save_files(session, job, files)
        except Exception as exc:  # noqa: BLE001  (e.g. embedding model mismatch: the whole job fails)
            session.rollback()
            log.exception("Ingest job %s failed", job_id)
            for entry in files:
                if entry["status"] in ("queued", "running"):
                    entry.update(status="failed", message=f"Job stopped: {exc}"[:300])
        if stored:
            refresh_search_stats(session)  # keyword search needs the new words counted
        ok = any(f["status"] in ("done", "skipped") for f in files)
        _save_files(session, job, files, "done" if ok else "failed")


def fail_interrupted_jobs() -> int:
    """At API start-up: jobs still 'queued'/'running' were cut off by a restart."""
    with SessionLocal() as session:
        jobs = session.scalars(select(IngestJob).where(IngestJob.status.in_(["queued", "running"]))).all()
        for job in jobs:
            files = [dict(f) for f in job.files]
            for entry in files:
                if entry["status"] in ("queued", "running"):
                    entry.update(status="failed", message="The API restarted before this file was indexed. Upload it again.")
            _save_files(session, job, files, "failed")
        return len(jobs)

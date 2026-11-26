"""Admin uploads: POST /ingest starts a background job, GET /ingest/{id} reports on it.

    curl -X POST localhost:8000/ingest -H "X-Admin-Token: change-me" \\
         -F "files=@judgment1.pdf" -F "files=@judgment2.txt"
    curl localhost:8000/ingest/<job_id> -H "X-Admin-Token: change-me"

Files are checked (type, size), saved under data/uploads/<job id>/, and indexed
by ingest/jobs.py after the response is sent. Indexing a judgment takes roughly
5-30 s (more if pages need OCR), so the page polls the job for progress.
"""

import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import require_admin
from core.config import settings
from core.db import get_session
from core.models import IngestJob
from ingest.jobs import run_job

router = APIRouter(prefix="/ingest", tags=["admin"], dependencies=[Depends(require_admin)])

ALLOWED_SUFFIXES = {".pdf", ".txt"}
MAX_FILES_PER_JOB = 20


class JobOut(BaseModel):
    id: uuid.UUID
    status: str  # queued | running | done | failed
    files: list[dict]
    created_at: datetime
    updated_at: datetime


def safe_filename(name: str) -> str:
    """Keep only the last path part and harmless characters: '../../a b?.PDF' -> 'a_b_.pdf'."""
    base = Path(name.replace("\\", "/")).name
    stem, suffix = Path(base).stem, Path(base).suffix.lower()
    stem = re.sub(r"[^A-Za-z0-9._()-]+", "_", stem).strip("._")[:100] or "upload"
    return stem + suffix


def _save_upload(upload: UploadFile, folder: Path, taken: set[str]) -> dict:
    """Check one file and save it. Returns its entry for the job's `files` list."""
    name = safe_filename(upload.filename or "upload")
    entry = {"name": upload.filename or name, "status": "queued", "message": None}
    if Path(name).suffix not in ALLOWED_SUFFIXES:
        return entry | {"status": "failed", "message": "Only .pdf and .txt files are accepted."}
    while name in taken:  # two files with the same name in one upload
        name = f"{Path(name).stem}_{len(taken)}{Path(name).suffix}"
    taken.add(name)

    limit = settings.upload_max_mb * 1024 * 1024
    target = folder / name
    folder.mkdir(parents=True, exist_ok=True)
    size = 0
    with target.open("wb") as out:
        while block := upload.file.read(1024 * 1024):
            size += len(block)
            if size > limit:
                break
            out.write(block)
    if size > limit:
        target.unlink(missing_ok=True)
        return entry | {"status": "failed", "message": f"Larger than the {settings.upload_max_mb} MB limit."}
    if size == 0:
        target.unlink(missing_ok=True)
        return entry | {"status": "failed", "message": "The file is empty."}
    with target.open("rb") as f:
        starts_like_pdf = f.read(5) == b"%PDF-"
    if target.suffix == ".pdf" and not starts_like_pdf:
        target.unlink(missing_ok=True)
        return entry | {"status": "failed", "message": "Not a valid PDF file."}
    return entry | {"path": str(target), "size_kb": round(size / 1024)}


@router.post("", status_code=202)
def upload(
    background: BackgroundTasks,
    files: list[UploadFile] = File(..., description="one or more .pdf / .txt judgments"),
    use_llm: bool = Form(True, description="read title, court, date etc. with the AI model"),
    session: Session = Depends(get_session),
) -> JobOut:
    """Save the files and start indexing them in the background. Poll GET /ingest/{id} for progress."""
    if len(files) > MAX_FILES_PER_JOB:
        raise HTTPException(status_code=400, detail=f"At most {MAX_FILES_PER_JOB} files per upload.")
    job_id = uuid.uuid4()
    folder = Path(settings.upload_dir) / str(job_id)
    taken: set[str] = set()
    entries = [_save_upload(f, folder, taken) for f in files]
    if not any(e["status"] == "queued" for e in entries):
        shutil.rmtree(folder, ignore_errors=True)
        problems = "; ".join(f"{e['name']}: {e['message']}" for e in entries)
        raise HTTPException(status_code=400, detail=f"No file could be accepted. {problems}")

    job = IngestJob(id=job_id, status="queued", files=entries)
    session.add(job)
    session.commit()
    background.add_task(run_job, job_id, use_llm)  # runs after this response is sent
    return JobOut.model_validate(job, from_attributes=True)


@router.get("")
def list_jobs(limit: int = 20, session: Session = Depends(get_session)) -> list[JobOut]:
    """Most recent jobs first."""
    jobs = session.scalars(select(IngestJob).order_by(IngestJob.created_at.desc()).limit(min(limit, 100))).all()
    return [JobOut.model_validate(j, from_attributes=True) for j in jobs]


@router.get("/{job_id}")
def get_job(job_id: uuid.UUID, session: Session = Depends(get_session)) -> JobOut:
    job = session.get(IngestJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return JobOut.model_validate(job, from_attributes=True)

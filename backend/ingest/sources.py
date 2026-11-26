"""Readers that turn every kind of input into one common shape: `RawDoc`.

Supported inputs:
- .parquet / .jsonl  rows exported by `python -m ingest.select_hf` (dataset judgments)
- .pdf               uploaded judgments (text layer, with per-page OCR fallback)
- .txt               plain-text judgments

Everything after this module only ever sees RawDoc, so adding a new input
format means writing one more reader here and nothing else.
"""

import json
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from core.config import settings

log = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = {".parquet", ".jsonl", ".pdf", ".txt"}


@dataclass
class RawDoc:
    """One judgment, before any cleaning."""

    doc_key: str  # stable ID: dataset CNR, or a slug of the filename
    text: str
    kind: str  # "hc" (High Court), "sc" (Supreme Court OCR) or "upload"
    source: str  # "hf_indian_court_decisions" or "upload"
    source_file: str
    known_metadata: dict = field(default_factory=dict)  # dataset columns, if any
    page_count: int | None = None
    ocr_pages: int = 0


def slugify(name: str) -> str:
    """'My Case (2019).pdf' -> 'my_case_2019'."""
    stem = Path(name).stem.lower()
    return re.sub(r"[^a-z0-9]+", "_", stem).strip("_") or "document"


# ---------------------------------------------------------------- dataset rows


def _row_to_rawdoc(row: dict, source_file: str) -> RawDoc:
    config = row.get("config") or ("supreme_court" if row.get("source") == "sc" else "high_courts")
    meta = {k: v for k, v in row.items() if k not in ("full_text", "text") and v not in (None, "")}
    return RawDoc(
        doc_key=row["cnr"],
        text=row.get("full_text") or row.get("text") or "",
        kind="sc" if config == "supreme_court" else "hc",
        source="hf_indian_court_decisions",
        source_file=source_file,
        known_metadata=meta,
    )


def read_parquet(path: Path) -> Iterator[RawDoc]:
    import pyarrow.parquet as pq  # imported here so the API doesn't pay for it at startup

    table = pq.read_table(path)
    for row in table.to_pylist():
        yield _row_to_rawdoc(row, path.name)


def read_jsonl(path: Path) -> Iterator[RawDoc]:
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield _row_to_rawdoc(json.loads(line), path.name)


# ---------------------------------------------------------------- uploads


def read_txt(path: Path) -> RawDoc:
    text = path.read_text(encoding="utf-8", errors="replace")
    return RawDoc(
        doc_key=slugify(path.name),
        text=text,
        kind="upload",
        source="upload",
        source_file=path.name,
    )


def read_pdf(path: Path) -> RawDoc:
    """Extract text page by page; OCR only the pages that have (almost) no text layer."""
    import pymupdf as fitz  # PyMuPDF (the old "import fitz" name is deprecated)

    from ingest.clean import page_mark

    pages: list[str] = []
    ocr_pages = 0
    with fitz.open(path) as pdf:
        for number, page in enumerate(pdf, start=1):
            text = page.get_text("text")
            if len(text.strip()) < settings.ocr_min_chars_per_page and settings.ocr_enabled:
                text = _ocr_page(page)
                ocr_pages += 1
            # Mark where each page starts so paragraphs know their page number.
            pages.append(page_mark(number) + text)
        page_count = pdf.page_count

    if ocr_pages:
        log.info("%s: OCR used on %d of %d pages", path.name, ocr_pages, page_count)
    return RawDoc(
        doc_key=slugify(path.name),
        text=" ".join(pages),
        kind="upload",
        source="upload",
        source_file=path.name,
        page_count=page_count,
        ocr_pages=ocr_pages,
    )


def _ocr_page(page) -> str:
    """Render one PDF page at 300 dpi and run Tesseract on it."""
    import io

    import pytesseract
    from PIL import Image

    pixmap = page.get_pixmap(dpi=300)
    image = Image.open(io.BytesIO(pixmap.tobytes("png")))
    return pytesseract.image_to_string(image, lang=settings.ocr_lang)


# ---------------------------------------------------------------- folder walk


def iter_path(path: Path) -> Iterator[RawDoc]:
    """Yield RawDocs from a single file or every supported file in a folder."""
    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
    for file in files:
        suffix = file.suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            continue
        if suffix == ".parquet":
            yield from read_parquet(file)
        elif suffix == ".jsonl":
            yield from read_jsonl(file)
        elif suffix == ".pdf":
            yield read_pdf(file)
        elif suffix == ".txt":
            yield read_txt(file)

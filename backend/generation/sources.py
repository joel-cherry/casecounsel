"""Turn retrieved chunks into *cases* the LLM can cite, and the verifier can check.

One block per judgment (D1, D2, ... in rerank order), holding every retrieved
paragraph of that judgment in reading order. A citation names the case and the
paragraph marker:
    [¶14]  the court's own paragraph number 14     -> cited as para "14"
    [P7]   our passage 7 (no printed numbering)     -> cited as para "P7"

(An earlier version gave every *chunk* its own ID, S1..S8. Models then mixed up
which chunk a paragraph came from when one judgment had several chunks. Markers
are unique within a judgment, so case + paragraph is enough. See D-037.)

For links into the case viewer we also need each paragraph's `seq` (our 1..N
numbering), looked up from the paragraphs table.
"""

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.models import Document, Paragraph
from retrieval.hybrid import Candidate

MARKER_SPLIT_RE = re.compile(r"\[(¶[^\]]+|P\d+)\]\s*")


def para_key(marker: str) -> str:
    """Normalise how a paragraph is named, so "¶14", "14", "[14]", "para 14" all match.

    "5 (b)" -> "5(b)",  "P7" -> "p7",  "¶ 12" -> "12"
    """
    key = marker.strip().lower()
    key = re.sub(r"^\[|\]$", "", key)
    key = re.sub(r"^(?:¶|para(?:graph)?\.?)\s*", "", key)
    return re.sub(r"\s+", "", key)


@dataclass
class SourcePara:
    key: str  # para_key(...) of the marker
    marker: str  # as shown to the LLM: "[¶14]" or "[P7]"
    label: str | None  # printed label ("14", "5 (b)"), None for [P7] passages
    seq: int | None  # our paragraph number in the document (case-viewer anchor)
    text: str
    section_type: str  # facts / reasoning / holding / headnote / ...
    chunk_id: int  # the retrieved chunk it came from


@dataclass
class CaseSource:
    case_ref: str  # "D1"
    document_id: int
    title: str
    court: str | None
    year: int | None
    outcome: str | None
    citations: list[str]
    best_score: float | None  # best rerank score among its chunks
    paras: dict[str, SourcePara] = field(default_factory=dict)  # key -> paragraph, in reading order

    @property
    def chunk_ids(self) -> list[int]:
        return list(dict.fromkeys(p.chunk_id for p in self.paras.values()))


def split_paragraphs(chunk_text: str) -> list[tuple[str, str]]:
    """ "[¶14] text a [¶15] text b" -> [("¶14", "text a"), ("¶15", "text b")]"""
    parts = MARKER_SPLIT_RE.split(chunk_text)
    # parts = [before_first_marker, marker1, text1, marker2, text2, ...]
    return [(parts[i], parts[i + 1].strip()) for i in range(1, len(parts) - 1, 2)]


def _label_to_seq(session: Session, candidates: list[Candidate]) -> dict[tuple[int, str], int]:
    """(document_id, printed-label key) -> seq, for every paragraph the chunks cover."""
    mapping: dict[tuple[int, str], int] = {}
    for c in candidates:
        rows = session.execute(
            select(Paragraph.seq, Paragraph.label).where(
                Paragraph.document_id == c.document_id,
                Paragraph.seq.between(c.para_seq_start, c.para_seq_end),
            )
        )
        for seq, label in rows:
            if label:
                mapping.setdefault((c.document_id, para_key(label)), seq)
    return mapping


def build_sources(session: Session, candidates: list[Candidate]) -> dict[str, CaseSource]:
    """Retrieved chunks -> {"D1": CaseSource, ...}, cases in order of their best chunk."""
    doc_ids = list(dict.fromkeys(c.document_id for c in candidates))
    docs = {d.id: d for d in session.scalars(select(Document).where(Document.id.in_(doc_ids)))}
    label_seq = _label_to_seq(session, candidates)

    cases: dict[str, CaseSource] = {}
    by_doc: dict[int, CaseSource] = {}
    for i, doc_id in enumerate(doc_ids, start=1):
        doc = docs[doc_id]
        scores = [c.rerank_score for c in candidates if c.document_id == doc_id and c.rerank_score is not None]
        case = CaseSource(
            case_ref=f"D{i}",
            document_id=doc_id,
            title=doc.title or "(untitled)",
            court=doc.court,
            year=doc.decision_date.year if doc.decision_date else None,
            outcome=doc.outcome,
            citations=doc.citations or [],
            best_score=max(scores) if scores else None,
        )
        cases[case.case_ref] = by_doc[doc_id] = case

    pieces: dict[int, list[SourcePara]] = {doc_id: [] for doc_id in doc_ids}
    for c in candidates:
        for marker, text in split_paragraphs(c.text):
            key = para_key(marker)
            if marker.startswith("P"):
                label, seq = None, int(marker[1:])
            else:
                label, seq = marker[1:].strip(), label_seq.get((c.document_id, key))
            pieces[c.document_id].append(SourcePara(key=key, marker=f"[{marker}]", label=label, seq=seq, text=text,
                                                    section_type=c.section_type, chunk_id=c.chunk_id))

    for doc_id, paras in pieces.items():
        case = by_doc[doc_id]
        # Reading order; a paragraph whose seq is unknown keeps its place at the end.
        for p in sorted(paras, key=lambda p: (p.seq is None, p.seq or 0)):
            if p.key in case.paras:  # a long paragraph split across chunks: join the pieces
                if p.text not in case.paras[p.key].text:
                    case.paras[p.key].text += " " + p.text
            else:
                case.paras[p.key] = p
    return cases

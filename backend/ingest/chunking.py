"""Group paragraphs into retrieval chunks.

Rules (docs/ARCHITECTURE.md §5):
- only consecutive paragraphs of the SAME section go together
- a paragraph is never split across chunks, EXCEPT one that alone exceeds
  CHUNK_MAX_TOKENS (e.g. garbled OCR, which costs many tokens per word): it is cut
  at sentence boundaries into several chunks that all point to the same paragraph
- aim for CHUNK_TARGET_TOKENS, never exceed CHUNK_MAX_TOKENS
- `header` paragraphs are never chunked (decision D-015)

Each paragraph inside a chunk is prefixed with its marker, "[¶12]" for a printed
paragraph number or "[P7]" for our own passage number, so the LLM can cite it.
"""

from collections.abc import Callable
from dataclasses import dataclass

NOT_CHUNKED = {"header"}


@dataclass
class ParaRecord:
    seq: int
    label: str | None
    section_type: str
    page: int | None
    text: str

    @property
    def marker(self) -> str:
        return f"[¶{self.label}]" if self.label else f"[P{self.seq}]"


@dataclass
class ChunkSpec:
    section_type: str
    para_seq_start: int
    para_seq_end: int
    text: str
    token_count: int


def build_chunks(
    paragraphs: list[ParaRecord],
    count_tokens: Callable[[str], int],
    target_tokens: int,
    max_tokens: int,
) -> list[ChunkSpec]:
    chunks: list[ChunkSpec] = []
    current: list[ParaRecord] = []
    current_tokens = 0

    def flush() -> None:
        nonlocal current, current_tokens
        if current:
            text = " ".join(f"{p.marker} {p.text}" for p in current)
            chunks.append(
                ChunkSpec(
                    section_type=current[0].section_type,
                    para_seq_start=current[0].seq,
                    para_seq_end=current[-1].seq,
                    text=text,
                    token_count=count_tokens(text),
                )
            )
        current, current_tokens = [], 0

    for para in paragraphs:
        if para.section_type in NOT_CHUNKED:
            flush()
            continue
        tokens = count_tokens(f"{para.marker} {para.text}")
        if tokens > max_tokens:
            flush()
            chunks.extend(_split_oversized(para, count_tokens, max_tokens))
            continue
        section_changed = bool(current) and para.section_type != current[0].section_type
        too_big = bool(current) and (
            current_tokens + tokens > max_tokens or current_tokens >= target_tokens
        )
        if section_changed or too_big:
            flush()
        current.append(para)
        current_tokens += tokens
    flush()
    return chunks


def _split_oversized(para: ParaRecord, count_tokens: Callable[[str], int], max_tokens: int) -> list[ChunkSpec]:
    """Cut one over-long paragraph into chunks of whole sentences, each within max_tokens."""
    from ingest.paragraphs import split_sentences

    pieces: list[str] = []
    current = ""
    for sentence in split_sentences(para.text):
        candidate = f"{current} {sentence}".strip()
        if current and count_tokens(f"{para.marker} {candidate}") > max_tokens:
            pieces.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        pieces.append(current)

    out = []
    for piece in pieces:
        for part in _split_by_words(f"{para.marker} {piece}", count_tokens, max_tokens):
            if not part.startswith(para.marker):
                part = f"{para.marker} {part}"
            out.append(ChunkSpec(para.section_type, para.seq, para.seq, part, count_tokens(part)))
    return out


def _split_by_words(text: str, count_tokens: Callable[[str], int], max_tokens: int) -> list[str]:
    """Last resort for a single 'sentence' that is still too long (tables, lists with no full stops):
    cut it into word windows that each fit within max_tokens."""
    if count_tokens(text) <= max_tokens:
        return [text]
    words = text.split()
    parts: list[str] = []
    start = 0
    # Start with a window guess from the average tokens per word, then shrink until it fits.
    window = max(1, int(len(words) * max_tokens / count_tokens(text) * 0.9))
    while start < len(words):
        size = window
        # leave a few tokens for the paragraph marker that gets re-added in front
        while size > 1 and count_tokens(" ".join(words[start : start + size])) > max_tokens - 8:
            size = max(1, int(size * 0.85))
        parts.append(" ".join(words[start : start + size]))
        start += size
    return parts

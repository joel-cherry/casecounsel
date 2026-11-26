"""Text quality checks: is this real English prose, or noise?

Two uses:

1. `quality_score(text)`: share of lower-case words that are dictionary words.
   Used to skip Supreme Court OCR rows that are too garbled (D-023).
2. `chunk_noise(text)`: decides whether a chunk should be *searchable* (D-031).
   Returns None for normal text, or a reason:
   - "garbled": control characters from broken PDF fonts, legacy-font Hindi
     ("x;k gS \\ 4- D;k oknh"), or OCR soup. Few real words.
   - "boilerplate": mostly ALL-CAPS text, i.e. party name/address lists, exhibit
     appendices and cause titles. It isn't legal reasoning, and it's personal data.

Noise chunks stay in the database (the case viewer shows the full judgment),
but retrieval never returns them and ingestion doesn't embed them.
"""

import re
from functools import lru_cache
from pathlib import Path

from core.config import settings


@lru_cache(maxsize=1)
def _dictionary() -> frozenset[str]:
    path = Path("/usr/share/dict/words")  # from the `wamerican` package (see Dockerfile)
    if not path.exists():
        return frozenset()
    return frozenset(w.strip().lower() for w in path.read_text(errors="ignore").splitlines())


# Common legal words that general dictionaries can miss.
LEGAL_WORDS = frozenset(
    "appellant appellants respondent respondents petitioner petitioners counsel learned "
    "judgment judgments impugned tribunal sec ss hon'ble cr crl vs ibid supra viz inter alia "
    "proviso enactment adjudication interlocutory mesne res judicata decree decreed".split()
)

LOWER_WORD_RE = re.compile(r"[A-Za-z][a-z]{2,}")
WORD_RE = re.compile(r"[A-Za-z]{3,}")
CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
MARKER_RE = re.compile(r"\[(?:¶[^\]]*|P\d+)\]")  # our [¶12] / [P7] paragraph markers


def _is_word(token: str) -> bool:
    token = token.lower()
    return token in _dictionary() or token in LEGAL_WORDS


def quality_score(text: str) -> float:
    """Share of lower-case word tokens (3+ letters) that are real English words.

    Clean prose scores ~0.95; badly garbled OCR falls below ~0.8. Returns 1.0 if
    the word list isn't installed (e.g. running outside Docker), so nothing is dropped.
    """
    if not _dictionary():
        return 1.0
    tokens = [t for t in LOWER_WORD_RE.findall(text) if not t[0].isupper()]
    if not tokens:
        return 0.0
    return sum(1 for t in tokens if _is_word(t)) / len(tokens)


def chunk_noise(text: str) -> str | None:
    """None if the chunk is searchable prose, else "garbled" or "boilerplate".

    Thresholds (NOISE_MIN_WORD_SHARE, NOISE_MAX_CAPS_SHARE in .env) were chosen
    by reading samples on either side of them; see D-031.
    """
    if not _dictionary():
        return None  # can't judge without the word list
    text = MARKER_RE.sub(" ", text)
    tokens = WORD_RE.findall(text)
    if not tokens or len(CONTROL_CHAR_RE.findall(text)) > 0.01 * len(text):
        return "garbled"
    word_share = sum(1 for t in tokens if _is_word(t)) / len(tokens)
    if word_share < settings.noise_min_word_share:
        return "garbled"
    caps_share = sum(1 for t in tokens if t.isupper()) / len(tokens)
    if caps_share > settings.noise_max_caps_share:
        return "boilerplate"
    return None

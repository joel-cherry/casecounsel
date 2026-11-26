"""Split judgment text (which has no line breaks) into paragraphs.

Strategy (decision D-014):
1. Find every "N. " or "N) " followed by a capital letter: candidate paragraph numbers.
2. Keep the longest run that counts up by one (1, 2, 3, ...). False candidates
   like "Section 3. The" or a numbered list of respondents can't form a long
   run with the real paragraphs, so they drop out.
3. Sanity-check the run: its paragraphs must not be tiny (a numbered *list* of
   999 connected cases is not 999 paragraphs), and the header before paragraph 1
   must not swallow most of the judgment. If the check fails, discard that run
   and try the next best one (up to 5 tries).
4. If an accepted run is long enough (PARA_MIN_CHAIN, default 5), use it: text
   before paragraph 1 is the *header*, and each paragraph keeps its printed number.
5. Otherwise split into passages of a few sentences, numbered by position.

Page markers (⟦p12⟧) left by the cleaners give each paragraph its page number
and are removed from the paragraph text.
"""

import re
from dataclasses import dataclass

from ingest.clean import PAGE_MARK_RE, normalise_whitespace

# "12. The" / "12) The" (Gauhati style) / "12. (i)" / '12. "Whether' — the number must stand alone.
CANDIDATE_RE = re.compile(r"(?<!\S)(\d{1,3})[.)]\s+(?=[A-Z“\"‘'(\[])")

MIN_MEDIAN_PARA_WORDS = 12  # a run of shorter "paragraphs" is a list, not the judgment's paragraphs
MAX_HEADER_SHARE = 0.5  # the header before paragraph 1 may not be more than half the text
RUN_ATTEMPTS = 5

# Words where a full stop does NOT end a sentence (compared in lower case).
ABBREVIATIONS = set(
    (
        "mr mrs ms dr hon'ble sri shri smt kum no nos sec secs s ss art arts cl "
        "vs v rs ltd co corp pvt govt dept addl asst spl crl cr civ misc ors anr "
        "jr sr st hon etc i.e e.g viz cf p pp para paras vol j jj c.j cj i.p.c ipc cr.p.c crpc "
        "inc bros mt prof capt col gen lt sgt"
    ).split()
)
# Possible sentence end: . ? or ! (maybe a closing quote), a space, then a capital/quote/bracket.
SENTENCE_END_RE = re.compile(r"[.?!][\"”’']?\s+(?=[A-Z“\"‘(\[])")
WORD_BEFORE_RE = re.compile(r"([\w.'’]+)$")

PASSAGE_MIN_WORDS = 120
PASSAGE_MAX_WORDS = 200
PARA_SPLIT_WORDS = 330  # ~450 tokens: longer numbered paragraphs become 12 (a), 12 (b)

# Markers that end the header when there is no numbered paragraph 1 to anchor on.
BODY_MARKER_RE = re.compile(
    r"(?<!\S)(?:J\s?U\s?D\s?G\s?M\s?E\s?N\s?T|JUDGEMENT|O\s?R\s?D\s?E\s?R|"
    r"CAV JUDGMENT|ORAL JUDGMENT|COMMON (?:JUDGMENT|ORDER))(?!\w)"
)


@dataclass
class Para:
    text: str
    label: str | None  # printed number ("12", "12 (a)") or None for our own passages
    page: int | None = None


@dataclass
class SplitResult:
    header: str
    paragraphs: list[Para]
    numbered: bool


# ------------------------------------------------------------------ numbered runs


def find_numbered_run(text: str, skip: set[int] | None = None) -> list[tuple[int, int]]:
    """Return [(number, char_position), ...] of the best 1, 2, 3, ... run.

    Longest run wins; on a tie the run that starts later wins (the real
    paragraphs come after numbered lists of parties in the header).
    `skip` holds candidate positions to ignore (from runs already rejected).
    """
    skip = skip or set()
    candidates = [(int(m.group(1)), m.start()) for m in CANDIDATE_RE.finditer(text) if m.start() not in skip]

    # For each candidate i, remember the best run that ENDS at i:
    #   length[i]  how many paragraphs in the run (0 = no run reaches here)
    #   start[i]   character position where that run begins
    #   prev[i]    index of the previous paragraph in the run
    length = [0] * len(candidates)
    start = [0] * len(candidates)
    prev: list[int | None] = [None] * len(candidates)
    # best_ending[n] = index of the best run seen so far that ends at number n (keeps this linear).
    best_ending: dict[int, int] = {}

    for i, (num, pos) in enumerate(candidates):
        if num == 1:
            length[i], start[i] = 1, pos
        elif num - 1 in best_ending:
            # Extend the best earlier run that ended at number num-1.
            j = best_ending[num - 1]
            length[i], start[i], prev[i] = length[j] + 1, start[j], j
        else:
            continue
        current = best_ending.get(num)
        if current is None or (length[i], start[i]) > (length[current], start[current]):
            best_ending[num] = i

    if not candidates or max(length) == 0:
        return []
    last = max(range(len(candidates)), key=lambda i: (length[i], start[i]))

    run = []
    i: int | None = last
    while i is not None:
        run.append(candidates[i])
        i = prev[i]
    return list(reversed(run))


def _run_is_plausible(text: str, run: list[tuple[int, int]]) -> bool:
    """Reject numbered lists and runs that leave most of the judgment in the header."""
    if run[0][1] > MAX_HEADER_SHARE * len(text):
        return False
    sizes = sorted(
        len(text[pos : (run[k + 1][1] if k + 1 < len(run) else len(text))].split())
        for k, (_, pos) in enumerate(run)
    )
    return sizes[len(sizes) // 2] >= MIN_MEDIAN_PARA_WORDS


def best_plausible_run(text: str, min_run: int) -> list[tuple[int, int]]:
    """The longest plausible numbered run, or [] if none of the top few qualifies."""
    rejected: set[int] = set()
    for _ in range(RUN_ATTEMPTS):
        run = find_numbered_run(text, rejected)
        if len(run) < min_run:
            return []
        if _run_is_plausible(text, run):
            return run
        rejected.update(pos for _, pos in run)
    return []


# ------------------------------------------------------------------ passages


def _is_real_sentence_end(text: str, dot_pos: int) -> bool:
    """False if the word before the full stop is an abbreviation or an initial ("S.", "Mr.")."""
    if text[dot_pos] != ".":
        return True  # ? and ! always end a sentence
    m = WORD_BEFORE_RE.search(text, 0, dot_pos)
    if not m:
        return True
    word = m.group(1).lower().rstrip(".")
    if len(word) == 1 and word.isalpha():  # initials like "R. S. Naik"
        return False
    return word not in ABBREVIATIONS


def split_sentences(text: str) -> list[str]:
    parts = []
    last = 0
    for m in SENTENCE_END_RE.finditer(text):
        if not _is_real_sentence_end(text, m.start()):
            continue
        parts.append(text[last : m.end()].strip())
        last = m.end()
    parts.append(text[last:].strip())
    return [p for p in parts if p]


def group_sentences(text: str, min_words: int, max_words: int) -> list[str]:
    """Join sentences into chunks of roughly min..max words."""
    groups: list[str] = []
    current: list[str] = []
    count = 0
    for sentence in split_sentences(text):
        words = len(sentence.split())
        if current and count + words > max_words and count >= min_words:
            groups.append(" ".join(current))
            current, count = [], 0
        current.append(sentence)
        count += words
    if current:
        # Merge a short tail into the previous group instead of leaving a stub.
        if groups and count < min_words // 2:
            groups[-1] += " " + " ".join(current)
        else:
            groups.append(" ".join(current))
    return groups


# ------------------------------------------------------------------ pages


def _assign_pages(pieces: list[tuple[str, str | None]], start_page: int | None) -> tuple[list[Para], int | None]:
    """Strip ⟦pN⟧ markers from each piece and record the page each piece starts on."""
    page = start_page
    paras: list[Para] = []
    for raw, label in pieces:
        leading = PAGE_MARK_RE.match(raw.lstrip())
        if leading:  # a page break right at the start: the paragraph begins on the new page
            page = int(leading.group(1))
        para_page = page
        for m in PAGE_MARK_RE.finditer(raw):
            page = int(m.group(1))
        text = normalise_whitespace(PAGE_MARK_RE.sub(" ", raw))
        if text:
            paras.append(Para(text=text, label=label, page=para_page))
    return paras, page


# ------------------------------------------------------------------ main entry


def split_passages(text: str, start_page: int | None = None) -> tuple[list[Para], int | None]:
    """Unnumbered text -> passages of ~120-200 words (label=None)."""
    groups = group_sentences(text, PASSAGE_MIN_WORDS, PASSAGE_MAX_WORDS)
    return _assign_pages([(g, None) for g in groups], start_page)


def _split_long(text: str, label: str) -> list[tuple[str, str]]:
    """Split an over-long numbered paragraph into 12 (a), 12 (b), ..."""
    if len(text.split()) <= PARA_SPLIT_WORDS:
        return [(text, label)]
    groups = group_sentences(text, PARA_SPLIT_WORDS // 2, PARA_SPLIT_WORDS)
    if len(groups) == 1:
        return [(text, label)]
    return [(g, f"{label} ({_letters(i)})") for i, g in enumerate(groups)]


def _letters(i: int) -> str:
    """0 -> 'a', 25 -> 'z', 26 -> 'aa', 27 -> 'ab', ... (never runs out, so no text is dropped)."""
    out = ""
    i += 1
    while i:
        i, rem = divmod(i - 1, 26)
        out = chr(ord("a") + rem) + out
    return out


def split_judgment(text: str, min_run: int = 5, start_page: int | None = None) -> SplitResult:
    """Split a cleaned judgment into header + paragraphs."""
    run = best_plausible_run(text, min_run)
    numbered = bool(run)

    if numbered:
        header_raw = text[: run[0][1]]
    else:
        # No trustworthy numbering: the header ends at a JUDGMENT/ORDER marker in the first 30%.
        marker = BODY_MARKER_RE.search(text, 0, int(len(text) * 0.3))
        header_raw = text[: marker.start()] if marker else ""

    header_paras, page = _assign_pages([(header_raw, None)], start_page)
    header = header_paras[0].text if header_paras else ""

    if numbered:
        pieces: list[tuple[str, str | None]] = []
        for k, (num, pos) in enumerate(run):
            end = run[k + 1][1] if k + 1 < len(run) else len(text)
            body = CANDIDATE_RE.sub("", text[pos:end], count=1)  # drop the leading "12. "
            pieces.extend(_split_long(body, str(num)))
        paras, _ = _assign_pages(pieces, page)
    else:
        paras, _ = split_passages(text[len(header_raw) :], page)

    return SplitResult(header=header, paragraphs=paras, numbered=numbered)

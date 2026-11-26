"""Supreme Court OCR cleanup (docs/ARCHITECTURE.md §5.1, decision D-017).

The dataset's Supreme Court rows are OCR scans of the printed *Supreme Court
Reports* (SCR). Problems this module deals with:

1. Each row covers whole printed pages, so it starts with the *end of the
   previous case* and ends with the *start of the next case*. We find case
   headings ("TITLE v. TITLE  Month DD, YYYY  [JUDGES JJ.]") and keep only ours.
2. Running page heads ("S.C.R. SUPREME COURT REPORTS 747") are removed, but the
   page number is kept as a ⟦p747⟧ marker so citations can say "p. 747".
3. Margin letters ("A B C D E F"), replacement characters and stray punctuation.
4. The reporter's *headnote* (a summary written by the law reporter, not the
   court) is separated from the judgment itself.

It also computes a quality score (share of real English words) used to skip
rows whose OCR is too garbled to be useful.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from ingest.clean import HYPHEN_BREAK_RE, PAGE_MARK_RE, normalise_whitespace, page_mark
from ingest.quality import quality_score

# ------------------------------------------------------------------ CNR

# "1974_3_397_426_EN" -> year 1974, volume 3, pages 397-426, English
# "S_1963_2_542_559_EN" -> the same, in a Supplementary volume
CNR_RE = re.compile(r"^(S_)?(\d{4})_(\d+)_(\d+)_(\d+)_([A-Z]+)$")


@dataclass
class SCRLocation:
    year: int
    volume: int
    first_page: int
    last_page: int
    language: str
    supplementary: bool = False

    @property
    def citation(self) -> str:
        supp = "Supp. " if self.supplementary else ""
        return f"[{self.year}] {supp}{self.volume} SCR {self.first_page}"


def parse_cnr(cnr: str) -> SCRLocation | None:
    m = CNR_RE.match(cnr or "")
    if not m:
        return None
    supp, y, v, p1, p2, lang = m.groups()
    return SCRLocation(int(y), int(v), int(p1), int(p2), lang, supplementary=bool(supp))


# ------------------------------------------------------------------ noise

# Odd pages: "S.C.R. SUPREME COURT REPORTS 747"; even pages: "748 SUPREME COURT REPORTS [1950]"
RUNNING_HEAD_ODD = re.compile(r"S\s?\.\s?C\s?\.\s?R\s?\.?\s+SUPREME\s+COURT\s+REPORTS\s+(\d{1,4})\b")
RUNNING_HEAD_EVEN = re.compile(
    r"\b(\d{1,4})\s+SUPREME\s+COURT\s+REPORTS\s*\[?\s*\d{4}\s*\]?(?:\s*\(?\d\)?)?(?:\s*S\s?\.\s?C\s?\.\s?R\s?\.?)?"
)
RUNNING_HEAD_LEFTOVER = re.compile(r"SUPREME\s+COURT\s+REPORTS")
# Running title in the page margin: "JIWAN SINGH v. RAJENDRA PRASAD (Mathew, J.) 61"
# (short case title + judge in title case + page number). Without this it looks like a new case heading.
RUNNING_TITLE = re.compile(
    r"(?:[A-Z][A-Z.,&'’ ]{2,60}?\s+(?:v|V)\.\s+[A-Z][A-Z.,&'’ ]{2,60}?\s+)?"
    r"\(\s*[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?,?\s+(?:C\s?\.\s?)?J\s?\.?\s*\)\s*(\d{1,4})\b"
)
# Margin line letters printed beside the text: "A B C D E F" (OCR sometimes lower-cases them).
MARGIN_LETTERS = re.compile(r"(?<!\S)(?:[A-Ha-h](?:\s+|$)){3,}")
# Tokens with no letters or digits at all: ". , ~ . ' ,\\"
JUNK_TOKENS = re.compile(r"(?<!\S)[^\w\s⟦⟧]{1,4}(?:\s+[^\w\s⟦⟧]{1,4})+(?!\S)")


def remove_noise(text: str) -> str:
    text = normalise_whitespace(text)
    text = text.replace("�", " ")
    text = RUNNING_HEAD_ODD.sub(lambda m: page_mark(m.group(1)), text)
    text = RUNNING_HEAD_EVEN.sub(lambda m: page_mark(m.group(1)), text)
    text = RUNNING_HEAD_LEFTOVER.sub(" ", text)
    text = RUNNING_TITLE.sub(lambda m: page_mark(m.group(1)), text)
    text = MARGIN_LETTERS.sub(" ", text)
    text = JUNK_TOKENS.sub(" ", text)
    text = HYPHEN_BREAK_RE.sub(r"\1\2", text)
    return normalise_whitespace(text)


# ------------------------------------------------------------------ headings

# Month names in any case ("February" in older volumes, "SEPTEMBER" in the 1990s), with abbreviations.
MONTH = (
    r"(?i:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
# A heading looks like:
#   "TRUSTEES OF PORT OF BOMBAY v. THE PREMIER AUTOMOBILES LTD. February 15, 1974 397. [D. G. PALEKAR, ... JJ.]"
#   TITLE                                                       [date]            [page] [BENCH]
# OCR often garbles it ("v." -> "ll.", "[" -> "f", "]" -> "J"), so we anchor on the
# bench in brackets (cheap to find), then look backwards for the date and title.
#
# Step 1: the bench. Opening "[" may be OCR'd as "(", "{" or a lone "f"/"l";
# closing "]" as "J", "1", "l", ")" or "}".
BENCH_RE = re.compile(
    r"(?:[\[({]|(?<=\s)[fl1|](?=\s))\s*(?P<bench>[A-Z][^\[\](){}]{3,250}?)\s*,?\s*"
    r"(?P<suffix>JJ|C\s?\.\s?J|J)\s*\.?\s*[\]J1l|)}]"
)
# Step 2: in the text just before the bench, an optional date and page number at the end.
TAIL_RE = re.compile(r"(?:(?P<date>" + MONTH + r"\s+\d{1,2}\s*[,.]?\s*\d{4})\.?\s*)?(?:\d{1,4}\s*\.?\s*)?$")
VERSUS_RE = re.compile(r"\s(?:v|V|vs|VS|ll|ti)\.\s|\sVERSUS\s")
PARENTHETICAL_RE = re.compile(r"\([^()]{0,40}\)")
TITLE_LOOKBACK = 300  # characters before the bench searched for the title


@dataclass
class Heading:
    start: int  # where the (trimmed) title begins
    end: int
    title: str
    date: str | None
    bench: str


def _trim_title(raw: str) -> tuple[str, int]:
    """Keep only the trailing run of upper-case words (the title), dropping prose before it.

    Returns (title, number of characters cut from the left).
    """
    # "(And Other Cases)" is part of many titles; blank it out (same length) so it can't stop the scan.
    raw = PARENTHETICAL_RE.sub(lambda m: "X" * len(m.group(0)), raw).replace(" X", " X")
    tokens = raw.split(" ")
    keep = len(tokens)
    for i in range(len(tokens) - 1, -1, -1):
        tok = tokens[i]
        lowers = sum(c.islower() for c in tok)
        if lowers >= 2 and len(tok) > 3:  # a normal lower-case word: the title starts after it
            break
        keep = i
    title = " ".join(tokens[keep:]).strip(" .,;:-")
    return title, len(raw) - len(" ".join(tokens[keep:]))


def find_headings(text: str) -> list[Heading]:
    """All case headings in the text, in order of position."""
    headings: list[Heading] = []
    for b in BENCH_RE.finditer(text):
        window_start = max(0, b.start() - TITLE_LOOKBACK)
        before = text[window_start : b.start()]
        tail = TAIL_RE.search(before)
        title_raw = before[: tail.start()].rstrip()
        _, cut = _trim_title(title_raw)
        start = window_start + cut
        title = strip_title(text[start : window_start + len(title_raw)])

        date = tail.group("date")
        bench = b.group("bench")
        multi_judge = b.group("suffix") != "J"
        # Accept only heading-like matches: enough capitals, and at least one strong signal.
        if len(title) < 5 or sum(c.isupper() for c in title) < 5:
            continue
        # Real headings print judges in CAPITALS; "(Mathew, J.)" in title case is a running head.
        letters = [c for c in bench if c.isalpha()]
        if not letters or sum(c.isupper() for c in letters) / len(letters) < 0.6:
            continue
        if not (date or multi_judge or VERSUS_RE.search(f" {title} ")):
            continue
        if headings and abs(start - headings[-1].start) < 50:
            continue
        headings.append(Heading(start, b.end(), title, date, bench))
    return headings


# A word that can start a case title: ALL CAPS, 2+ letters ("RAMDEO", "DR.", "S.S.", "M/S.").
TITLE_START_WORD = re.compile(r"[A-Z][A-Z.&'/@!-]*[A-Z.][,]?")  # "!" is a common OCR misread of "I"
NOT_TITLE_START = {"OF", "AND", "V.", "VS.", "S.C.R.", "S.C.R", "SCR"}  # SCR = running page head
TRAILING_DATE_RE = re.compile(r"\s+" + MONTH + r"\s+\d.*$")
TRAILING_OPEN_BRACKET_RE = re.compile(r"\s*[\[(][^\])]{0,4}$")  # "... STATE OF BOMBAY [1"


def strip_title(raw: str) -> str:
    """Clean a heading title: drop page markers and the OCR debris around it.

    "• A 8 226 HIND OVERSEAS PRIVATE LIMITED v. ..." -> "HIND OVERSEAS PRIVATE LIMITED v. ..."
    "UNION OF INDIA AND ORS. v S.L.ABBAS APRIL 27, 1993 __" -> "UNION OF INDIA AND ORS. v S.L.ABBAS"
    """
    edge_chars = " .,;:-'\"·_~"
    words = normalise_whitespace(PAGE_MARK_RE.sub(" ", raw)).split()
    original = " ".join(words).strip(edge_chars)
    while words and (not TITLE_START_WORD.fullmatch(words[0]) or words[0] in NOT_TITLE_START):
        words.pop(0)  # page numbers, margin letters, bullets, stray lower-case OCR fragments
    title = " ".join(words)
    title = TRAILING_DATE_RE.sub("", title)
    title = TRAILING_OPEN_BRACKET_RE.sub("", title)
    return title.strip(edge_chars) or original  # never turn a (bad) title into no title


# Where the judgment proper begins (after the headnote). Examples:
#   "The Judgment of the Court was delivered by MATHEW, J.-This is an appeal"
#   "The following Judgment of the Court was delivered by . IMAM J.-In this appeal"
#   "SARKAR, J.-In this case"   /   "JUDGMENT"
JUDGMENT_START_RE = re.compile(
    r"(?:The\s+)?(?:following\s+)?[JI]\s?udgm?ents?\s+of\s+the\s+Court\s+(?:was|were)\s+delivered\s+by"
    r"|(?:The\s+)?following\s+[JI]\s?udgm?ents?\s+(?:was|were)\s+delivered"
    r"|(?<!\S)J\s?U\s?D\s?G\s?M\s?E\s?N\s?T\b"
    r"|(?<!\S)[A-Z][A-Z .]{2,40},?\s+(?:C\s?\.\s?)?J\s?\.\s*[-—–~:]"
)
# The counsel/jurisdiction block between headnote and judgment.
JURISDICTION_RE = re.compile(r"(?:CIVIL|CRIMINAL|ORIGINAL)\s+(?:APPELLATE\s+)?JURISDICTION")

# "Appeal dismissed." / "the appeals are accordingly dismissed" / "Appeals 'dismissed." (OCR quote)
OUTCOME_RE = re.compile(
    r"(Appeals?|Petitions?|Writ\s+Petitions?|Applications?)\W+(?:\w+\W+){0,3}?"
    r"(partly\s+allowed|allowed\s+in\s+part|allowed|dismissed|disposed\s+of)",
    re.I,
)

BENCH_SPLIT_RE = re.compile(r",|\band\b|\bAND\b")


@dataclass
class SCParsed:
    """Result of cleaning one Supreme Court row."""

    segments: list[tuple[str, str]] = field(default_factory=list)  # (section_type, text)
    title: str | None = None
    decision_date: date | None = None
    judges: list[str] = field(default_factory=list)
    citation: str | None = None
    outcome: str | None = None
    first_page: int | None = None  # first printed page of the report (from the CNR)
    start_page: int | None = None  # page on which our trimmed text starts
    boundary_uncertain: bool = False
    judgment_found: bool = False  # True if we could tell where the headnote ends and the judgment begins
    quality: float = 0.0


def _parse_date(raw: str | None) -> date | None:
    """ "February 3, 1969" / "SEPTEMBER 29, 1994" / "Sept. 3 1969" -> date."""
    if not raw:
        return None
    m = re.match(r"\s*([A-Za-z]+)\.?\s+(\d{1,2})\s*[,.]?\s*(\d{4})", raw)
    if not m:
        return None
    month, day, year = m.group(1)[:3].title(), m.group(2), m.group(3)
    try:
        return datetime.strptime(f"{month} {day} {year}", "%b %d %Y").date()
    except ValueError:
        return None


# Dates written anywhere before the judgment: "OCTOBER 27, 1988" or the older "1959. April 21."
MDY_DATE_RE = re.compile(r"(" + MONTH + r")\s+(\d{1,2})\s*[,.]?\s*(\d{4})\b")
YMD_DATE_RE = re.compile(r"\b(\d{4})\s*[.,]?\s*(" + MONTH + r")\s+(\d{1,2})\b")


def _fallback_date(text: str, report_year: int) -> date | None:
    """Find the decision date when the heading didn't give one.

    Two reasons it can be missing: OCR leaves a stray margin letter between the
    date and the bench ("OCTOBER 27, 1988 B [G.L. OZA ..."), or the report is an
    old one that prints the date just before the judgment ("1959. April 21. The
    Judgment of the Court was delivered by ...").
    A case is reported in the same year it was decided or the next one, so dates
    from other years (e.g. "On May 9, 1952" in the facts) are ignored.
    """
    for pattern, order in ((MDY_DATE_RE, "mdy"), (YMD_DATE_RE, "ymd")):
        for m in pattern.finditer(text):
            month, day, year = (m.group(1), m.group(2), m.group(3)) if order == "mdy" else m.group(2, 3, 1)
            found = _parse_date(f"{month} {day}, {year}")
            if found and report_year - 1 <= found.year <= report_year:
                return found
    return None


def _judges(bench: str) -> list[str]:
    names = [n.strip(" .") for n in BENCH_SPLIT_RE.split(bench)]
    return [n for n in names if len(n) > 3]


def _outcome(text: str) -> str | None:
    tail = text[-1500:]
    matches = list(OUTCOME_RE.finditer(tail))
    if not matches:
        return None
    verb = matches[-1].group(2).lower()
    if "part" in verb:
        return "partly_allowed"
    if verb.startswith("disposed"):
        return "disposed"
    return verb  # allowed | dismissed


# ------------------------------------------------------------------ main entry


def parse_sc(raw_text: str, cnr: str) -> SCParsed:
    """Clean one SC row and split it into header / headnote / judgment segments."""
    loc = parse_cnr(cnr)
    result = SCParsed(citation=loc.citation if loc else None, first_page=loc.first_page if loc else None)

    text = remove_noise(raw_text)
    result.quality = quality_score(PAGE_MARK_RE.sub(" ", text))

    # 1. Find our case's boundaries using headings.
    headings = find_headings(text)
    own = headings[0] if headings and headings[0].start < 0.5 * len(text) else None
    if own is None:
        result.boundary_uncertain = True
        start = 0
        end = headings[0].start if headings else len(text)
    else:
        start = own.start
        later = [h for h in headings[1:] if h.start > own.end + 500]
        end = later[0].start if later else len(text)
        result.title = own.title
        result.decision_date = _parse_date(own.date)
        result.judges = _judges(own.bench)

    # The page our slice starts on: the last page marker before `start`, else the first printed page.
    marks_before = [m for m in PAGE_MARK_RE.finditer(text) if m.start() <= start]
    result.start_page = int(marks_before[-1].group(1)) if marks_before else (loc.first_page if loc else None)
    body = text[start:end]
    heading_end = (own.end - start) if own else 0

    # 2. Split: heading -> header, headnote, jurisdiction block -> header, judgment.
    judgment_m = JUDGMENT_START_RE.search(body, heading_end)
    jurisdiction_m = JURISDICTION_RE.search(body, heading_end)
    segments: list[tuple[str, str]] = []
    if heading_end:
        segments.append(("header", body[:heading_end]))
    result.judgment_found = judgment_m is not None
    if result.decision_date is None and loc:
        before_judgment = body[: judgment_m.start() + 100] if judgment_m else body[:4000]
        result.decision_date = _fallback_date(before_judgment, loc.year)
    if judgment_m:
        headnote_end = judgment_m.start()
        if jurisdiction_m and jurisdiction_m.start() < judgment_m.start():
            headnote_end = jurisdiction_m.start()
            segments.append(("headnote", body[heading_end:headnote_end]))
            segments.append(("header", body[headnote_end : judgment_m.start()]))
        else:
            segments.append(("headnote", body[heading_end:headnote_end]))
        segments.append(("judgment", body[judgment_m.start() :]))
    else:
        # No clear judgment start: treat everything as judgment rather than risk
        # presenting the court's words as a headnote (or vice versa).
        segments.append(("judgment", body[heading_end:]))

    result.segments = [(kind, seg.strip()) for kind, seg in segments if seg.strip()]
    result.outcome = _outcome(body)
    return result

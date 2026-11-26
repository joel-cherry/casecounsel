"""Remove boilerplate from judgment text, keeping page numbers as markers.

The dataset text has no line breaks, so headers and footers appear *inline*,
e.g. "... the petitioner Page No.# 2/10 submitted that ...". Each rule below is
a regex with a real example from the data (also used in tests/test_clean.py).

Page numbers are not thrown away: wherever a page break is detected we leave a
marker like ⟦p2⟧ ("page 2 starts here"). The paragraph splitter later turns
these into `paragraphs.page_start` and removes them from the text.
"""

import os
import re
from collections import Counter
from itertools import combinations

PAGE_MARK = "⟦p{}⟧"
PAGE_MARK_RE = re.compile(r"⟦p(\d+)⟧")


def page_mark(page: int | str) -> str:
    return f" {PAGE_MARK.format(int(page))} "


# Rules that delete text outright. (pattern, example it removes)
REMOVE_RULES: list[tuple[re.Pattern, str]] = [
    # Karnataka: "Digitally signed by D K BHASKAR Location: High Court of Karnataka"
    # (signer names are in capitals; an optional "Date: 2023.01.03 10:15:31 +05'30'" may follow)
    (
        re.compile(
            r"Digitally signed by\s+[A-Z][A-Z .]{1,60}"
            r"(?:\s*Date:\s*[\d.]+\s+[\d:]+\s*[+\-]?[\d']*)?"
            r"(?:\s*Location:\s*High Court of [A-Z][a-z]+(?: (?:and )?[A-Z][a-z]+)?)?"
        ),
        "Digitally signed by D K BHASKAR Location: High Court of Karnataka",
    ),
    (re.compile(r"Signature Not Verified", re.I), "Signature Not Verified"),
    # Patna trailers: "AFR/NAFR NAFR CAV DATE NA Uploading Date 30.08.2023 Transmission Date NA"
    (re.compile(r"AFR\s*/\s*NAFR\s+N?A\.?F\.?R\.?"), "AFR/NAFR NAFR"),
    (re.compile(r"CAV DATE\s+(?:NA|N/A|\d{2}[./-]\d{2}[./-]\d{4})"), "CAV DATE NA"),
    (re.compile(r"Uploading Date\s+(?:NA|N/A|\d{2}[./-]\d{2}[./-]\d{4})"), "Uploading Date 30.08.2023"),
    (re.compile(r"Transmission Date\s+(?:NA|N/A|\d{2}[./-]\d{2}[./-]\d{4})"), "Transmission Date NA"),
    (re.compile(r"Comparing Assistant"), "Comparing Assistant"),
    # Separator rules: "==========", "----------", "__________"
    (re.compile(r"[=]{3,}|[-]{5,}|[_]{5,}|[*]{5,}"), "======"),
]

# Rules that mark a page break. The first group must be the page number.
PAGE_RULES: list[tuple[re.Pattern, str]] = [
    # Gauhati: "Page No.# 2/10"
    (re.compile(r"Page\s*No\.?\s*#?\s*(\d{1,3})\s*/\s*\d{1,3}"), "Page No.# 2/10"),
    # Patna: "Patna High Court CWJC No.9772 of 2023 dt.24-08-2023 2/14"
    (
        re.compile(r"Patna High Court\s+.{3,80}?\s+dt\.\s*\d{2}-\d{2}-\d{4}\s+(\d{1,3})\s*/\s*\d{1,3}"),
        "Patna High Court CWJC No.9772 of 2023 dt.24-08-2023 2/14",
    ),
]

# Karnataka-style running header: "- 13 - CRL.A No. 354 of 2017". The part after
# "- 13 -" (the case number) is learned per document, see _remove_dash_headers.
DASH_PAGE_RE = re.compile(r"(?<!\S)-\s*(\d{1,3})\s*-\s+")

# A line-break hyphen inside a word: "proceed- ings" -> "proceedings".
HYPHEN_BREAK_RE = re.compile(r"\b([a-z]{2,})-\s+(?!and\b|or\b|to\b)([a-z]{2,})\b")


def _remove_dash_headers(text: str) -> str:
    """Turn "- 13 - CRL.A No. 354 of 2017 " into a page marker.

    We only trust it when the same text follows the "- n -" at least twice,
    which is what a running header looks like.
    """
    matches = list(DASH_PAGE_RE.finditer(text))
    if len(matches) < 2:
        return text
    # The header is the text that two "- n -" occurrences have in common at the start,
    # e.g. "CRL.A No. 354 of 2017 THIS..." and "CRL.A No. 354 of 2017 that..." share "CRL.A No. 354 of 2017".
    followers = [text[m.end() : m.end() + 60] for m in matches[:30]]
    shared: Counter[str] = Counter()
    for a, b in combinations(followers, 2):
        prefix = os.path.commonprefix([a, b])
        if not prefix.endswith(" "):  # cut back to a whole word
            prefix = prefix[: prefix.rfind(" ") + 1]
        if len(prefix.strip()) >= 6:
            shared[prefix.strip()] += 1
    if not shared:
        return text
    header = shared.most_common(1)[0][0]
    pattern = re.compile(r"(?<!\S)-\s*(\d{1,3})\s*-\s+" + re.escape(header))
    return pattern.sub(lambda m: page_mark(m.group(1)), text)


def normalise_whitespace(text: str) -> str:
    text = text.replace(" ", " ").replace("﻿", "")
    return re.sub(r"\s+", " ", text).strip()


def clean_text(text: str) -> str:
    """Generic cleaning for High Court judgments and uploads."""
    text = normalise_whitespace(text)
    for pattern, _example in PAGE_RULES:
        text = pattern.sub(lambda m: page_mark(m.group(1)), text)
    text = _remove_dash_headers(text)
    for pattern, _example in REMOVE_RULES:
        text = pattern.sub(" ", text)
    text = HYPHEN_BREAK_RE.sub(r"\1\2", text)
    return normalise_whitespace(text)


def strip_page_marks(text: str) -> str:
    """Remove page markers (for display text and hashing)."""
    return normalise_whitespace(PAGE_MARK_RE.sub(" ", text))

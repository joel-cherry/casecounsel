"""Label each judgment paragraph: facts / issues / arguments / reasoning / holding / other.

Rule-based, in this order (docs/ARCHITECTURE.md §5):
1. Cue phrases ("learned counsel submitted", "the question that arises", ...).
2. Position: early unlabelled paragraphs lean "facts", late ones "reasoning",
   and the last couple with an outcome phrase are "holding".
3. Smoothing: a lone paragraph whose neighbours agree takes their label.

These labels are a hint for retrieval and display, not a hard filter, so
"good enough" is fine. Header and headnote paragraphs are labelled elsewhere.
"""

import re

CUES: list[tuple[str, re.Pattern]] = [
    (
        "issues",
        re.compile(
            r"\b(?:questions?|issues?|points?)\s+(?:that|which)\s+(?:arises?|falls?|calls?)\s+for"
            r"|\bpoints?\s+for\s+(?:determination|consideration)"
            r"|\bthe\s+(?:short|only|sole|moot)\s+(?:question|issue|point)\b",
            re.I,
        ),
    ),
    (
        "arguments",
        re.compile(
            r"\blearned\s+(?:senior\s+)?(?:counsel|advocate|A\.?P\.?P|P\.?P|G\.?A|A\.?G|Additional)"
            r"|\b(?:submitted|contended|argued|urged)\s+that\b"
            r"|\bsubmissions?\s+(?:made|advanced)|\bit\s+is\s+(?:submitted|contended|argued)\b",
            re.I,
        ),
    ),
    (
        "reasoning",
        re.compile(
            r"\b(?:we|I)\s+(?:are|am)\s+(?:of\s+the\s+)?(?:considered\s+)?(?:view|opinion)"
            r"|\bin\s+(?:our|my)\s+(?:considered\s+)?(?:view|opinion)"
            r"|\bthis\s+court\s+(?:is|finds|has\s+considered)"
            r"|\b(?:having\s+)?(?:heard|considered)\s+the\s+(?:rival\s+)?submissions"
            r"|\b(?:settled|well[- ]settled)\s+(?:law|position|principle)"
            r"|\bwe\s+(?:find|hold|are\s+unable|do\s+not\s+find)\b",
            re.I,
        ),
    ),
    (
        "facts",
        re.compile(
            r"\b(?:brief|relevant|material)\s+facts\b|\bfacts\s+of\s+the\s+case\b"
            r"|\bcase\s+of\s+the\s+prosecution\b|\bF\.?I\.?R\.?\b.*\bregistered\b",
            re.I,
        ),
    ),
]

HOLDING_RE = re.compile(
    r"\b(?:appeal|petition|application|writ\s+petition|revision|suit)s?\s+"
    r"(?:is|are|stands?|is\s+hereby|are\s+hereby)?\s*"
    r"(?:allowed|dismissed|disposed\s+of|partly\s+allowed|rejected|quashed|set\s+aside)"
    r"|\bin\s+the\s+result\b|\bbail\s+is\s+granted\b|\bis\s+hereby\s+(?:quashed|set\s+aside)\b"
    r"|\bO\s?R\s?D\s?E\s?R\b",
    re.I,
)


def _cue_label(text: str) -> str | None:
    for label, pattern in CUES:
        if pattern.search(text):
            return label
    return None


def label_sections(texts: list[str]) -> list[str]:
    """Return one section label per paragraph text."""
    n = len(texts)
    if n == 0:
        return []
    labels: list[str] = []
    for i, text in enumerate(texts):
        position = i / max(n - 1, 1)
        if position >= 0.8 and HOLDING_RE.search(text):
            labels.append("holding")
            continue
        cue = _cue_label(text)
        if cue:
            labels.append(cue)
        elif position < 0.25:
            labels.append("facts")
        elif position > 0.5:
            labels.append("reasoning")
        else:
            labels.append("other")

    # Smoothing: X Y X -> X X X (never overwrite a holding).
    for i in range(1, n - 1):
        if labels[i - 1] == labels[i + 1] != labels[i] and labels[i] != "holding":
            labels[i] = labels[i - 1]
    return labels

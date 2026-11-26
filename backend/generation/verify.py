"""Citation verifier: check every citation against the real text before the user sees it (D-009).

Pure Python, no LLM, so "no hallucinated citations" (NFR-2) is guaranteed by
code, not hoped for from a prompt. Rules (docs/ARCHITECTURE.md §6.6):

for each citation in each claim:
  1. case_ref must be one of the cases we sent              else drop the citation
  2. para must be a paragraph of that case, and
  3. the quote must be (nearly) word-for-word in it. If the paragraph number is
     wrong but the quote is found in *another* retrieved paragraph of the same
     case, the citation is moved there (it's still checked against real text;
     counted as "paras_corrected")                          else drop the citation
  3b. in precedents[].how_decided: a headnote is the reporter's summary, not
      the court, and a citation must come from that same case  else drop the citation
for each claim:
  4. if it lost all its citations -> drop the claim (next_steps written with no
     citations at all are kept, labelled "general guidance")
  5. case names ("X v. Y") and law-report citations (AIR / SCC / SCR / INSC) in
     the claim must match a source case or appear in a cited paragraph  else drop the claim
for each precedent:
  6. its case_ref must be a source case, and it needs at least one surviving
     how_decided claim                                      else drop the precedent
answer:
  7. if answerable=false or no precedents survive -> "low_confidence"

Everything dropped is recorded with a reason (saved with the message, and
counted by the evaluation in milestone 6).
"""

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from generation.schemas import Answer, Claim
from generation.sources import CaseSource, SourcePara, para_key

QUOTE_MIN_SCORE = 90  # rapidfuzz partial_ratio, 0..100
QUOTE_MIN_WORDS = 5  # shorter quotes match too easily to prove anything
CASE_NAME_MIN_SCORE = 80

_WORD = r"[A-Z][\w.&'’@/-]*"
_JOINER = r"(?:of|and|the|for|&)"
_PARTY = rf"{_WORD}(?:\s+(?:{_WORD}|{_JOINER})){{0,7}}"
CASE_NAME_RE = re.compile(rf"\b({_PARTY})\s+(?:v\.?|vs\.?|versus)\s+({_PARTY})")
REPORT_CITATION_RE = re.compile(
    r"\(\d{4}\)\s*\d+\s*S\.?C\.?C\.?\s*\d+"  # (2019) 5 SCC 1
    r"|A\.?I\.?R\.?\s*\d{4}\s*[A-Z][A-Za-z.]*\s*\d+"  # AIR 1978 SC 597
    r"|\d{4}\s*INSC\s*\d+"  # 2023 INSC 123
    r"|\[\d{4}\]\s*(?:Supp\.?\s*)?\d*\s*S\.?C\.?R\.?\s*\d+"  # [1963] Supp. 2 SCR 542
    r"|\d{4}\s*SCC\s*OnLine\s*\w+\s*\d+"  # 2021 SCC OnLine SC 123
)


def normalise(text: str) -> str:
    """Lower-case, straight quotes, no paragraph markers or punctuation noise, single spaces."""
    text = re.sub(r"\[(?:¶[^\]]*|P\d+)\]", " ", text)
    text = text.translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-"}))
    text = re.sub(r"[^\w\s'\"-]", " ", text.lower())
    return " ".join(text.split())


def quote_matches(quote: str, paragraph_text: str) -> bool:
    q = normalise(quote)
    if len(q.split()) < QUOTE_MIN_WORDS:
        return False
    return fuzz.partial_ratio(q, normalise(paragraph_text)) >= QUOTE_MIN_SCORE


# ------------------------------------------------------------------ results


@dataclass
class VerifiedCitation:
    case: CaseSource
    para: SourcePara
    quote: str
    corrected: bool = False  # the model named the wrong paragraph; the quote was found in this one


@dataclass
class VerifiedClaim:
    text: str
    citations: list[VerifiedCitation]
    general_guidance: bool = False  # a next step with no source behind it


@dataclass
class VerifiedPrecedent:
    case: CaseSource
    how_decided: list[VerifiedClaim]
    why_relevant: list[VerifiedClaim]


@dataclass
class VerificationResult:
    answerable: bool
    model_confidence: str
    issues: list[VerifiedClaim] = field(default_factory=list)
    precedents: list[VerifiedPrecedent] = field(default_factory=list)
    analysis: list[VerifiedClaim] = field(default_factory=list)
    next_steps: list[VerifiedClaim] = field(default_factory=list)
    dropped: list[dict] = field(default_factory=list)  # {"where", "reason", "text"}
    stats: dict = field(default_factory=dict)

    @property
    def status(self) -> str:
        return "answered" if self.answerable and self.precedents else "low_confidence"


# ------------------------------------------------------------------ the checks


class _Verifier:
    def __init__(self, cases: dict[str, CaseSource]):
        self.cases = {ref.upper(): case for ref, case in cases.items()}
        self.dropped: list[dict] = []
        self.paras_corrected = 0
        self.citations_total = 0
        self.citations_kept = 0
        self.claims_total = 0
        self.claims_kept = 0

    def drop(self, where: str, reason: str, text: str) -> None:
        self.dropped.append({"where": where, "reason": reason, "text": text[:300]})

    def check_claim(
        self, claim: Claim, where: str, *, case_ref: str | None = None, allow_uncited: bool = False
    ) -> VerifiedClaim | None:
        """Rules 1-5 for one claim. `case_ref` is set for a precedent's how_decided claims."""
        self.claims_total += 1
        kept: list[VerifiedCitation] = []
        for i, citation in enumerate(claim.citations):
            self.citations_total += 1
            here = f"{where}.citations[{i}]"
            ref = citation.case_ref.strip().strip("[]").upper()
            case = self.cases.get(ref)
            if case is None:  # rule 1
                self.drop(here, f"unknown case {citation.case_ref!r}", citation.quote)
                continue
            named = case.paras.get(para_key(citation.para))
            if named is not None and quote_matches(citation.quote, named.text):  # rules 2 + 3
                para, corrected = named, False
            else:
                # Wrong paragraph number? Accept only if the quote is in another paragraph of this case.
                para = next((p for p in case.paras.values() if quote_matches(citation.quote, p.text)), None)
                if para is None:
                    reason = (f"paragraph {citation.para!r} is not in {ref}" if named is None
                              else f"quote not found in {ref} {named.marker}")
                    self.drop(here, reason, citation.quote)
                    continue
                corrected = True
            if case_ref is not None:  # rule 3b
                if para.section_type == "headnote":
                    self.drop(here, "a headnote is the reporter's summary, not the court's words", citation.quote)
                    continue
                if ref != case_ref:
                    self.drop(here, f"cites {ref}, but the claim is about {case_ref}", citation.quote)
                    continue
            if corrected:
                self.paras_corrected += 1
            kept.append(VerifiedCitation(case=case, para=para, quote=citation.quote.strip(), corrected=corrected))
            self.citations_kept += 1

        general = False
        if not kept:  # rule 4
            if allow_uncited and not claim.citations:
                general = True
            else:
                reason = "no citations" if not claim.citations else "none of its citations could be verified"
                self.drop(where, reason, claim.text)
                return None

        problem = self.unsupported_reference(claim.text, kept)  # rule 5
        if problem:
            self.drop(where, problem, claim.text)
            return None
        self.claims_kept += 1
        return VerifiedClaim(text=claim.text.strip(), citations=kept, general_guidance=general)

    def unsupported_reference(self, text: str, citations: list[VerifiedCitation]) -> str | None:
        """Rule 5: every case name / report citation must come from the sources."""
        cited_text = normalise(" ".join(c.para.text for c in citations))
        titles = [normalise(case.title) for case in self.cases.values()]
        known_citations = {normalise(c) for case in self.cases.values() for c in case.citations}

        for match in CASE_NAME_RE.finditer(text):
            mention = normalise(match.group(0))
            in_titles = any(
                max(fuzz.partial_ratio(mention, title), fuzz.token_set_ratio(mention, title)) >= CASE_NAME_MIN_SCORE
                for title in titles
            )
            in_cited_text = bool(cited_text) and fuzz.partial_ratio(mention, cited_text) >= QUOTE_MIN_SCORE
            if not (in_titles or in_cited_text):
                return f"mentions a case not in the sources: {match.group(0)!r}"

        for match in REPORT_CITATION_RE.finditer(text):
            ref = normalise(match.group(0))
            if ref not in known_citations and ref not in cited_text:
                return f"cites a law report not in the sources: {match.group(0)!r}"
        return None


def verify_answer(answer: Answer, cases: dict[str, CaseSource]) -> VerificationResult:
    v = _Verifier(cases)
    result = VerificationResult(answerable=answer.answerable, model_confidence=answer.model_confidence)

    def claims(items: list[Claim], where: str, **kwargs) -> list[VerifiedClaim]:
        checked = (v.check_claim(c, f"{where}[{i}]", **kwargs) for i, c in enumerate(items))
        return [c for c in checked if c is not None]

    result.issues = claims(answer.issues, "issues")
    result.analysis = claims(answer.analysis, "analysis")
    result.next_steps = claims(answer.next_steps, "next_steps", allow_uncited=True)

    seen: set[str] = set()
    for i, precedent in enumerate(answer.precedents):
        where = f"precedents[{i}]"
        ref = precedent.case_ref.strip().strip("[]").upper()
        case = v.cases.get(ref)
        if case is None or ref in seen:  # rule 6
            v.drop(where, f"unknown or repeated case ref {precedent.case_ref!r}", "")
            continue
        how = claims(precedent.how_decided, f"{where}.how_decided", case_ref=ref)
        why = claims(precedent.why_relevant, f"{where}.why_relevant")
        if not how:
            v.drop(where, "no verified statement of how the case was decided", case.title)
            continue
        seen.add(ref)
        result.precedents.append(VerifiedPrecedent(case=case, how_decided=how, why_relevant=why))

    result.dropped = v.dropped
    result.stats = {
        "citations_total": v.citations_total,
        "citations_kept": v.citations_kept,
        "paras_corrected": v.paras_corrected,
        "claims_total": v.claims_total,
        "claims_kept": v.claims_kept,
        "precedents_total": len(answer.precedents),
        "precedents_kept": len(result.precedents),
    }
    return result

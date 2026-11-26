"""Metadata for a judgment: from dataset columns where possible, rules otherwise.

Fields and where they come from (docs/ARCHITECTURE.md §5):
- title, judges, decision_date, outcome, case_type   dataset columns (HC)
- court                                              CNR prefix (courts.py)
- parties                                            split the title on " Vs "
- acts_referenced, cases_cited, reportable           regex over the text
- area_of_law                                        keyword rules (+ LLM later, once a key is set)

Every function here is pure (text in, values out), so it's easy to unit test.
"""

import re
from collections import Counter
from datetime import date, datetime

# ------------------------------------------------------------------ title / parties

# "CRL.A/354/2017 of STATE OF KARNATAKA Vs SRI. CHANDRAPPA"
TITLE_RE = re.compile(r"^(?P<case_no>.+?)\s+of\s+(?P<pet>.+?)\s+(?:Vs\.?|VS\.?|v\.|V\.|versus)\s+(?P<resp>.+)$")
# Honorifics stripped from judge names.
HONORIFIC_RE = re.compile(
    r"\b(?:HON'?BLE|HONOURABLE|THE|SHRI|SRI|SMT\.?|MR\.?|MRS\.?|MS\.?|DR\.?|JUSTICE|CHIEF|ACTING|KUMARI)\b\.?",
    re.I,
)
PLACEHOLDER_JUDGES = {"RETIRED JUDGE", "", "NA", "N/A"}


def parse_title(raw_title: str | None) -> tuple[str | None, str | None, dict | None]:
    """Return (display title, case number, parties) from a dataset title."""
    if not raw_title:
        return None, None, None
    raw_title = re.sub(r"\s+", " ", raw_title).strip()
    m = TITLE_RE.match(raw_title)
    if not m:
        return raw_title, None, None
    pet, resp = m.group("pet").strip(), m.group("resp").strip()
    return f"{pet} v. {resp}", m.group("case_no").strip(), {"petitioners": [pet], "respondents": [resp]}


def parse_judges(raw: str | None) -> list[str]:
    """ "HON'BLE SHRI JUSTICE B.P. SARAF,HON'BLE SMT. JUSTICE RANJANA DESAI" -> ["B.P. SARAF", "RANJANA DESAI"]"""
    if not raw:
        return []
    names = []
    for part in re.split(r",|\bAND\b|&", raw, flags=re.I):
        name = re.sub(r"\s+", " ", HONORIFIC_RE.sub(" ", part)).strip(" .,'")
        if name.upper() not in PLACEHOLDER_JUDGES and len(name) > 2:
            names.append(name)
    return names


def parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(raw)[:10], fmt).date()
        except ValueError:
            continue
    return None


def case_type_from_case_no(case_no: str | None) -> str | None:
    """'CRL.A/354/2017' -> 'CRL.A'."""
    if not case_no:
        return None
    return case_no.split("/")[0].strip() or None


# ------------------------------------------------------------------ acts and sections

# Short canonical names for the statutes people cite most.
ACT_ALIASES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"I\.?\s?P\.?\s?C\.?|Indian Penal Code", re.I), "IPC"),
    (re.compile(r"Cr\.?\s?P\.?\s?C\.?|Code of Criminal Procedure", re.I), "CrPC"),
    (re.compile(r"(?<![A-Za-z])C\.?\s?P\.?\s?C\.?(?![A-Za-z])|Code of Civil Procedure", re.I), "CPC"),
    (re.compile(r"B\.?\s?N\.?\s?S\.?\s?S\.?|Bharatiya Nagarik Suraksha Sanhita", re.I), "BNSS"),
    (re.compile(r"B\.?\s?N\.?\s?S\.?(?!S)|Bharatiya Nyaya Sanhita", re.I), "BNS"),
    (re.compile(r"Bharatiya Sakshya Adhiniyam|B\.?\s?S\.?\s?A\.?(?![A-Za-z])", re.I), "BSA"),
    (re.compile(r"N\.?\s?I\.?\s?Act|Negotiable Instruments Act", re.I), "NI Act"),
    (re.compile(r"N\.?\s?D\.?\s?P\.?\s?S\.?\s?Act|Narcotic Drugs and Psychotropic Substances Act", re.I), "NDPS Act"),
    (re.compile(r"(?:Indian\s+)?Evidence Act", re.I), "Evidence Act"),
    (re.compile(r"M\.?\s?V\.?\s?Act|Motor Vehicles Act", re.I), "MV Act"),
    (re.compile(r"Hindu Marriage Act", re.I), "Hindu Marriage Act"),
    (re.compile(r"(?:Protection of Women from )?Domestic Violence Act|D\.?\s?V\.?\s?Act", re.I), "DV Act"),
    (re.compile(r"POCSO Act|Protection of Children from Sexual Offences Act", re.I), "POCSO Act"),
    (re.compile(r"(?:SC/ST|SC\s*&\s*ST)\s*\(?Prevention of Atrocities\)?\s*Act|Scheduled Castes and the Scheduled Tribes", re.I), "SC/ST Act"),
    (re.compile(r"Industrial Disputes Act|I\.?\s?D\.?\s?Act", re.I), "Industrial Disputes Act"),
    (re.compile(r"Arbitration and Conciliation Act", re.I), "Arbitration Act"),
]

ONE_SECTION = r"\d{1,4}[A-Z]{0,2}(?:\s?\(\d+[a-z]?\))*"  # 138, 498A, 13(1)(ia)
SECTION_LIST = r"(" + ONE_SECTION + r"(?:\s*(?:,|and|&|/)\s*" + ONE_SECTION + r"){0,6})"
ACT_NAME = (
    r"("
    # Full names that contain lower-case words (must come before the generic rule below).
    r"(?:the\s+)?Code\s+of\s+(?:Criminal|Civil)\s+Procedure(?:,?\s*\d{4})?"
    r"|(?:the\s+)?Indian\s+Penal\s+Code(?:,?\s*\d{4})?"
    # Abbreviations.
    r"|I\.?\s?P\.?\s?C\.?|Cr\.?\s?P\.?\s?C\.?|C\.?\s?P\.?\s?C\.?|B\.?\s?N\.?\s?S\.?\s?S?\.?|B\.?\s?S\.?\s?A\.?"
    r"|N\.?\s?I\.?\s?Act|N\.?\s?D\.?\s?P\.?\s?S\.?\s?Act|M\.?\s?V\.?\s?Act|D\.?\s?V\.?\s?Act"
    # Generic: up to 8 capitalised words (plus 'of/and/the/for') ending in Act/Code/Sanhita/Adhiniyam.
    r"|(?:the\s+)?(?:(?:[A-Z][A-Za-z().&'’,-]*|of|and|the|for)\s+){0,8}?(?:Act|Code|Sanhita|Adhiniyam)(?:,?\s*\d{4})?"
    r")"
)
# "Section 482 Cr.P.C.", "Section 138 of the N.I. Act", "u/s 302 IPC", "Sections 420, 468 and 471 IPC"
SECTION_RE = re.compile(
    r"(?:Sections?|Secs?\.|u/s\.?|U/S\.?|under\s+section)\s*" + SECTION_LIST + r"\s*(?:of\s+)?" + ACT_NAME
)
ONE_SECTION_RE = re.compile(ONE_SECTION)
ARTICLE_RE = re.compile(r"Articles?\s+(\d{1,3}[A-Z]?)(?:\s*(?:,|and|&)\s*(\d{1,3}[A-Z]?))?\s+of\s+the\s+Constitution")


def canonical_act(name: str) -> str:
    """'the Negotiable Instruments Act, 1881' -> 'NI Act'; unknown acts keep their full name."""
    name = re.sub(r"\s+", " ", name).strip(" ,.")
    name = re.sub(r"^the\s+", "", name, flags=re.I)
    for pattern, short in ACT_ALIASES:
        # Abbreviations must match exactly; full names may carry a year ("..., 1881").
        if pattern.fullmatch(name) or (len(name) > 12 and pattern.search(name)):
            return short
    return name


# "Section 10A of the Act" / "the said Act" / "the New Act": refers back to an act named earlier,
# so on its own it tells us nothing.
GENERIC_ACT_RE = re.compile(
    r"^(?:(?:said|this|that|new|old|principal|parent|amending|amended|central|state|present|above)\s+)*"
    r"(?:Act|Code|Sanhita|Adhiniyam)(?:,?\s*\d{4})?$",
    re.I,
)


def acts_referenced(text: str, limit: int = 40) -> list[str]:
    """Return references like ["CrPC s. 482", "Constitution of India, Art. 226"], most frequent first."""
    counts: Counter[str] = Counter()
    for m in SECTION_RE.finditer(text):
        act = canonical_act(m.group(2))
        if GENERIC_ACT_RE.match(act):
            continue
        for section in ONE_SECTION_RE.findall(m.group(1)):
            counts[f"{act} s. {re.sub(r'\s+', '', section)}"] += 1
    for m in ARTICLE_RE.finditer(text):
        for art in m.groups():
            if art:
                counts[f"Constitution of India, Art. {art}"] += 1
    return [ref for ref, _ in counts.most_common(limit)]


# ------------------------------------------------------------------ cases cited

REPORT_CITATION = (
    r"(?:\(\d{4}\)\s*\d{1,3}\s*S\.?\s?C\.?\s?C\.?\s*\d{1,4}"  # (2019) 5 SCC 1
    r"|\d{4}\s*SCC\s*On[Ll]ine\s*[A-Za-z]+\s*\d{1,6}"  # 2023 SCC OnLine SC 123
    r"|AIR\s*\d{4}\s*(?:SC|S\.C\.|[A-Z][a-z]{1,10})\s*\d{1,5}"  # AIR 1978 SC 597
    r"|\d{4}\s*INSC\s*\d{1,5}"  # 2023 INSC 123
    r"|[\[(]\d{4}[\])]\s*\d{0,2}\s*S\.?\s?C\.?\s?R\.?\s*\d{1,4})"  # [1974] 3 SCR 397
)
CITATION_RE = re.compile(REPORT_CITATION)
# "Arnesh Kumar v. State of Bihar, (2014) 8 SCC 273" -> name + citation
CASE_WITH_NAME_RE = re.compile(
    r"([A-Z][\w.&'’ -]{2,80}?\s+(?:v\.|vs\.?|Vs\.?|versus)\s+[A-Z][\w.&'’() -]{2,80}?)[\s,;]+"
    r"(?:reported\s+in\s+|\()?\s*(" + REPORT_CITATION + r")"
)


# Words that often precede a case name but aren't part of it: "In", "See also", "vide", "the case of".
LEADING_FILLER_RE = re.compile(r"^(?:(?:In|in|See|see|also|Also|and|vide|Vide|the|The|case|of|decision|judgment|re)\s+)+")


def cases_cited(text: str, limit: int = 60) -> list[str]:
    """Return cited cases, e.g. ["Arnesh Kumar v. State of Bihar, (2014) 8 SCC 273", "AIR 1978 SC 597"]."""
    found: dict[str, str] = {}
    for m in CASE_WITH_NAME_RE.finditer(text):
        citation = re.sub(r"\s+", " ", m.group(2)).strip()
        name = LEADING_FILLER_RE.sub("", re.sub(r"\s+", " ", m.group(1)).strip())
        found.setdefault(citation, f"{name}, {citation}")
    for m in CITATION_RE.finditer(text):
        citation = re.sub(r"\s+", " ", m.group(0)).strip()
        found.setdefault(citation, citation)
    return list(found.values())[:limit]


# ------------------------------------------------------------------ reportable

def reportable(text: str) -> bool | None:
    """Patna-style 'AFR/NAFR AFR' (Approved For Reporting) or 'REPORTABLE' / 'NON-REPORTABLE'."""
    m = re.search(r"AFR\s*/\s*NAFR\s+(N?)A\.?F\.?R", text)
    if m:
        return m.group(1) == ""
    if re.search(r"\bNON[- ]?REPORTABLE\b", text):
        return False
    if re.search(r"\bREPORTABLE\b", text):
        return True
    return None


# ------------------------------------------------------------------ area of law

AREAS = [
    "constitutional_writ", "criminal", "bail", "civil_procedure", "property_land", "tenancy_rent",
    "contract_commercial", "banking_cheque", "family_matrimonial", "motor_accident",
    "service_employment", "labour_industrial", "tax", "consumer", "company_insolvency",
    "arbitration", "environment", "education", "intellectual_property", "election", "other",
]

# Case-type prefixes -> area (one strong hint).
CASE_TYPE_AREAS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^(?:A?BA|BAIL|CRM-M|CRLM?P?\(?B|CRL\.?\s?M\.?\s?\(?B)", re.I), "bail"),
    (re.compile(r"^(?:CRL|CRM|MCRC|CRA|CRR|CR\.?\s?MISC|CR\.?\s?A\b|CR\.?\s?REV|CRIMINAL)", re.I), "criminal"),
    (re.compile(r"^(?:MACA|MAC|MACMA|FAO\s?\(?MV|MAA)", re.I), "motor_accident"),
    (re.compile(r"^(?:MAT|FAM|HMA|FC|MATA)", re.I), "family_matrimonial"),
    (re.compile(r"^(?:ARB|ARBA|OMP|ARBP)", re.I), "arbitration"),
    (re.compile(r"^(?:ITA|TAX|STA|GSTA|CEA|CUSAA|VATA)", re.I), "tax"),
    (re.compile(r"^(?:CO\.?APP|COMPA|CA\s?\(IB)", re.I), "company_insolvency"),
    (re.compile(r"^(?:RCR|RCA|RCRP|RENT)", re.I), "tenancy_rent"),
    (re.compile(r"^(?:LPA|WA|WP|CWP|WPC|SCA|CWJC|W\.P)", re.I), "constitutional_writ"),
    (re.compile(r"^(?:RSA|SA|FA|RFA|CRP|CS|OS|AO|CMA|FAO|CR\.?P)", re.I), "civil_procedure"),
]

# Keyword evidence in the text -> area. A label needs at least MIN_HITS matches.
AREA_KEYWORDS: dict[str, re.Pattern] = {
    "bail": re.compile(r"\b(?:anticipatory\s+bail|regular\s+bail|bail\s+application|enlarged\s+on\s+bail|Section\s+(?:437|438|439)\b)", re.I),
    "criminal": re.compile(r"\b(?:I\.?P\.?C|Cr\.?P\.?C|accused|prosecution|conviction|acquittal|F\.?I\.?R|charge[- ]?sheet|NDPS|POCSO)\b", re.I),
    "banking_cheque": re.compile(r"\b(?:Negotiable\s+Instruments|N\.I\.\s?Act|dishonou?r(?:ed)?\s+(?:of\s+)?cheque|Section\s+138|SARFAESI|loan\s+account)", re.I),
    "family_matrimonial": re.compile(r"\b(?:Hindu\s+Marriage|divorce|maintenance|Domestic\s+Violence|dowry|custody\s+of\s+the\s+(?:child|minor)|matrimonial|Section\s+125)", re.I),
    "motor_accident": re.compile(r"\b(?:Motor\s+Vehicles\s+Act|M\.A\.C\.T|Motor\s+Accident|claimants?\b.*\bcompensation|insurance\s+company)", re.I),
    "tenancy_rent": re.compile(r"\b(?:tenan(?:t|cy|ted)|landlord|evict(?:ion)?|Rent\s+Control|arrears\s+of\s+rent)", re.I),
    "property_land": re.compile(r"\b(?:Land\s+Acquisition|sale\s+deed|partition|specific\s+performance|title\s+(?:to|over)\s+the\s+(?:property|land)|mutation|revenue\s+records|adverse\s+possession)", re.I),
    "service_employment": re.compile(r"\b(?:disciplinary\s+(?:proceedings?|enquiry|authority)|promotion|seniority|pension(?:ary)?|regulari[sz]ation|termination\s+of\s+service|compassionate\s+appointment|departmental\s+enquiry)", re.I),
    "labour_industrial": re.compile(r"\b(?:Industrial\s+Disputes|workm[ae]n|Labour\s+Court|retrenchment|Payment\s+of\s+Gratuity|Employees'?\s+(?:State\s+Insurance|Provident\s+Fund))", re.I),
    "tax": re.compile(r"\b(?:Income\s+Tax|G\.?S\.?T|Goods\s+and\s+Services\s+Tax|Customs\s+Act|Central\s+Excise|assessee|assessment\s+year|VAT)\b", re.I),
    "consumer": re.compile(r"\b(?:Consumer\s+Protection|Consumer\s+(?:Forum|Commission)|deficiency\s+in\s+service)", re.I),
    "company_insolvency": re.compile(r"\b(?:Companies\s+Act|Insolvency\s+and\s+Bankruptcy|I\.?B\.?C|N\.?C\.?L\.?T|winding\s+up|liquidator)\b", re.I),
    "arbitration": re.compile(r"\b(?:Arbitration\s+and\s+Conciliation|arbitral\s+(?:award|tribunal)|arbitrator)", re.I),
    "contract_commercial": re.compile(r"\b(?:breach\s+of\s+contract|Indian\s+Contract\s+Act|agreement\s+to\s+sell|commercial\s+suit|recovery\s+of\s+(?:money|amount))", re.I),
    "environment": re.compile(r"\b(?:Environment\s*\(Protection\)|pollution|Forest\s+(?:Conservation\s+)?Act|National\s+Green\s+Tribunal|Wild\s?life)", re.I),
    "education": re.compile(r"\b(?:University|U\.?G\.?C|admission\s+(?:to|in)\s+(?:the\s+)?(?:course|college|school|university|MBBS|B\.?Ed)|examination\s+(?:result|conducted)|Right\s+to\s+Education)\b", re.I),
    "intellectual_property": re.compile(r"\b(?:Trade\s?Marks?\s+Act|Copyright|Patents?\s+Act|infringement|passing\s+off)", re.I),
    "election": re.compile(r"\b(?:Representation\s+of\s+the\s+People\s+Act|election\s+petition|Election\s+Commission|returning\s+officer|panchayat\s+election)", re.I),
    "constitutional_writ": re.compile(r"\b(?:Article\s+(?:14|19|21|32|226|227)|writ\s+of\s+(?:mandamus|certiorari|habeas\s+corpus)|fundamental\s+rights?)", re.I),
}
MIN_HITS = 3
MAX_AREAS = 3


def area_of_law(text: str, case_type: str | None = None) -> list[str]:
    """Up to 3 areas, strongest first; [] means 'unclassified' (left for the LLM backfill)."""
    scores: Counter[str] = Counter()
    if case_type:
        for pattern, area in CASE_TYPE_AREAS:
            if pattern.match(case_type.strip()):
                scores[area] += MIN_HITS  # a case-type match counts as strong evidence
                break
    for area, pattern in AREA_KEYWORDS.items():
        hits = len(pattern.findall(text))
        if hits >= MIN_HITS:
            scores[area] += hits
    # "criminal" is implied by "bail"; drop the generic label if the specific one is present.
    if "bail" in scores and "criminal" in scores:
        scores["criminal"] = min(scores["criminal"], scores["bail"] - 1)
    return [a for a, s in scores.most_common(MAX_AREAS) if s > 0]

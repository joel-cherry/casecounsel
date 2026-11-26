"""Paragraph splitting on text with no line breaks."""

from ingest.paragraphs import find_numbered_run, split_judgment, split_sentences


FILLER = "It was argued at length by both sides before the bench. " * 4  # ~44 words, like a real paragraph


def _judgment(n_paras: int, header: str = "", style: str = ".") -> str:
    body = " ".join(
        f"{i}{style} The court considered point number {i} in detail. {FILLER}" for i in range(1, n_paras + 1)
    )
    return f"{header} {body}".strip()


def test_respondent_list_in_header_does_not_hijack_numbering():
    # Header has its own "1. ... 2. ... 3." list of respondents (from a real Patna judgment).
    header = (
        "IN THE HIGH COURT OF JUDICATURE AT PATNA Versus 1. The State of Bihar through the Additional "
        "Chief Secretary. 2. The Bihar State Mining Corporation Limited. 3. The Managing Director. "
        "For the Petitioner/s : Mr. Gautam Kumar Kejriwal, Advocate ORAL JUDGMENT"
    )
    text = _judgment(8, header)
    result = split_judgment(text, min_run=5)
    assert result.numbered
    assert [p.label for p in result.paragraphs] == [str(i) for i in range(1, 9)]
    assert "State of Bihar" in result.header
    assert result.paragraphs[0].text.startswith("The court considered point number 1")


def test_section_numbers_are_not_paragraphs():
    text = _judgment(6).replace("in detail.", "in detail under Section 3. The Act applies.")
    run = find_numbered_run(text)
    assert [n for n, _ in run] == [1, 2, 3, 4, 5, 6]


def test_short_run_falls_back_to_passages():
    text = "JUDGMENT " + " ".join(["The appellant filed an appeal before the court."] * 80)
    result = split_judgment(text, min_run=5)
    assert not result.numbered
    assert all(p.label is None for p in result.paragraphs)
    assert all(len(p.text.split()) <= 260 for p in result.paragraphs)
    assert len(result.paragraphs) >= 2


def test_page_markers_set_page_and_are_removed():
    text = _judgment(5).replace(" 2. The", " ⟦p2⟧ 2. The").replace(" 5. The", " ⟦p3⟧ 5. The")
    result = split_judgment(text, min_run=5, start_page=1)
    pages = [p.page for p in result.paragraphs]
    assert pages == [1, 2, 2, 2, 3]
    assert all("⟦" not in p.text for p in result.paragraphs)


def test_numbered_list_of_connected_cases_is_not_taken_as_paragraphs():
    # Orissa-style: a table of 40 connected writ petitions, then the real 6 paragraphs.
    case_list = " ".join(f"{i}. W.P.(C) NO.{15000 + i} of 2018 .... PETITIONER {i}" for i in range(1, 41))
    text = "HIGH COURT OF ORISSA Sl.No. Case Number Petitioner " + case_list + " JUDGMENT " + _judgment(12)
    result = split_judgment(text, min_run=5)
    assert result.numbered
    assert [p.label for p in result.paragraphs] == [str(i) for i in range(1, 13)]
    assert "W.P.(C) NO.15040" in result.header


def test_bracket_style_numbering_is_recognised():
    # Gauhati-style "1) ... 2) ..." paragraphs, with a short "1. 2. 3." relief list inside the last one.
    body = _judgment(8, style=")")
    reliefs = "ORDER The following reliefs are allowed: 1. Refund. 2. Costs. 3. Interest. 4. Fees. 5. Notice."
    result = split_judgment("Case No. WP(C) 1494/2017 " + body + " " + reliefs, min_run=5)
    assert [p.label for p in result.paragraphs] == [str(i) for i in range(1, 9)]
    assert "Case No." in result.header and "considered point" not in result.header


def test_very_long_paragraph_keeps_all_text():
    long_para = " ".join(["The respondent relied on many documents in support of the claim."] * 1000)  # 11k words
    text = _judgment(5) + " 6. " + long_para
    result = split_judgment(text, min_run=5)
    sixth = [p for p in result.paragraphs if p.label and p.label.startswith("6")]
    assert len(sixth) > 26  # beyond (z): labels continue as (aa), (ab), ...
    assert sum(len(p.text.split()) for p in sixth) == len(long_para.split())


def test_sentences_not_split_on_abbreviations_or_initials():
    text = "Mr. Justice R. S. Naik heard the matter under Sec. 482 of the Cr.P.C. today. The petition was allowed."
    assert split_sentences(text) == [
        "Mr. Justice R. S. Naik heard the matter under Sec. 482 of the Cr.P.C. today.",
        "The petition was allowed.",
    ]

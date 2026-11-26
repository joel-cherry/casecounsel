"""Supreme Court OCR cleanup, on a synthetic row shaped like the real ones:
tail of the previous case | our heading | headnote | jurisdiction block | judgment | next case heading.
"""

from datetime import date

from ingest.sc_cleanup import _fallback_date, find_headings, parse_cnr, parse_sc, remove_noise, strip_title

PREVIOUS_TAIL = (
    "S.C.R. SUPREME COURT REPORTS 397 costs of the proceedings throughout. The appeal is allowed. Appeal allowed. "
)
HEADING = (
    "TRUSTEES OF PORT OF BOMBAY v. THE PREMIER AUTOMOBILES LTD. AND ANOTHER February 15, 1974 "
    "[D. G. PALEKAR, V. R. KRISHNA IYER AND R. S. SARKARIA JJ.] "
)
HEADNOTE = "Bombay Port Trust Act 1879-S. 87-Shorter period of limitation-Applicability. The first plaintiff claimed. " * 3
JURISDICTION = "CIVIL APPELLATE JURISDICTION: Civil Appeal No. 1 of 1968. A. B. Counsel, for the appellant. "
JUDGMENT = (
    "The Judgment of the Court was delivered by KRISHNA IYER, J.-This appeal raises a question of limitation. "
    + "The goods were discharged into the custody of the Port Trust and one bundle was missing. " * 20
    + "TRUSTEES OF PORT OF BOMBAY v. PREMIER AUTOMOBILES (Krishna Iyer, J.) 399 "
    + "We therefore allow the appeal. Appeal allowed. "
)
NEXT_CASE = "R. NARHARI AND OTHERS v. SHANKAR AND OTHERS. [MEHR CHAND MAHAJAN, R. S. NAIK and KHALILUZZAMAN JJ.J Res judicata-Several appeals."


def test_parse_cnr_regular_and_supplementary():
    assert parse_cnr("1974_3_397_426_EN").citation == "[1974] 3 SCR 397"
    assert parse_cnr("S_1963_2_542_559_EN").citation == "[1963] Supp. 2 SCR 542"
    assert parse_cnr("garbage") is None


def test_noise_removal_keeps_page_numbers():
    text = remove_noise("A B C D E F the goods S.C.R. SUPREME COURT REPORTS 747 were � lost . , ~ here")
    assert "SUPREME COURT REPORTS" not in text
    assert "⟦p747⟧" in text
    assert "A B C" not in text and "�" not in text


def test_running_title_is_not_mistaken_for_a_heading():
    text = remove_noise(HEADING + JUDGMENT)
    titles = [h.title for h in find_headings(text)]
    assert titles == ["TRUSTEES OF PORT OF BOMBAY v. THE PREMIER AUTOMOBILES LTD. AND ANOTHER"]


def test_parse_sc_trims_neighbours_and_splits_segments():
    raw = PREVIOUS_TAIL + HEADING + HEADNOTE + JURISDICTION + JUDGMENT + NEXT_CASE
    parsed = parse_sc(raw, "1974_3_397_426_EN")

    assert not parsed.boundary_uncertain and parsed.judgment_found
    assert parsed.title == "TRUSTEES OF PORT OF BOMBAY v. THE PREMIER AUTOMOBILES LTD. AND ANOTHER"
    assert parsed.decision_date == date(1974, 2, 15)
    assert parsed.judges == ["D. G. PALEKAR", "V. R. KRISHNA IYER", "R. S. SARKARIA"]
    assert parsed.citation == "[1974] 3 SCR 397"
    assert parsed.outcome == "allowed"

    kinds = [k for k, _ in parsed.segments]
    assert kinds == ["header", "headnote", "header", "judgment"]
    full = " ".join(s for _, s in parsed.segments)
    assert "costs of the proceedings throughout" not in full  # previous case removed
    assert "NARHARI" not in full  # next case removed
    judgment = dict(parsed.segments)["judgment"]
    assert judgment.startswith("The Judgment of the Court was delivered by")
    assert "⟦p399⟧" in judgment  # running title turned into a page marker


def test_uppercase_dates_parse():
    raw = "NATHU RAM v. STATE OF HARYANA OCTOBER 27, 1993 [KULDIP SINGH AND S. MOHAN, JJ.] " + JUDGMENT
    assert parse_sc(raw, "S_1993_3_415_421_EN").decision_date == date(1993, 10, 27)


def test_fallback_date_margin_letter_and_old_style():
    # A stray margin letter "B" sits between the heading date and the bench.
    heading = "STATE OF ANDHRA PRADESH & ANR. v. BALAJANGAM SUBBARAJAMMA OCTOBER 27, 1988 B [G.L. OZA AND K. J. SHETTY, JJ.]"
    assert _fallback_date(heading, 1988) == date(1988, 10, 27)
    # Old reports print the date just before the judgment; a fact date from another year is ignored.
    old = "On May 9, 1952, the Union wrote ... Dhebar, for the respondent. 1959. April 21. The Judgment of the Court was"
    assert _fallback_date(old, 1959) == date(1959, 4, 21)
    # Reported the year after the decision is fine; nothing in range -> None.
    assert _fallback_date("1962. November 15. The Judgment", 1963) == date(1962, 11, 15)
    assert _fallback_date("On May 9, 1952 the dispute began.", 1959) is None


def test_strip_title_removes_ocr_debris():
    assert strip_title("• A 8 226 HIND OVERSEAS PRIVATE LIMITED v. RAGHUNATH") == "HIND OVERSEAS PRIVATE LIMITED v. RAGHUNATH"
    assert strip_title("29. J KARNAL SINGH v. THE STATE OF PUNJAB") == "KARNAL SINGH v. THE STATE OF PUNJAB"
    assert strip_title("are not I B.K. SRINIVASAN v. STATE OF KAR") == "B.K. SRINIVASAN v. STATE OF KAR"
    assert strip_title("~- UNION OF INDIA v S.L.ABBAS APRIL 27, 1993 __ _") == "UNION OF INDIA v S.L.ABBAS"
    assert strip_title("B!JAYA KUMAR v. STATE OF ORISSA") == "B!JAYA KUMAR v. STATE OF ORISSA"
    assert strip_title("THE STATE OF BOMBAY [1") == "THE STATE OF BOMBAY"
    assert strip_title("S.C.R. . 597 GOHAR BEGAM v. SUGGI") == "GOHAR BEGAM v. SUGGI"
    assert strip_title("JAGANNADHADAs, VEJ>T:") != ""  # junk in, junk out, but never empty

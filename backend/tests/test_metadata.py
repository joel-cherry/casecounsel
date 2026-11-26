"""Metadata extraction from dataset columns and judgment text."""

from datetime import date

from ingest import metadata as md
from ingest.courts import court_from_cnr


def test_parse_title_splits_case_number_and_parties():
    title, case_no, parties = md.parse_title("CRL.A/354/2017 of STATE OF KARNATAKA Vs SRI. CHANDRAPPA")
    assert title == "STATE OF KARNATAKA v. SRI. CHANDRAPPA"
    assert case_no == "CRL.A/354/2017"
    assert parties == {"petitioners": ["STATE OF KARNATAKA"], "respondents": ["SRI. CHANDRAPPA"]}
    assert md.case_type_from_case_no(case_no) == "CRL.A"


def test_parse_judges_strips_honorifics_and_placeholders():
    raw = "HON'BLE SHRI JUSTICE B.P. SARAF,HON'BLE SMT. JUSTICE RANJANA DESAI"
    assert md.parse_judges(raw) == ["B.P. SARAF", "RANJANA DESAI"]
    assert md.parse_judges("K.SOMASHEKAR,C M JOSHI") == ["K.SOMASHEKAR", "C M JOSHI"]
    assert md.parse_judges("RETIRED JUDGE") == []


def test_parse_date():
    assert md.parse_date("2023-08-24") == date(2023, 8, 24)
    assert md.parse_date("") is None


def test_court_from_cnr_prefix_and_state_code_fallback():
    assert court_from_cnr("KAHC010230392017_1_2022-11-24") == "High Court of Karnataka"
    assert court_from_cnr("XXXX0102", "27_1") == "Bombay High Court"
    assert court_from_cnr(None, None) is None


def test_acts_referenced():
    text = (
        "The petition under Section 482 Cr.P.C. seeks quashing of proceedings under Sections 420, 468 and 471 IPC. "
        "The complaint under Section 138 of the Negotiable Instruments Act, 1881 was filed. "
        "Relief is sought under Article 226 of the Constitution. Section 482 of the Code of Criminal Procedure applies."
    )
    refs = md.acts_referenced(text)
    assert refs[0] == "CrPC s. 482"  # mentioned twice, so first
    for expected in ("IPC s. 420", "IPC s. 468", "IPC s. 471", "NI Act s. 138", "Constitution of India, Art. 226"):
        assert expected in refs


def test_cases_cited_with_and_without_names():
    text = (
        "In Arnesh Kumar v. State of Bihar, (2014) 8 SCC 273, the Court held ... "
        "see also AIR 1978 SC 597 and 2023 INSC 123."
    )
    cited = md.cases_cited(text)
    assert "Arnesh Kumar v. State of Bihar, (2014) 8 SCC 273" in cited
    assert "AIR 1978 SC 597" in cited
    assert "2023 INSC 123" in cited


def test_reportable_marker():
    assert md.reportable("... AFR/NAFR AFR CAV DATE NA") is True
    assert md.reportable("... AFR/NAFR NAFR CAV DATE NA") is False
    assert md.reportable("NON-REPORTABLE IN THE SUPREME COURT") is False
    assert md.reportable("nothing here") is None


def test_area_of_law_from_case_type_and_keywords():
    bail_text = "anticipatory bail " * 3 + "Section 438 Cr.P.C. accused prosecution FIR"
    assert md.area_of_law(bail_text, "BA")[0] == "bail"
    cheque = "dishonour of cheque under Section 138 of the N.I. Act " * 3
    assert "banking_cheque" in md.area_of_law(cheque, "CRL.A")
    assert md.area_of_law("short order adjourned", None) == []
    # "CRP" is a civil revision petition, not criminal
    assert md.area_of_law("", "CRP") == ["civil_procedure"]

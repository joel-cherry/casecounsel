"""Cleaning rules, tested on snippets copied from real dataset rows."""

from ingest.clean import REMOVE_RULES, PAGE_RULES, clean_text, strip_page_marks


def test_every_rule_matches_its_own_example():
    for pattern, example in REMOVE_RULES + PAGE_RULES:
        assert pattern.search(example), f"{pattern.pattern!r} should match {example!r}"


def test_gauhati_page_header_becomes_marker():
    text = "Advocate for the Petitioner : MR. A H KHANDAKAR Page No.# 2/10 Linked Case : Crl.Pet. 997/2019"
    out = clean_text(text)
    assert "Page No" not in out
    assert "⟦p2⟧" in out


def test_karnataka_running_header_learned_and_removed():
    text = (
        "PRESENT THE HON'BLE MR JUSTICE K.SOMASHEKAR - 2 - CRL.A No. 354 of 2017 THIS CRL.A. FILED "
        "U/S.378 ... settled principle of law - 13 - CRL.A No. 354 of 2017 that unless there are perversities"
    )
    out = clean_text(text)
    assert "CRL.A No. 354 of 2017 that" not in out
    assert "⟦p13⟧" in out and "⟦p2⟧" in out
    assert "settled principle of law" in out and "that unless there are perversities" in out


def test_signature_and_patna_trailer_removed():
    text = (
        "All the writ petitions stand disposed of. uday/- (Harish Kumar, J) AFR/NAFR NAFR CAV DATE NA "
        "Uploading Date 30.08.2023 Transmission Date NA Digitally signed by D K BHASKAR "
        "Location: High Court of Karnataka"
    )
    out = clean_text(text)
    for junk in ("AFR/NAFR", "Uploading Date", "Transmission Date", "Digitally signed", "Location:"):
        assert junk not in out
    assert out.startswith("All the writ petitions stand disposed of.")


def test_hyphenated_line_break_rejoined():
    assert "proceedings" in clean_text("the proceed- ings were without jurisdiction")
    # but a genuine "pre- and post-" style phrase is left alone
    assert "pre- and" in clean_text("pre- and post-arrest")


def test_strip_page_marks():
    assert strip_page_marks("a ⟦p2⟧ b") == "a b"

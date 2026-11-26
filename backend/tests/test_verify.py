"""The citation verifier (generation/verify.py): every rule, with hand-made sources. No DB, no LLM."""

from generation.schemas import Answer, Citation, Claim, Precedent
from generation.sources import CaseSource, SourcePara, para_key, split_paragraphs
from generation.verify import quote_matches, verify_answer

P14 = (
    "A tenant cannot be dispossessed except in accordance with law, and the landlord who takes the law "
    "into his own hands by changing the locks commits an illegal act."
)
P15 = "The suit under Section 6 of the Specific Relief Act must be filed within six months of dispossession."
HEADNOTE = "Held, that a tenant in settled possession cannot be evicted by force and is entitled to restoration."
OTHER = "The accused was convicted under Section 302 of the Indian Penal Code and sentenced to life imprisonment."


def _para(marker, text, section="reasoning", chunk_id=1):
    key = para_key(marker)
    return SourcePara(key=key, marker=f"[{marker}]", label=None if marker.startswith("P") else marker[1:],
                      seq=int(marker.strip("¶P").split()[0]), text=text, section_type=section, chunk_id=chunk_id)


def _case(ref, doc_id, title, citations, paras):
    case = CaseSource(case_ref=ref, document_id=doc_id, title=title, court="High Court of Kerala", year=2020,
                      outcome="dismissed", citations=citations, best_score=0.9)
    case.paras = {p.key: p for p in paras}
    return case


CASES = {
    "D1": _case("D1", 1, "RAMDEO v. UMRAO SINGH", ["[1979] 3 SCR 1"],
                [_para("P3", HEADNOTE, section="headnote"), _para("¶14", P14), _para("¶15", P15, chunk_id=2)]),
    "D2": _case("D2", 2, "STATE OF KERALA v. ANIL KUMAR", [], [_para("P8", OTHER, chunk_id=3)]),
}
GOOD = Citation(case_ref="D1", para="14", quote="the landlord who takes the law into his own hands by changing the locks")


def _answer(**overrides) -> Answer:
    base = dict(
        answerable=True,
        issues=[Claim(text="Can a landlord change the locks without a court order?", citations=[GOOD])],
        precedents=[Precedent(case_ref="D1", how_decided=[Claim(text="In [D1] the court said this is illegal.", citations=[GOOD])],
                              why_relevant=[Claim(text="Same facts as yours.", citations=[GOOD])])],
        analysis=[Claim(text="Changing locks without a court order is unlawful.", citations=[GOOD])],
        next_steps=[Claim(text="Keep your rent receipts.", citations=[])],
        model_confidence="high",
    )
    return Answer(**(base | overrides))


def test_para_key_and_split():
    assert para_key("¶14") == para_key("14") == para_key("[14]") == "14"
    assert para_key("5 (b)") == para_key("¶5(b)") == "5(b)"
    assert para_key("P7") == "p7"
    assert split_paragraphs("[¶1] first part [¶2] second part") == [("¶1", "first part"), ("¶2", "second part")]
    assert split_paragraphs("[P3] only one") == [("P3", "only one")]


def test_quote_matching_is_fuzzy_but_strict():
    assert quote_matches("takes the law into his own hands by changing the locks", P14)
    assert quote_matches("takes the law into his own hands, by changing the locks", P14)  # punctuation differs
    assert quote_matches("TAKES THE LAW into his own hands by changing the locks", P14)  # case differs
    assert not quote_matches("the landlord may change the locks whenever rent is unpaid", P14)  # invented
    assert not quote_matches("changing the locks", P14)  # too short to prove anything


def test_good_answer_passes_untouched():
    result = verify_answer(_answer(), CASES)
    assert result.status == "answered"
    assert result.dropped == []
    assert result.next_steps[0].general_guidance  # uncited next step is kept, labelled
    assert result.stats["citations_kept"] == result.stats["citations_total"] == 4


def test_rules_1_to_3_drop_bad_citations():
    bad = [
        Citation(case_ref="D9", para="14", quote=GOOD.quote),  # 1: unknown case
        Citation(case_ref="D1", para="99", quote="words that appear in no paragraph of this case at all"),  # 2
        Citation(case_ref="D1", para="14", quote="the court awarded damages of ten lakh rupees to the tenant"),  # 3
        Citation(case_ref="D2", para="P8", quote=GOOD.quote),  # 3: real quote, but from another case
    ]
    result = verify_answer(_answer(analysis=[Claim(text="Mixed.", citations=[*bad, GOOD])]), CASES)
    assert len(result.analysis) == 1 and len(result.analysis[0].citations) == 1  # only GOOD survives
    reasons = " | ".join(d["reason"] for d in result.dropped)
    assert "unknown case" in reasons and "'99' is not in D1" in reasons and reasons.count("quote not found") == 2


def test_wrong_paragraph_number_is_corrected_only_when_the_quote_is_found():
    wrong_number = Citation(case_ref="D1", para="15", quote=GOOD.quote)  # quote is really in ¶14
    missing_number = Citation(case_ref="D1", para="99", quote=GOOD.quote)
    result = verify_answer(_answer(analysis=[Claim(text="Locks.", citations=[wrong_number, missing_number])]), CASES)
    cites = result.analysis[0].citations
    assert [c.para.label for c in cites] == ["14", "14"] and all(c.corrected for c in cites)
    assert result.stats["paras_corrected"] == 2 and result.dropped == []


def test_rule_3b_headnotes_and_wrong_case_dont_support_how_decided():
    headnote = Citation(case_ref="D1", para="P3", quote="a tenant in settled possession cannot be evicted by force")
    other_case = Citation(case_ref="D2", para="P8", quote="convicted under Section 302 of the Indian Penal Code")
    precedent = Precedent(case_ref="D1", how_decided=[Claim(text="Held illegal.", citations=[headnote, other_case])],
                          why_relevant=[])
    result = verify_answer(_answer(precedents=[precedent]), CASES)
    assert result.precedents == []  # rule 6: nothing verified about how D1 was decided
    assert result.status == "low_confidence"  # rule 7
    reasons = " | ".join(d["reason"] for d in result.dropped)
    assert "headnote" in reasons and "cites D2" in reasons
    # The same headnote is fine for a general (non-how_decided) statement:
    ok = verify_answer(_answer(analysis=[Claim(text="Force is not allowed.", citations=[headnote])]), CASES)
    assert len(ok.analysis) == 1


def test_rule_4_claims_that_lose_all_citations_are_dropped():
    fake = Citation(case_ref="D1", para="14", quote="this sentence does not appear anywhere in the judgment text")
    result = verify_answer(_answer(issues=[Claim(text="Unsupported.", citations=[fake])],
                                   next_steps=[Claim(text="File within six months.", citations=[fake])]),
                           CASES)
    assert result.issues == []
    assert result.next_steps == []  # it *tried* to cite and failed, so it isn't "general guidance"


def test_rule_5_invented_case_names_and_reports_are_dropped():
    invented = Claim(text="As held in Ram Kumar v. State of Punjab, eviction needs notice.", citations=[GOOD])
    report = Claim(text="See (2019) 5 SCC 1 for the rule.", citations=[GOOD])
    real_name = Claim(text="Ramdeo v. Umrao Singh supports this.", citations=[GOOD])  # a source title: allowed
    real_report = Claim(text="Reported as [1979] 3 SCR 1.", citations=[GOOD])  # a source citation: allowed
    result = verify_answer(_answer(analysis=[invented, report, real_name, real_report]), CASES)
    assert [c.text for c in result.analysis] == [real_name.text, real_report.text]
    reasons = " | ".join(d["reason"] for d in result.dropped)
    assert "Ram Kumar v. State of Punjab" in reasons and "(2019) 5 SCC 1" in reasons
    # An invented case in uncited "general guidance" is dropped too:
    tip = Claim(text="Rely on Mohan Lal v. Union of India.", citations=[])
    assert verify_answer(_answer(next_steps=[tip]), CASES).next_steps == []


def test_rule_6_unknown_or_repeated_precedents():
    good = _answer().precedents[0]
    result = verify_answer(_answer(precedents=[good, good, Precedent(case_ref="D7", how_decided=[], why_relevant=[])]),
                           CASES)
    assert [p.case.case_ref for p in result.precedents] == ["D1"]


def test_rule_7_not_answerable_is_low_confidence():
    assert verify_answer(_answer(answerable=False), CASES).status == "low_confidence"

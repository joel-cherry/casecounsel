"""Chunking rules: same section only, never split a paragraph, skip headers."""

from ingest.chunking import ParaRecord, build_chunks


def words(text: str) -> int:  # stand-in tokenizer: 1 word = 1 token
    return len(text.split())


def para(seq, section, n_words, label=None):
    return ParaRecord(seq=seq, label=label, section_type=section, page=None, text=" ".join(["w"] * n_words))


def test_header_is_never_chunked_and_sections_never_mix():
    paras = [
        para(1, "header", 50),
        para(2, "facts", 100, "1"),
        para(3, "facts", 100, "2"),
        para(4, "reasoning", 100, "3"),
    ]
    chunks = build_chunks(paras, words, target_tokens=380, max_tokens=450)
    assert [(c.section_type, c.para_seq_start, c.para_seq_end) for c in chunks] == [
        ("facts", 2, 3),
        ("reasoning", 4, 4),
    ]


def test_chunks_respect_target_and_carry_markers():
    paras = [para(i, "reasoning", 150, str(i)) for i in range(1, 6)]
    chunks = build_chunks(paras, words, target_tokens=280, max_tokens=320)
    assert all(c.token_count <= 320 for c in chunks)
    assert chunks[0].text.startswith("[¶1] ")
    assert "[¶2] " in chunks[0].text


def test_unlabelled_passages_use_p_markers():
    chunks = build_chunks([para(7, "other", 10)], words, 380, 450)
    assert chunks[0].text.startswith("[P7] ")


def test_run_on_text_without_full_stops_is_cut_by_words():
    table = " ".join(f"row{i} value" for i in range(600))  # 1200 "tokens", no sentence ends
    chunks = build_chunks([ParaRecord(1, "5", "facts", None, table)], words, 380, 450)
    assert len(chunks) >= 3
    assert all(c.token_count <= 450 and c.text.startswith("[¶5] ") for c in chunks)
    rebuilt = " ".join(c.text.removeprefix("[¶5] ") for c in chunks)
    assert rebuilt == table  # nothing lost


def test_oversized_paragraph_is_cut_into_sentence_chunks_within_the_limit():
    long_text = " ".join(["This sentence has exactly seven words."] * 100)  # 700 "tokens"
    paras = [
        para(1, "facts", 50, "1"),
        ParaRecord(seq=2, label="2", section_type="facts", page=None, text=long_text),
        para(3, "facts", 50, "3"),
    ]
    chunks = build_chunks(paras, words, 380, 450)
    middle = [c for c in chunks if c.para_seq_start == 2]
    assert len(middle) == 2
    assert all(c.para_seq_end == 2 and c.token_count <= 450 for c in middle)
    assert all(c.text.startswith("[¶2] ") for c in middle)
    assert [(c.para_seq_start, c.para_seq_end) for c in chunks][0] == (1, 1)
    assert [(c.para_seq_start, c.para_seq_end) for c in chunks][-1] == (3, 3)

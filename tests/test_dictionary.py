"""Dictionary, phonetics and post-correction (issue #94)."""
from voicewright.dictionary import (
    Entry,
    bpe_tokenize,
    correct,
    export_text,
    import_text,
    koelner_phonetik,
    load_entries,
    prompt_hint,
    similar,
    soundex,
    write_hotwords_file,
)


def test_koelner_reference_values():
    assert koelner_phonetik("Müller-Lüdenscheidt") == "65752682"
    assert koelner_phonetik("Breschnew") == "17863"
    assert koelner_phonetik("Wikipedia") == "3412"


def test_soundex():
    assert soundex("Robert") == soundex("Rupert") == "R163"


def test_user_name_is_corrected():
    entries = load_entries([], "Manuel")
    assert correct("Hallo Mandel, wie gehts", entries)[0] == "Hallo Manuel, wie gehts"
    assert correct("hallo manuel", entries)[0] == "hallo Manuel"


def test_common_nouns_after_articles_are_kept():
    entries = load_entries([], "Manuel")
    assert correct("Ich ziehe meinen Mantel an", entries)[0] == "Ich ziehe meinen Mantel an"
    assert correct("Die Mandel ist lecker", entries)[0] == "Die Mandel ist lecker"


def test_explicit_variants():
    entries = [Entry("Blasaditsch", ["Blase ditsch", "Blasaditz"])]
    assert correct("Grüße an Blase ditsch", entries)[0] == "Grüße an Blasaditsch"


def test_fuzzy_surname():
    assert correct("Grüße an Blasaditsh", [Entry("Blasaditsch")])[0] == "Grüße an Blasaditsch"


def test_unrelated_words_untouched():
    entries = load_entries(["Ingolstadt", "Horizon"], "Manuel")
    text = "Der Horizont ist weit und wir fahren morgen los"
    assert correct(text, entries)[0] == text


def test_similar_requires_same_first_letter():
    assert not similar("Wanuel", "Manuel")
    assert similar("Ingolstat", "Ingolstadt")


def test_import_export_roundtrip():
    entries = [Entry("Manuel", ["Mandel"], 2.0), Entry("EC4P")]
    again = import_text(export_text(entries))
    assert [e.word for e in again] == ["Manuel", "EC4P"]
    assert again[0].sounds_like == ["Mandel"] and again[0].weight == 2.0


def test_prompt_hint_length():
    assert len(prompt_hint([Entry(f"Wort{i}") for i in range(100)], 200)) <= 200


def test_bpe_and_hotwords_file(tmp_path):
    vocab = {"▁Man", "uel", "▁man", "▁E", "C", "4", "P"}
    assert bpe_tokenize("Manuel", vocab) == ["▁Man", "uel"]
    assert bpe_tokenize("Zürich", vocab) is None
    n = write_hotwords_file([Entry("Manuel", [], 2.0), Entry("EC4P")], vocab, tmp_path / "hw.txt")
    lines = (tmp_path / "hw.txt").read_text().splitlines()
    assert n == len(lines) >= 2
    assert lines[0].endswith(":2.0")


def test_load_entries_accepts_old_string_format():
    entries = load_entries(["Foo", {"word": "Bar", "sounds_like": ["Baa"]}], "Manuel")
    assert [e.word for e in entries] == ["Foo", "Bar", "Manuel"]

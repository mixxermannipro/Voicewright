"""Golden tests for the rule cleanup (issue #92). One case per line in cases.tsv."""
import re

import pytest
from conftest import DATA

from voicewright.cleanup.rules import RuleOptions, clean, spoken_punctuation


def _cases():
    out = []
    for line in (DATA / "cleanup" / "cases.tsv").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        out.append((parts[0], parts[1], parts[2] if len(parts) > 2 else ""))
    return out


CASES = _cases()


def test_enough_cases():
    assert len(CASES) >= 90


@pytest.mark.parametrize("lang,raw,expected", CASES, ids=[c[1][:40] for c in CASES])
def test_golden(lang, raw, expected):
    assert clean(raw, RuleOptions(lang=lang)).text == expected


ISSUE_TABLE = [
    "Ich habe fünf Prozent Rabatt bekommen",
    "Der springende Punkt ist dass wir Zeit brauchen",
    "Das Komma ist ein Satzzeichen",
    "Wir treffen uns um zehn Punkt dreißig",
    "Bitte halt die Tür auf",
    "Das ist eben genau der Punkt",
    "also ich glaube das ist quasi richtig",
    "Ich war 22 22 Jahre alt",
]


@pytest.mark.parametrize("raw", ISSUE_TABLE)
def test_no_word_is_lost(raw):
    """No German sentence from the issue table loses a word."""
    out = clean(raw, RuleOptions(lang="de")).text.lower()
    for w in re.findall(r"[\wäöüß]+", raw.lower()):
        assert w in out, f"{w} missing in {out!r}"


def test_spoken_punctuation_off_by_default(config):
    assert config.get("spoken_punctuation") is False


@pytest.mark.parametrize("raw,expected", [
    ("Hallo Komma wie geht es Fragezeichen", "Hallo, wie geht es?"),
    ("Das ist gut Punkt Dann gehen wir", "Das ist gut. Dann gehen wir"),
    ("Das ist der springende Punkt", "Das ist der springende Punkt"),
    ("Wir treffen uns um zehn Punkt dreißig", "Wir treffen uns um zehn Punkt dreißig"),
    ("Erste Zeile neue Zeile zweite Zeile", "Erste Zeile\nzweite Zeile"),
    ("Schreib wörtlich Punkt hin", "Schreib Punkt hin"),
])
def test_spoken_punctuation_when_enabled(raw, expected):
    assert spoken_punctuation(raw, "de") == expected


def test_spoken_punctuation_full_clean():
    out = clean("Hallo Komma wie geht es Fragezeichen", RuleOptions(lang="de", spoken_punctuation=True)).text
    assert out == "Hallo, wie geht es?"

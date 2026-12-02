"""Word and name guard (issue #93)."""
import pytest

from voicewright.cleanup.guard import check, tokenize

NAMES = [
    ("Manuel", "Mandel"), ("Anna", "Anja"), ("Lukas", "Lucas"), ("Sophie", "Sofie"), ("Jürgen", "Jürgens"),
    ("Matthias", "Mathias"), ("Christoph", "Christof"), ("Magdalena", "Madlena"), ("Maximilian", "Maximillian"),
    ("Florian", "Floriana"), ("Stefan", "Stephan"), ("Simon", "Simone"), ("Markus", "Marcus"),
    ("Thomas", "Tomas"), ("Julian", "Juliane"), ("Robert", "Roberta"), ("Dimitri", "Dimitry"),
    ("Tuerker", "Türker"), ("Alexander", "Alexandra"), ("Lenny", "Lenni"), ("Steven", "Stephen"),
    ("Luis", "Louis"), ("Ronny", "Ronnie"), ("Michael", "Michel"), ("Mehmet", "Mehmed"), ("Ayşe", "Ayse"),
    ("Emre", "Emra"), ("Zeynep", "Zeynap"), ("Fatima", "Fatma"), ("Mohammed", "Muhammad"), ("Yusuf", "Josef"),
    ("Aleksandra", "Alexandra"), ("Dragan", "Dragon"), ("Milena", "Melina"), ("Katarzyna", "Katharina"),
    ("Wojciech", "Wojtek"), ("Jovana", "Johanna"), ("Sean", "Shawn"), ("Siobhan", "Shivon"),
    ("Hermine", "Hermann"), ("Gerold", "Gerald"), ("Valentina", "Valentin"),
]


@pytest.mark.parametrize("name,wrong", NAMES)
def test_name_change_rejected(name, wrong):
    assert not check(f"Hallo {name}, ich rufe dich morgen an", f"Hallo {wrong}, ich rufe dich morgen an.").ok


def test_examples_from_issue():
    assert not check("Hallo Manuel, wie geht es", "Hallo Mandel, wie geht es?").ok
    assert not check("Ich treffe Anna am 5. Mai", "Ich treffe Anja am 5. Mai.").ok


@pytest.mark.parametrize("src,out", [
    ("ähm ich glaube das passt", "Ich glaube, das passt."),
    ("uh I think so", "I think so."),
    ("Treffen am Montag nein ich meine am Dienstag", "Treffen am Dienstag."),
    ("Wir treffen uns um zehn Punkt dreißig", "Wir treffen uns um 10:30."),
    ("Ich war zweiundzwanzig Jahre alt", "Ich war 22 Jahre alt."),
    ("Das kostet fünf Prozent mehr", "Das kostet 5 % mehr."),
    ("ich ich weiß es nicht", "Ich weiß es nicht."),
    ("Die E-Mail an max at example punkt de", "Die E-Mail an max@example.de."),
    ("Das ist quasi fertig", "Das ist fertig."),
    ("hallo manuel wie geht es", "Hallo Manuel, wie geht es?"),
    ("Treffen mit Anna nein ich meine mit Jana", "Treffen mit Jana."),
])
def test_allowed_changes(src, out):
    r = check(src, out, lang="en" if src.startswith("uh") else "de")
    assert r.ok, r.reasons


@pytest.mark.parametrize("src,out", [
    ("Das ist nicht fertig", "Das ist fertig."),
    ("Wir gehen morgen ins Kino", "Morgen gehen wir ins Kino."),
    ("Ich komme um zehn", "Ich komme um elf."),
    ("Bitte halt die Tür auf", "Bitte die Tür auf."),
    ("Das kostet 20 Euro", "Das kostet 25 Euro."),
    ("Schreib an max@example.de", "Schreib an max@example.com."),
    ("Kurzer Satz hier", "Ein ganz anderer Satz wurde hier erfunden."),
    ("Wir treffen uns", ""),
])
def test_violations(src, out):
    assert not check(src, out).ok


def test_soft_fillers_can_be_disallowed():
    assert not check("Das ist quasi fertig", "Das ist fertig.", allow_soft_fillers=False).ok


def test_dictionary_word_protected_even_lowercase_source():
    assert not check("schick das an blasaditsch", "Schick das an Blasadich.", dictionary_words=["Blasaditsch"]).ok


def test_dialect_mode_allows_short_substitutions():
    assert check("i hob heit koa Zeit", "Ich habe heute keine Zeit.", dialect="bairisch").ok
    assert not check("i hob heit koa Zeit", "Ich habe heute keine Zeit.").ok


def test_tokenize_symbols():
    assert tokenize("5 % und 10:30", "de")[:2] == ["5", "prozent"]

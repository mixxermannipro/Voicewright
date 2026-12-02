import pytest

from voicewright.cleanup.numbers import de_word_to_int, normalize_number_token
from voicewright.metrics import name_hits, percentile, punctuation_accuracy, wer


@pytest.mark.parametrize("word,value", [("zehn", 10), ("zweiundzwanzig", 22), ("dreißig", 30),
                                        ("hundert", 100), ("dreihundertfünf", 305),
                                        ("zweitausendsechsundzwanzig", 2026), ("ein", None), ("Haus", None)])
def test_german_numbers(word, value):
    assert de_word_to_int(word) == value


def test_normalize_english():
    assert normalize_number_token("seven", "en") == "7"


def test_wer():
    assert wer("das ist ein test", "das ist ein test") == 0
    assert wer("das ist ein test", "das ist test") == 0.25
    assert wer("um zehn uhr", "um 10 Uhr") == 0


def test_name_hits():
    assert name_hits(["Manuel", "Anna"], "Hallo Manuel und Anja") == (1, 2)


def test_punct_and_percentile():
    assert punctuation_accuracy("Ja, gut.", "Ja, gut.") == 1.0
    assert percentile([1, 2, 3, 4], 50) == 2.5

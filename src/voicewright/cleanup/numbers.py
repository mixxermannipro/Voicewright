"""Number words to digits (German 0–9999, English 0–99).

Used by the guard so that "zehn" in the transcript and "10" in the AI output
count as the same word. Deliberately conservative: unknown words stay words.
"""
from __future__ import annotations

import re

_DE_UNITS = {
    "null": 0, "ein": 1, "eins": 1, "eine": 1, "einen": 1, "zwei": 2, "zwo": 2, "drei": 3,
    "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10,
    "elf": 11, "zwölf": 12, "dreizehn": 13, "vierzehn": 14, "fünfzehn": 15, "sechzehn": 16,
    "siebzehn": 17, "achtzehn": 18, "neunzehn": 19,
}
_DE_TENS = {"zwanzig": 20, "dreißig": 30, "dreissig": 30, "vierzig": 40, "fünfzig": 50,
            "sechzig": 60, "siebzig": 70, "achtzig": 80, "neunzig": 90}
_DE_UNIT_STEMS = {"ein": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6,
                  "sieben": 7, "acht": 8, "neun": 9}

_EN_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19,
}
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
            "seventy": 70, "eighty": 80, "ninety": 90}


def _de_below_100(w: str) -> int | None:
    if w in _DE_UNITS:
        return _DE_UNITS[w]
    if w in _DE_TENS:
        return _DE_TENS[w]
    m = re.fullmatch(r"(ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun)und(\w+zig|dreißig|dreissig)", w)
    if m and m.group(2) in _DE_TENS:
        return _DE_UNIT_STEMS[m.group(1)] + _DE_TENS[m.group(2)]
    return None


def de_word_to_int(word: str) -> int | None:
    w = word.lower()
    if not w or not w.isalpha():
        return None
    total = 0
    if "tausend" in w:
        head, _, w = w.partition("tausend")
        mult = 1 if head in ("", "ein") else _de_below_100(head)
        if mult is None:
            return None
        total += mult * 1000
        if not w:
            return total
    if "hundert" in w:
        head, _, w = w.partition("hundert")
        mult = 1 if head in ("", "ein") else _DE_UNIT_STEMS.get(head)
        if mult is None:
            return None
        total += mult * 100
        if not w:
            return total
    rest = _de_below_100(w)
    if rest is None:
        return None
    # "ein", "eine", "einen" alone are articles far more often than numbers.
    if total == 0 and w in ("ein", "eine", "einen"):
        return None
    return total + rest


def normalize_number_token(token: str, lang: str) -> str:
    """Return the digit form of a single number word, else the token itself."""
    t = token.lower()
    if re.fullmatch(r"\d+([.,]\d+)?", t):
        return t.replace(",", ".")
    if lang.startswith("de") or lang in ("", "auto"):
        v = de_word_to_int(t)
        if v is not None:
            return str(v)
    if lang.startswith("en") or lang in ("", "auto"):
        if t in _EN_UNITS or t in _EN_TENS:
            return str(_EN_UNITS.get(t, _EN_TENS.get(t)))
    return token

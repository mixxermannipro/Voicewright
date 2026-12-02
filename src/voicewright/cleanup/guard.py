"""Word-level guard: the AI may tidy text but must not change content.

Source (recogniser output) and AI output are split into normalised words and
aligned with a word-level edit distance. Every difference must be one of:

* deleting an unambiguous filler ("ähm", "uh") or, if allowed, a soft filler
  ("quasi", "sozusagen", "like")
* deleting a stutter repeat (a word equal to its neighbour)
* deleting an explicit self-correction (the marker "nein ich meine" / "I
  mean" plus at most six words right before it)
* a different number format (zehn = 10, "zehn Punkt dreißig" = 10:30,
  Prozent = %)
* spoken punctuation words, only if spoken punctuation is on
* in dialect mode: short dialect function words replaced by Standard German

Anything else - a replaced word, an added word, a changed order, a changed
name (Manuel -> Mandel, Anna -> Anja) - is a violation and the caller falls
back to the rule-cleaned text. Case and punctuation are ignored.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from voicewright.cleanup.numbers import normalize_number_token
from voicewright.cleanup.rules import FILLERS, SOFT_FILLERS, smart_format

_TOKEN = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+|www\.[\w\-]+(?:\.[\w\-]+)+|[\wÄÖÜäöüß']+|[%€&§$]")
_SYMBOLS = {"%": "prozent", "€": "euro", "&": "und", "§": "paragraf", "$": "dollar"}
_SYMBOLS_EN = {"%": "percent", "€": "euro", "&": "and", "§": "section", "$": "dollar"}
_SPOKEN_WORDS = {"punkt", "komma", "fragezeichen", "ausrufezeichen", "doppelpunkt", "semikolon",
                 "neue", "zeile", "neuer", "absatz", "period", "comma", "colon", "semicolon",
                 "question", "exclamation", "mark", "point", "new", "line", "paragraph", "full",
                 "stop", "wörtlich", "literal"}
_DECIMAL_WORDS = {"punkt", "komma", "point", "dot", "uhr"}
_MARKERS = {
    "de": [("ich", "meine"), ("ich", "mein"), ("ich", "meinte"), ("besser", "gesagt"),
           ("korrigiere",), ("korrektur",)],
    "en": [("i", "mean"), ("i", "meant"), ("no", "wait"), ("rather",)],
}
_MARKER_PREFIX = {"nein", "ne", "nee", "no", "sorry", "äh", "ähm", "uh", "um", "oh"}


@dataclass
class GuardResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    name_changes: list[tuple[str, str]] = field(default_factory=list)


def _fold(s: str) -> str:
    return (s.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
            .replace("ß", "ss"))


def tokenize(text: str, lang: str) -> list[str]:
    symbols = _SYMBOLS_EN if lang.startswith("en") else _SYMBOLS
    out: list[str] = []
    for raw in _TOKEN.findall(text):
        if "@" in raw or raw.lower().startswith("www."):
            out.append(raw.lower().rstrip("."))
            continue
        if raw in symbols:
            out.append(symbols[raw])
            continue
        for part in raw.replace("’", "'").split("'"):
            if part:
                out.append(normalize_number_token(part.lower(), lang))
    return out


def _split_times(text: str) -> str:
    # 10:30 -> "10 30"
    return re.sub(r"(\d{1,2}):(\d{2})", r"\1 \2", text)


def _align(a: list[str], b: list[str]) -> list[tuple[str, int, int]]:
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if _fold(a[i - 1]) == _fold(b[j - 1]) else 1
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost)
    ops: list[tuple[str, int, int]] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and _fold(a[i - 1]) == _fold(b[j - 1]) and dp[i][j] == dp[i - 1][j - 1]:
            ops.append(("eq", i - 1, j - 1))
            i, j = i - 1, j - 1
        elif i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            ops.append(("del", i - 1, -1))
            i -= 1
        elif j > 0 and dp[i][j] == dp[i][j - 1] + 1:
            ops.append(("ins", -1, j - 1))
            j -= 1
        else:
            ops.append(("sub", i - 1, j - 1))
            i, j = i - 1, j - 1
    return ops[::-1]


def _correction_positions(tokens: list[str], lang: str) -> set[int]:
    allowed: set[int] = set()
    for marker in _MARKERS.get(lang, []):
        n = len(marker)
        for k in range(1, len(tokens) - n):
            if tuple(tokens[k:k + n]) != marker:
                continue
            start = k
            while start > 0 and tokens[start - 1] in _MARKER_PREFIX:
                start -= 1
            allowed.update(range(max(0, start - 6), k + n))
    return allowed


def protected_words(source: str, dictionary_words: list[str]) -> set[str]:
    """Dictionary words, the user's name and mid-sentence capitalised words."""
    prot = {w.lower() for w in dictionary_words if w}
    if source != source.lower():
        for m in re.finditer(r"[\wÄÖÜäöüß']+", source):
            word = m.group(0)
            before = source[:m.start()].rstrip()
            if word[:1].isupper() and before and before[-1] not in ".!?:\n" and len(word) > 2:
                prot.add(word.lower())
    return prot


def check(source: str, output: str, *, lang: str = "de", dictionary_words: list[str] | None = None,
          allow_soft_fillers: bool = True, spoken_punctuation: bool = False,
          dialect: str = "standard") -> GuardResult:
    if not output.strip():
        return GuardResult(False, ["empty"])
    lang = "en" if lang.startswith("en") else "de"
    a = tokenize(_split_times(smart_format(source)), lang)
    b = tokenize(_split_times(output), lang)
    prot = protected_words(source, dictionary_words or [])
    fillers = set(FILLERS[lang]) | (set(SOFT_FILLERS[lang]) if allow_soft_fillers else set())
    correction = _correction_positions(a, lang)
    dialect_mode = dialect not in ("", "standard")
    reasons: list[str] = []
    names: list[tuple[str, str]] = []
    allowed_deleted: list[str] = []

    for op, i, j in _align(a, b):
        if op == "eq":
            continue
        if op == "del":
            w = a[i]
            ok = (w in fillers or i in correction
                  or (spoken_punctuation and w in _SPOKEN_WORDS)
                  or (((i > 0 and a[i - 1] == w) or (i + 1 < len(a) and a[i + 1] == w))
                      and not w.isdigit() and w not in prot)
                  or (w in _DECIMAL_WORDS and 0 < i < len(a) - 1
                      and a[i - 1].replace(".", "").isdigit()
                      and a[i + 1].replace(".", "").isdigit()))
            if ok:
                allowed_deleted.append(w)
                continue
            reasons.append(f"deleted:{w}")
        elif op == "ins":
            w = b[j]
            if dialect_mode and len(w) <= 5 and w not in prot:
                continue
            reasons.append(f"inserted:{w}")
        else:  # sub
            s, o = a[i], b[j]
            if s.replace(".", "") == o.replace(".", ""):
                continue
            if dialect_mode and len(s) <= 4 and s not in prot and not s.isdigit():
                continue
            if s in prot or s.isdigit() or o.isdigit():
                names.append((s, o))
            reasons.append(f"replaced:{s}->{o}")

    effective = len(a) - len(allowed_deleted)
    if effective > 5 and len(b) < 0.6 * effective:
        reasons.append("too_short")
    for p in prot:
        if p in a and a.count(p) - allowed_deleted.count(p) > b.count(p):
            if not any(r.startswith(("deleted:" + p, "replaced:" + p)) for r in reasons):
                reasons.append(f"lost:{p}")
    return GuardResult(not reasons, reasons, names)

"""Quality metrics shared by tests and benchmark scripts."""
from __future__ import annotations

import re

from voicewright.cleanup.numbers import normalize_number_token

_W = re.compile(r"[\wÄÖÜäöüß']+")


def words(text: str, lang: str = "de") -> list[str]:
    return [normalize_number_token(w.lower(), lang) for w in _W.findall(text or "")]


def _edits(a: list, b: list) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def wer(reference: str, hypothesis: str, lang: str = "de") -> float:
    ref, hyp = words(reference, lang), words(hypothesis, lang)
    if not ref:
        return 0.0 if not hyp else 1.0
    return _edits(ref, hyp) / len(ref)


def name_hits(names: list[str], hypothesis: str) -> tuple[int, int]:
    """(found, total) – exact spelling, case-sensitive, whole word."""
    found = sum(1 for n in names
                if re.search(rf"(?<![\wÄÖÜäöüß]){re.escape(n)}(?![\wÄÖÜäöüß])", hypothesis or ""))
    return found, len(names)


def punctuation_accuracy(reference: str, hypothesis: str) -> float:
    marks = ".,?!:;"
    ref = [c for c in reference if c in marks]
    hyp = [c for c in hypothesis if c in marks]
    if not ref:
        return 1.0 if not hyp else 0.0
    return max(0.0, 1 - _edits(ref, hyp) / len(ref))


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    k = (len(v) - 1) * p / 100
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)

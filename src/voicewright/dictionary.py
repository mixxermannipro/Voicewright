"""Personal dictionary: names and terms that must be recognised correctly.

Layers, strongest first:

1. **Hotwords** for transducer models (Parakeet via sherpa-onnx
   ``modified_beam_search``). See ``engines/sherpa.py``.
2. **Prompt / keyterm hints** for Whisper (``initial_prompt``) and cloud
   providers that accept vocabulary hints.
3. **Post-correction** for every engine: a recognised word that sounds like a
   dictionary entry (Kölner Phonetik for German, Soundex for English) and is
   spelled almost the same is replaced by the entry. Explicit ``sounds_like``
   variants are always replaced. Words directly after an article or a
   possessive are never touched ("meinen Mantel" stays).
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

WORD = r"[\wÄÖÜäöüß'’\-]+"


@dataclass
class Entry:
    word: str
    sounds_like: list[str] = field(default_factory=list)
    weight: float = 1.5

    @classmethod
    def from_any(cls, raw) -> Entry | None:
        if isinstance(raw, str):
            return cls(raw.strip()) if raw.strip() else None
        if isinstance(raw, dict) and str(raw.get("word", "")).strip():
            return cls(str(raw["word"]).strip(),
                       [s.strip() for s in raw.get("sounds_like", []) if str(s).strip()],
                       float(raw.get("weight", 1.5) or 1.5))
        return None

    def to_dict(self) -> dict:
        return {"word": self.word, "sounds_like": self.sounds_like, "weight": self.weight}


def load_entries(config_value, user_name: str = "", extra: Iterable[str] = ()) -> list[Entry]:
    entries: list[Entry] = []
    seen: set[str] = set()
    for raw in list(config_value or []) + ([user_name] if user_name else []) + list(extra):
        e = Entry.from_any(raw)
        if e and e.word.lower() not in seen:
            seen.add(e.word.lower())
            entries.append(e)
    return entries


# ---------------------------------------------------------------------------
# Import / export (one entry per line: word | variant, variant | weight)
# ---------------------------------------------------------------------------
def export_text(entries: list[Entry]) -> str:
    lines = ["# Voicewright Wörterbuch: Wort | ähnlich klingende Schreibweisen | Gewicht"]
    for e in entries:
        lines.append(f"{e.word} | {', '.join(e.sounds_like)} | {e.weight:g}")
    return "\n".join(lines) + "\n"


def import_text(text: str) -> list[Entry]:
    out: list[Entry] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        word = parts[0]
        variants = [v.strip() for v in parts[1].split(",")] if len(parts) > 1 and parts[1] else []
        try:
            weight = float(parts[2]) if len(parts) > 2 and parts[2] else 1.5
        except ValueError:
            weight = 1.5
        if word:
            out.append(Entry(word, [v for v in variants if v], weight))
    return out


# ---------------------------------------------------------------------------
# Phonetics
# ---------------------------------------------------------------------------
def _fold(s: str) -> str:
    s = s.lower().replace("ß", "ss").replace("ä", "a").replace("ö", "o").replace("ü", "u")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if c.isalpha())


def koelner_phonetik(word: str) -> str:
    w = _fold(word)
    if not w:
        return ""
    codes: list[str] = []
    for i, c in enumerate(w):
        prev = w[i - 1] if i > 0 else ""
        nxt = w[i + 1] if i + 1 < len(w) else ""
        if c in "aeijouy":
            code = "0"
        elif c == "h":
            code = ""
        elif c == "b":
            code = "1"
        elif c == "p":
            code = "3" if nxt == "h" else "1"
        elif c in "dt":
            code = "8" if nxt and nxt in "csz" else "2"
        elif c in "fvw":
            code = "3"
        elif c in "gkq":
            code = "4"
        elif c == "c":
            if i == 0:
                code = "4" if nxt and nxt in "ahkloqrux" else "8"
            elif prev in "sz":
                code = "8"
            else:
                code = "4" if nxt and nxt in "ahkoqux" else "8"
        elif c == "x":
            code = "8" if prev and prev in "ckq" else "48"
        elif c == "l":
            code = "5"
        elif c in "mn":
            code = "6"
        elif c == "r":
            code = "7"
        elif c in "sz":
            code = "8"
        else:
            code = ""
        codes.append(code)
    dedup = ""
    for ch in "".join(codes):
        if not dedup or dedup[-1] != ch:
            dedup += ch
    return dedup[0] + dedup[1:].replace("0", "") if dedup else ""


def soundex(word: str) -> str:
    w = _fold(word)
    if not w:
        return ""
    table = {**dict.fromkeys("bfpv", "1"), **dict.fromkeys("cgjkqsxz", "2"),
             **dict.fromkeys("dt", "3"), "l": "4", **dict.fromkeys("mn", "5"), "r": "6"}
    out = w[0].upper()
    last = table.get(w[0], "")
    for c in w[1:]:
        code = table.get(c, "")
        if code and code != last:
            out += code
        if c not in "hw":
            last = code
    return (out + "000")[:4]


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def similar(heard: str, target: str, lang: str = "de", weight: float = 1.5) -> bool:
    """High-confidence match only. Used for post-correction."""
    a, b = _fold(heard), _fold(target)
    if not a or not b or a == b or a[0] != b[0]:
        return False
    ratio = levenshtein(a, b) / max(len(a), len(b))
    phon = (koelner_phonetik(a) == koelner_phonetik(b)) if lang != "en" else (soundex(a) == soundex(b))
    limit = 0.2 + 0.05 * max(0.0, min(weight, 3.0) - 1.0)
    if len(b) <= 4:
        return phon and ratio <= 0.25
    return ratio <= limit or (phon and ratio <= 0.4)


# ---------------------------------------------------------------------------
# Post-correction
# ---------------------------------------------------------------------------
@dataclass
class Correction:
    heard: str
    replaced_by: str


_DETERMINERS_DE = {
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "einer", "eines",
    "kein", "keine", "keinen", "mein", "meine", "meinen", "meinem", "dein", "deine", "deinen",
    "sein", "seine", "seinen", "ihr", "ihre", "ihren", "unser", "unsere", "unseren", "euer",
    "diese", "dieser", "diesen", "dieses", "jede", "jeder", "jeden", "welche", "welchen",
}
_DETERMINERS_EN = {"the", "a", "an", "my", "your", "his", "her", "our", "their", "this",
                   "that", "these", "those"}


def correct(text: str, entries: list[Entry], lang: str = "de") -> tuple[str, list[Correction]]:
    if not entries or not text:
        return text, []
    fixes: list[Correction] = []
    # 1) explicit variants, longest first, whole words
    variants = sorted(((v, e.word) for e in entries for v in e.sounds_like), key=lambda x: -len(x[0]))
    for heard, word in variants:
        rx = re.compile(rf"(?<![\wÄÖÜäöüß]){re.escape(heard)}(?![\wÄÖÜäöüß])", re.IGNORECASE)
        if rx.search(text):
            text = rx.sub(word, text)
            fixes.append(Correction(heard, word))
    # 2) same word in other case, fuzzy single-word entries
    singles = [e for e in entries if re.fullmatch(WORD, e.word)]
    if not singles:
        return text, fixes
    known = {e.word.lower(): e.word for e in entries}
    dets = _DETERMINERS_EN if lang.startswith("en") else _DETERMINERS_DE
    source = text

    def repl(m: re.Match) -> str:
        token = m.group(0)
        if token.lower() in known:
            proper = known[token.lower()]
            if proper != token:
                fixes.append(Correction(token, proper))
            return proper
        if len(token) < 3:
            return token
        before = re.findall(WORD, source[max(0, m.start() - 20):m.start()])
        if before and before[-1].lower() in dets:
            return token
        for e in singles:
            if similar(token, e.word, lang, e.weight):
                fixes.append(Correction(token, e.word))
                return e.word
        return token

    return re.sub(WORD, repl, text), fixes


# ---------------------------------------------------------------------------
# Hints for engines
# ---------------------------------------------------------------------------
def prompt_hint(entries: list[Entry], max_chars: int = 200) -> str:
    """Comma-separated list for Whisper initial_prompt / cloud prompts."""
    out: list[str] = []
    total = 0
    for e in sorted(entries, key=lambda e: -e.weight):
        if total + len(e.word) + 2 > max_chars:
            break
        out.append(e.word)
        total += len(e.word) + 2
    return ", ".join(out)


def load_vocab(tokens_txt: Path) -> set[str]:
    vocab: set[str] = set()
    for line in tokens_txt.read_text(encoding="utf-8").splitlines():
        parts = line.rsplit(" ", 1)
        if parts and parts[0]:
            vocab.add(parts[0])
    return vocab


def bpe_tokenize(word: str, vocab: set[str]) -> list[str] | None:
    """Greedy longest-match split into SentencePiece pieces ("▁Man", "uel")."""
    pieces: list[str] = []
    text = "▁" + word.replace(" ", "▁")
    i = 0
    while i < len(text):
        for j in range(len(text), i, -1):
            if text[i:j] in vocab:
                pieces.append(text[i:j])
                i = j
                break
        else:
            return None
    return pieces


def write_hotwords_file(entries: list[Entry], vocab: set[str], path: Path) -> int:
    """sherpa-onnx hotwords: one entry per line, pre-tokenised, ``:score`` suffix."""
    lines: list[str] = []
    for e in entries:
        forms = [e.word, e.word.lower()] if e.word[:1].isupper() else [e.word]
        for form in forms:
            toks = bpe_tokenize(form, vocab)
            if toks:
                lines.append(" ".join(toks) + f" :{max(0.5, min(e.weight, 4.0)):.1f}")
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return len(lines)

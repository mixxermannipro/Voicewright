"""Dialects and accents: output stays Standard German (Schriftdeutsch).

Effects of the "Dialekt/Akzent" setting:
* ``hotwords()``  – standard spellings frequent in that region are added to
  the dictionary biasing (Servus, Semmel, Brezel ...).
* ``normalize()`` – high-confidence mapping of typical dialect forms that a
  recogniser writes phonetically ("heit" -> "heute"). Only whole words, only
  forms that are not Standard German words themselves.
* ``prompt_hint()`` – one sentence for the AI cleanup prompt.
* ``prefer_accurate()`` – recommend the most accurate recognition.

The lists are a starting point. Real measurements (docs/dialect.md,
scripts/bench_asr.py) decide what stays.
"""
from __future__ import annotations

import re

LABELS = {
    "standard": "Hochdeutsch (Standard)",
    "bairisch": "Bairisch",
    "oesterreichisch": "Österreichisch",
    "schweizerdeutsch": "Schweizerdeutsch",
    "schwaebisch": "Schwäbisch",
    "fraenkisch": "Fränkisch",
}

# dialect form (lowercase) -> standard spelling. Identity entries are protected
# (they would otherwise be changed by a shorter rule, e.g. "di" in "pfiat di").
_MAPS: dict[str, dict[str, str]] = {
    "bairisch": {
        "griaß di": "grüß dich", "griaß eich": "grüß euch", "griaß god": "grüß Gott",
        "pfiat di": "pfiat di", "servas": "servus",
        "heit": "heute", "heid": "heute", "morgn": "morgen", "nix": "nichts",
        "ned": "nicht", "net": "nicht", "i": "ich",
        "mi": "mich", "di": "dich", "mia": "wir", "is": "ist", "hob": "habe", "hod": "hat",
        "gsagt": "gesagt", "gmacht": "gemacht", "gschafft": "geschafft",
        "gscheit": "gescheit", "g'scheit": "gescheit", "gscheid": "gescheit",
        "a bissl": "ein bisschen", "a bisserl": "ein bisschen", "bissl": "bisschen",
        "bisserl": "bisschen", "a weng": "ein wenig", "dahoam": "daheim", "hoam": "heim",
        "brezn": "Brezel", "oida": "Alter", "freili": "freilich",
        "scho": "schon", "aa": "auch", "nimma": "nicht mehr", "gell": "gell",
        "wos": "was", "wia": "wie", "kimmt": "kommt",
    },
    "oesterreichisch": {
        "heit": "heute", "nix": "nichts", "ned": "nicht", "i": "ich", "is": "ist",
        "a bissl": "ein bisschen", "bissl": "bisschen", "oida": "Alter", "scho": "schon",
        "griaß di": "grüß dich", "baba": "baba",
    },
    "schweizerdeutsch": {
        "grüezi": "Grüezi", "nöd": "nicht", "nüt": "nichts", "isch": "ist", "chunt": "kommt",
        "hüt": "heute", "öppis": "etwas",
    },
    "schwaebisch": {
        "net": "nicht", "nix": "nichts", "isch": "ist", "hen": "haben",
        "a bissle": "ein bisschen", "bissle": "bisschen", "heit": "heute", "gschwind": "geschwind",
    },
    "fraenkisch": {
        "fei": "fei", "net": "nicht", "nix": "nichts", "heit": "heute", "is": "ist",
        "a weng": "ein wenig", "weng": "wenig",
    },
}

_HOTWORDS = {
    "bairisch": ["Servus", "Grüß Gott", "Semmel", "Brezel", "Weißwurst", "Biergarten", "gell", "fei", "mei"],
    "oesterreichisch": ["Servus", "Jänner", "Feber", "heuer", "Paradeiser", "Erdäpfel", "Topfen"],
    "schweizerdeutsch": ["Grüezi", "Velo", "Trottoir", "parkieren", "Znüni"],
    "schwaebisch": ["Spätzle", "Maultaschen", "Brezel", "Grüß Gott"],
    "fraenkisch": ["Schäufele", "Bratwurst", "Grüß Gott", "fei"],
}

_PROMPT = {
    "bairisch": "Die Eingabe kann bairisch gefärbt sein. Gib sie in Standard-Schriftdeutsch "
                "wieder, ohne Inhalt zu ändern. Namen und Fachwörter bleiben unverändert.",
    "oesterreichisch": "Die Eingabe kann österreichisch gefärbt sein. Gib sie in Standard-"
                       "Schriftdeutsch wieder, österreichische Standardwörter (Jänner, heuer) bleiben.",
    "schweizerdeutsch": "Die Eingabe kann schweizerdeutsch gefärbt sein. Gib sie in Standard-"
                        "Schriftdeutsch (Schweizer Rechtschreibung mit ss statt ß) wieder.",
    "schwaebisch": "Die Eingabe kann schwäbisch gefärbt sein. Gib sie in Standard-Schriftdeutsch wieder.",
    "fraenkisch": "Die Eingabe kann fränkisch gefärbt sein. Gib sie in Standard-Schriftdeutsch wieder.",
}

_B = r"(?<![\wÄÖÜäöüß'])"
_E = r"(?![\wÄÖÜäöüß'])"


def hotwords(dialect: str) -> list[str]:
    return list(_HOTWORDS.get(dialect, []))


def prompt_hint(dialect: str) -> str:
    return _PROMPT.get(dialect, "")


def normalize(text: str, dialect: str) -> str:
    mapping = _MAPS.get(dialect)
    if not mapping or not text:
        return text
    keep: dict[str, str] = {}

    def protect(m: re.Match) -> str:
        key = f"\x00{len(keep)}\x00"
        keep[key] = m.group(0)
        return key

    for src in sorted(mapping, key=len, reverse=True):
        dst = mapping[src]
        if dst == src:
            text = re.sub(_B + re.escape(src) + _E, protect, text, flags=re.IGNORECASE)
            continue
        rx = re.compile(_B + re.escape(src) + _E, re.IGNORECASE)

        def repl(m: re.Match, dst=dst) -> str:
            if dst[:1].isupper():
                return dst
            return dst[:1].upper() + dst[1:] if m.group(0)[:1].isupper() else dst
        text = rx.sub(repl, text)
    for key, value in keep.items():
        text = text.replace(key, value)
    return text


def prefer_accurate(dialect: str) -> bool:
    """Dialect speech benefits from the most accurate model available."""
    return dialect not in ("", "standard")

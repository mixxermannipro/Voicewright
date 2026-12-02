"""Rule-based cleanup that never replaces words.

What the rules may do
  * remove unambiguous fillers per language (German: ähm, äh, ehm, öhm, hm;
    English: um, uh, uhm, erm). "um", "also", "halt", "eben", "quasi",
    "genau" stay in German because they carry meaning.
  * remove stutter repeats of function words ("ich ich", "the the"), never
    numbers, names or intentional doubles ("nein nein", "bye bye", "die die").
  * apply an explicit self-correction ("am Montag, nein ich meine am Dienstag")
    only when the corrected phrase starts with a word that also appears just
    before the marker and replaces at most as many words as it brings.
  * format spoken e-mail and web addresses ("max at example punkt de" ->
    "max@example.de") when the last part is a known top-level domain.
  * spoken punctuation only when switched on (off by default), with a
    literal escape ("wörtlich Punkt").
  * commas before "dass", "weil", "obwohl", "sondern", "sodass", a comma
    after a leading interjection ("Ja, ich ..."), capitalisation of sentence
    starts, spacing, a final full stop.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

WORD = r"[\wÄÖÜäöüß'’\-]+"

FILLERS = {
    "de": ("ähm", "äh", "ähh", "ehm", "öhm", "öh", "hm", "hmm", "äähm", "ääh"),
    "en": ("um", "umm", "uh", "uhh", "uhm", "erm", "er", "hmm", "hm"),
}
# Words the AI (not the rules) may drop. The guard allows these deletions.
SOFT_FILLERS = {
    "de": ("quasi", "sozusagen", "irgendwie"),
    "en": ("like", "basically", "actually"),
}

STUTTER = {
    "de": {"ich", "du", "wir", "ihr", "und", "aber", "oder", "ein", "eine", "einen", "ist",
           "bin", "habe", "hab", "im", "am", "mit", "für", "zu", "auf", "in", "es", "er", "man"},
    "en": {"i", "the", "a", "an", "and", "to", "we", "you", "it", "is", "of", "in", "on",
           "my", "so", "but"},
}

CORRECTION_MARKERS = {
    "de": r"(?:(?:äh|ähm|oh)\s+)?(?:nein|ne|nee)?[,\s]*(?:ich\s+meine?|ich\s+meinte|besser\s+gesagt|korrigiere|korrektur)",
    "en": r"(?:(?:uh|um|oh)\s+)?(?:no|sorry)?[,\s]*(?:i\s+mean|i\s+meant|no\s+wait|rather)",
}

TLDS = {"de", "com", "org", "net", "at", "ch", "eu", "io", "info", "edu", "gov", "uk", "fr",
        "it", "es", "nl", "be", "pl", "cz", "dk", "se", "no", "fi", "us", "co", "dev", "app",
        "ai", "biz", "online", "shop", "audi", "vw"}

_DE_STOP = {"und", "der", "die", "das", "ist", "nicht", "ich", "wir", "ein", "eine", "mit",
            "auf", "für", "zu", "den", "dem", "sie", "es", "auch", "dass", "habe", "bin",
            "wie", "was", "noch", "schon"}
_EN_STOP = {"the", "and", "is", "not", "i", "we", "a", "an", "with", "on", "for", "to",
            "you", "it", "also", "that", "have", "am", "are", "what", "how", "this"}


@dataclass
class RuleOptions:
    lang: str = "de"
    spoken_punctuation: bool = False
    smart_format: bool = True
    final_period: bool = True


@dataclass
class RuleResult:
    text: str
    corrections: list[str] = field(default_factory=list)


def detect_language(text: str, hint: str = "") -> str:
    hint = (hint or "").lower()
    if hint.startswith("de"):
        return "de"
    if hint.startswith("en"):
        return "en"
    words = [w.lower() for w in re.findall(WORD, text)]
    de = sum(w in _DE_STOP for w in words) + sum(ch in "äöüß" for ch in text.lower())
    en = sum(w in _EN_STOP for w in words)
    return "en" if en > de else "de"


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------
def remove_fillers(text: str, lang: str) -> str:
    words = "|".join(re.escape(f) for f in FILLERS.get(lang, ()))
    if not words:
        return text
    pattern = re.compile(rf"(?<![\wÄÖÜäöüß\-])(?:{words})(?![\wÄÖÜäöüß\-])[,.…]*\s*", re.IGNORECASE)
    return pattern.sub("", text)


def collapse_stutter(text: str, lang: str) -> str:
    allowed = STUTTER.get(lang, set())
    pattern = re.compile(rf"(?<![\wÄÖÜäöüß])({WORD})(?:[,\s]+\1)+(?![\wÄÖÜäöüß])", re.IGNORECASE)
    out = text
    for m in list(pattern.finditer(text))[::-1]:
        w = m.group(1).lower()
        if w in allowed and not w.isdigit():
            out = out[:m.start()] + m.group(1) + out[m.end():]
    return out


def apply_self_corrections(text: str, lang: str) -> tuple[str, list[str]]:
    marker = CORRECTION_MARKERS.get(lang)
    if not marker:
        return text, []
    done: list[str] = []
    rx = re.compile(rf"[,\s]+{marker}[,:\s]+", re.IGNORECASE)
    for _ in range(3):
        m = rx.search(text)
        if not m:
            break
        left, right = text[:m.start()], text[m.end():]
        first = re.match(WORD, right)
        if not first:
            break
        anchor = first.group(0).lower()
        hit = None
        for w in reversed(list(re.finditer(WORD, left))[-7:]):
            if w.group(0).lower() == anchor:
                hit = w
                break
        if hit is None:
            break
        dropped = left[hit.start():].strip()
        replacement = re.split(r"[.!?\n]", right, maxsplit=1)[0]
        # Only when the correction is at least as long as what it replaces:
        # "um drei an, nein ich meine um vier" would otherwise lose "an".
        if len(re.findall(WORD, dropped)) > len(re.findall(WORD, replacement)):
            break
        text = left[:hit.start()] + right
        done.append(dropped)
    return text, done


def smart_format(text: str) -> str:
    """Spoken e-mail and web addresses. Only fires on a known top-level domain."""
    tld = "|".join(sorted(TLDS, key=len, reverse=True))
    dot = r"\s+(?:punkt|dot)\s+"
    email = re.compile(
        rf"(?<![\w@])([a-z0-9][\w\-]*(?:{dot}[a-z0-9][\w\-]*)*)\s+(?:at|ät|@)\s+"
        rf"([a-z0-9][\w\-]*(?:{dot}[a-z0-9][\w\-]*)*){dot}({tld})(?![\w])",
        re.IGNORECASE)

    def mail(m: re.Match) -> str:
        user = re.sub(dot, ".", m.group(1), flags=re.IGNORECASE)
        host = re.sub(dot, ".", m.group(2), flags=re.IGNORECASE)
        return f"{user}@{host}.{m.group(3)}".lower()

    text = email.sub(mail, text)
    web = re.compile(rf"(?<![\w.])(www(?:{dot}[a-z0-9][\w\-]*)+){dot}({tld})(?![\w])", re.IGNORECASE)
    return web.sub(lambda m: (re.sub(dot, ".", m.group(1), flags=re.IGNORECASE) + "." + m.group(2)).lower(), text)


_SPOKEN = {
    "de": [("neuer absatz", "\n\n"), ("neue zeile", "\n"), ("fragezeichen", "?"),
           ("ausrufezeichen", "!"), ("doppelpunkt", ":"), ("semikolon", ";"),
           ("punkt", "."), ("komma", ",")],
    "en": [("new paragraph", "\n\n"), ("new line", "\n"), ("question mark", "?"),
           ("exclamation mark", "!"), ("exclamation point", "!"), ("colon", ":"),
           ("semicolon", ";"), ("full stop", "."), ("period", "."), ("comma", ",")],
}
_AMBIGUOUS = {"punkt", "komma", "doppelpunkt", "period", "comma", "colon"}
_DETERMINERS = {"der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem",
                "einer", "kein", "keine", "keinen", "diesen", "dieser", "dieses", "jeden",
                "mein", "dein", "sein", "unser", "the", "a", "an", "this", "that", "every", "um"}
_NUMBER_WORDS = {"null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht",
                 "neun", "zehn", "elf", "zwölf", "zwanzig", "dreißig", "vierzig", "fünfzig",
                 "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
                 "ten", "fifteen", "thirty", "forty", "fifty"}


def spoken_punctuation(text: str, lang: str) -> str:
    rules = _SPOKEN.get(lang, [])
    literal = "wörtlich" if lang == "de" else "literal"
    protected: dict[str, str] = {}

    def protect(m: re.Match) -> str:
        key = f"\x00{len(protected)}\x00"
        protected[key] = m.group(1)
        return key

    text = re.sub(rf"\b{literal}\s+({WORD})", protect, text, flags=re.IGNORECASE)
    for phrase, mark in rules:
        rx = re.compile(rf"(\S*)\s+{phrase}(?=(\s+\S+)|\s*$)", re.IGNORECASE)

        def repl(m: re.Match, phrase=phrase, mark=mark) -> str:
            prev = m.group(1)
            nxt = (m.group(2) or "").strip()
            if phrase in _AMBIGUOUS:
                pw = prev.lower().strip(",.")
                if pw in _DETERMINERS or (pw.isalpha() and pw.islower() and len(pw) > 3
                                          and pw.endswith(("e", "en", "er", "es", "em"))):
                    return m.group(0)
                if nxt and (nxt[0].isdigit() or nxt.lower() in _NUMBER_WORDS):
                    return m.group(0)
            return prev + mark
        text = rx.sub(repl, text)
    for key, word in protected.items():
        text = text.replace(key, word)
    return re.sub(r"\n[ \t]+", "\n", text)


_SUBORD = ("dass", "weil", "obwohl", "sondern", "sodass")
_DASS_PREFIX = {"so", "ohne", "als", "anstatt", "statt", "außer", "bis", "kaum", "nur", "ehe"}
_INTERJ = r"(?:also|ja|nein|okay|ok|gut|naja|na\s+ja|danke|bitte)"
_PRON = r"(?:ich|du|er|sie|es|wir|ihr|man|das|die|der|dann)"


def add_commas(text: str, lang: str) -> str:
    if lang != "de":
        return text
    words = list(re.finditer(WORD, text))
    inserts: list[int] = []
    for i, w in enumerate(words):
        if w.group(0).lower() not in _SUBORD or i == 0:
            continue
        target = w
        if w.group(0).lower() == "dass" and words[i - 1].group(0).lower() in _DASS_PREFIX:
            if i - 1 == 0:
                continue
            target = words[i - 1]
        before = text[:target.start()].rstrip()
        if not before or before[-1] in ",.;:!?(\n":
            continue
        inserts.append(len(before))
    for pos in sorted(set(inserts), reverse=True):
        text = text[:pos] + "," + text[pos:]
    return re.sub(rf"(^|[.!?]\s+)({_INTERJ})\s+({_PRON})\b", r"\1\2, \3", text, flags=re.IGNORECASE)


def fix_spacing(text: str) -> str:
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t]+", " ", line).strip()
        line = re.sub(r"\s+([,.!?;:])", r"\1", line)
        line = re.sub(r"([,;])(?=[A-Za-zÄÖÜäöüß])", r"\1 ", line)
        line = re.sub(r"([,.;:!?])\1+", r"\1", line)
        lines.append(line)
    return "\n".join(lines).strip(" ")


def capitalize(text: str, lang: str) -> str:
    def up(m: re.Match) -> str:
        return m.group(1) + m.group(2).upper()
    text = re.sub(r"(^\s*|[.!?]\s+|\n\s*)([a-zäöü])", up, text)
    if lang == "en":
        text = re.sub(r"(?<![\w'])i(?=(\s|'|’|$|[,.!?]))", "I", text)
    return text


def final_period(text: str) -> str:
    stripped = text.rstrip()
    if len(re.findall(WORD, stripped)) < 2:
        return text
    if stripped and (stripped[-1].isalnum() or stripped[-1] in ")\"'”’"):
        return stripped + "."
    return text


# ---------------------------------------------------------------------------
def clean(text: str, options: RuleOptions | None = None) -> RuleResult:
    opts = options or RuleOptions()
    lang = detect_language(text, opts.lang)
    t = text.strip()
    if not t:
        return RuleResult("")
    if opts.smart_format:
        t = smart_format(t)
    t = remove_fillers(t, lang)
    t = collapse_stutter(t, lang)
    t, corrections = apply_self_corrections(t, lang)
    if opts.spoken_punctuation:
        t = spoken_punctuation(t, lang)
    t = fix_spacing(t)
    t = add_commas(t, lang)
    t = fix_spacing(t)
    t = capitalize(t, lang)
    if opts.final_period:
        t = final_period(t)
    return RuleResult(t, corrections)


def light_normalize(text: str, lang: str) -> str:
    """Spacing and sentence-start capitals only; used after the AI step."""
    return capitalize(fix_spacing(text), detect_language(text, lang))

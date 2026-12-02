"""Shortcut strings: parsing, display, portal triggers and collision hints.

Canonical form: lower-case, ``+``-separated, modifiers first in a fixed order,
for example ``ctrl+shift+space``, ``f9``, ``ctrl_r`` (right Ctrl alone),
``meta+alt+d``.
"""
from __future__ import annotations

from dataclasses import dataclass

MODIFIERS = ("ctrl", "alt", "shift", "meta")
SIDE_KEYS = {"ctrl_r": "Strg rechts", "ctrl_l": "Strg links", "alt_r": "AltGr / Alt rechts",
             "shift_r": "Umschalt rechts", "meta_r": "Meta rechts"}
ALIASES = {"control": "ctrl", "strg": "ctrl", "super": "meta", "win": "meta", "cmd": "meta",
           "logo": "meta", "option": "alt", "umschalt": "shift", "leertaste": "space",
           "spacebar": "space", "esc": "escape", "return": "enter"}

# Known system or very common app shortcuts. Shown as warnings only.
COLLISIONS = {
    "ctrl+c": "Kopieren", "ctrl+v": "Einfügen", "ctrl+x": "Ausschneiden", "ctrl+z": "Rückgängig",
    "ctrl+a": "Alles markieren", "ctrl+s": "Speichern", "ctrl+space": "Eingabemethode / Autovervollständigung",
    "alt+tab": "Fensterwechsel", "alt+f4": "Fenster schließen", "alt+space": "KRunner (KDE)",
    "alt+f2": "KRunner (KDE)", "meta+l": "Bildschirm sperren",
    "meta+d": "Desktop anzeigen", "meta+e": "Dateimanager", "meta+v": "Zwischenablage-Verlauf (KDE/Windows)",
    "meta+space": "Sprache/Eingabe wechseln (Windows) bzw. KRunner", "meta+h": "Diktat (Windows)",
    "ctrl+alt+delete": "System", "ctrl+alt+t": "Terminal", "print": "Bildschirmfoto",
    "ctrl+shift+v": "Einfügen ohne Format / Terminal-Einfügen", "ctrl+shift+c": "Terminal-Kopieren",
    "ctrl+shift+escape": "Taskmanager",
}


@dataclass(frozen=True)
class Shortcut:
    modifiers: tuple[str, ...]
    key: str

    @property
    def canonical(self) -> str:
        return "+".join(self.modifiers + ((self.key,) if self.key else ()))

    @property
    def single_key(self) -> bool:
        return not self.modifiers


def parse(text: str) -> Shortcut:
    parts = [ALIASES.get(p.strip().lower(), p.strip().lower()) for p in (text or "").split("+") if p.strip()]
    mods = tuple(m for m in MODIFIERS if m in parts)
    keys = [p for p in parts if p not in MODIFIERS]
    if len(keys) > 1:
        raise ValueError("Nur eine Haupttaste erlaubt")
    if not keys and len(mods) == 1:
        raise ValueError("Einzelne Zusatztaste bitte als Seite angeben, z. B. ctrl_r")
    if not keys:
        raise ValueError("Leeres oder ungültiges Kürzel")
    return Shortcut(mods, keys[0])


def display(text: str) -> str:
    try:
        sc = parse(text)
    except ValueError:
        return text
    names = {"ctrl": "Strg", "alt": "Alt", "shift": "Umschalt", "meta": "Meta", "space": "Leertaste"}
    parts = [names.get(m, m) for m in sc.modifiers]
    k = sc.key
    parts.append(SIDE_KEYS.get(k, names.get(k, k.upper() if len(k) <= 3 else k.capitalize())))
    return " + ".join(parts)


def portal_trigger(text: str) -> str:
    """XDG shortcut syntax for GlobalShortcuts.preferred_trigger."""
    sc = parse(text)
    mods = {"ctrl": "CTRL", "alt": "ALT", "shift": "SHIFT", "meta": "LOGO"}
    keymap = {"ctrl_r": "Control_R", "ctrl_l": "Control_L", "alt_r": "Alt_R", "shift_r": "Shift_R",
              "meta_r": "Super_R", "space": "space", "enter": "Return", "escape": "Escape"}
    key = keymap.get(sc.key, sc.key.upper() if sc.key.startswith("f") and sc.key[1:].isdigit() else sc.key)
    return "+".join([mods[m] for m in sc.modifiers] + [key])


def collision(text: str) -> str:
    try:
        return COLLISIONS.get(parse(text).canonical, "")
    except ValueError:
        return ""

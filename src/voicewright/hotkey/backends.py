"""Global shortcut backends.

* Wayland (KDE Plasma, GNOME): GlobalShortcuts portal, press and release.
* X11, Windows, macOS: pynput listener (macOS needs Accessibility/Input
  Monitoring permission).
* Always: ``voicewright --toggle`` over the single-instance socket, which can be
  bound as a custom shortcut in KDE System Settings if the portal is missing
  (toggle mode only, because desktop shortcuts have no release event).
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from collections.abc import Callable
from typing import Any

from voicewright.hotkey import keys

log = logging.getLogger(__name__)

PressFn = Callable[[str], None]


def session_type() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland":
        return "wayland"
    return "x11"


def desktop() -> str:
    d = (os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or "").lower()
    if "kde" in d or "plasma" in d:
        return "kde"
    if "gnome" in d:
        return "gnome"
    return d or "unknown"


class Backend:
    kind = "none"
    error = ""

    def start(self, shortcut: str, on_press: PressFn, on_release: PressFn,
              on_cancel: Callable[[], None] | None = None) -> bool:
        keys.parse(shortcut)  # raises ValueError on an invalid shortcut
        return False

    def stop(self) -> None:
        pass

    def set_recording(self, recording: bool) -> None:
        pass


class PortalBackend(Backend):
    kind = "portal"

    def __init__(self) -> None:
        from voicewright.hotkey.portals import GlobalShortcutsPortal
        self._press: PressFn = lambda _s: None
        self._release: PressFn = lambda _s: None
        self.portal = GlobalShortcutsPortal(lambda s: self._press(s), lambda s: self._release(s))

    def start(self, shortcut, on_press, on_release, on_cancel=None) -> bool:
        self._press, self._release = on_press, on_release
        ok = self.portal.start([("dictate", "Voicewright: Diktat", keys.portal_trigger(shortcut))])
        self.error = self.portal.error
        return ok

    def stop(self) -> None:
        self.portal.stop()


class PynputBackend(Backend):
    kind = "pynput"

    def __init__(self) -> None:
        self._listener: Any = None
        self._held: set[str] = set()
        self._active = False
        self._recording = False
        self._lock = threading.Lock()

    @staticmethod
    def _name(key) -> tuple[str, str]:
        """(generic name, side-specific name)"""
        from pynput import keyboard  # type: ignore
        K = keyboard.Key
        side = {K.ctrl_l: ("ctrl", "ctrl_l"), K.ctrl_r: ("ctrl", "ctrl_r"), K.ctrl: ("ctrl", "ctrl"),
                K.alt_l: ("alt", "alt_l"), K.alt_r: ("alt", "alt_r"), K.alt: ("alt", "alt"),
                K.shift_l: ("shift", "shift_l"), K.shift_r: ("shift", "shift_r"), K.shift: ("shift", "shift"),
                K.cmd_l: ("meta", "meta_l"), K.cmd_r: ("meta", "meta_r"), K.cmd: ("meta", "meta")}
        if getattr(K, "alt_gr", None) is not None:
            side[K.alt_gr] = ("alt", "alt_r")
        if key in side:
            return side[key]
        if isinstance(key, K):
            return key.name, key.name
        ch = getattr(key, "char", None)
        if ch and ch.isprintable():
            return ch.lower(), ch.lower()
        vk = getattr(key, "vk", None)
        if vk is not None and (65 <= vk <= 90 or 97 <= vk <= 122 or 48 <= vk <= 57):
            c = chr(vk).lower()
            return c, c
        return "", ""

    def start(self, shortcut, on_press, on_release, on_cancel=None) -> bool:
        sc = keys.parse(shortcut)
        try:
            from pynput import keyboard  # type: ignore
        except Exception as exc:  # noqa: BLE001
            self.error = f"pynput fehlt: {exc}"
            return False
        want_mods = set(sc.modifiers)
        main = sc.key

        def pressed(key) -> None:
            generic, specific = self._name(key)
            if not generic:
                return
            with self._lock:
                self._held.update({generic, specific})
                if generic == "esc" and self._recording and on_cancel:
                    on_cancel()
                    return
                if self._active or main not in (generic, specific) or not want_mods <= self._held:
                    return
                extra = {m for m in ("ctrl", "alt", "shift", "meta") if m in self._held} - want_mods
                if main in keys.SIDE_KEYS:
                    extra.discard(main.split("_")[0])
                if not extra:
                    self._active = True
                    on_press("dictate")

        def released(key) -> None:
            generic, specific = self._name(key)
            with self._lock:
                self._held.discard(generic)
                self._held.discard(specific)
                if self._active and (generic in want_mods or main in (generic, specific)):
                    self._active = False
                    on_release("dictate")

        try:
            self._listener = keyboard.Listener(on_press=pressed, on_release=released)
            self._listener.daemon = True
            self._listener.start()
            return True
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            return False

    def set_recording(self, recording: bool) -> None:
        self._recording = recording

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        self._held.clear()
        self._active = False


def create(prefer: str = "auto") -> Backend:
    st = session_type()
    if prefer in ("auto", "portal") and st == "wayland":
        from voicewright.hotkey.portals import session_bus_available
        if session_bus_available():
            return PortalBackend()
    if st == "wayland":
        log.warning("No GlobalShortcuts portal; bind 'voicewright --toggle' in the desktop settings")
        b = Backend()
        b.error = "Kein Portal für globale Kürzel"
        return b
    return PynputBackend()

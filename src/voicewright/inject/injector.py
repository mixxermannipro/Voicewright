"""Insert text into the focused field, as fast as the platform allows.

Order per platform (``inject_method = auto``)

=========  ===================================================================
Windows    short text: SendInput Unicode (no clipboard) | long: clipboard + Ctrl+V
macOS      short text: CGEvent Unicode | long: clipboard + Cmd+V
X11        short text: xdotool/XTEST typing | long: clipboard + Ctrl+V
Wayland    clipboard (wl-copy) + Ctrl+V via RemoteDesktop portal keysyms
           -> wtype (wlroots) -> ydotool (opt-in) -> text stays in the
           clipboard and the pill says "Strg+V drücken"
=========  ===================================================================

``inject_method = type`` forces direct typing (on Wayland via portal keysyms,
experimental). ``paste`` forces the clipboard route everywhere. The previous
clipboard content is restored after ``clipboard_restore_delay_ms``.
Terminals get Ctrl+Shift+V. Text is never logged.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from voicewright.hotkey.backends import session_type
from voicewright.inject import keyboard as kb
from voicewright.inject.active_app import active_app, is_terminal
from voicewright.inject.clipboard import best as best_clipboard

log = logging.getLogger(__name__)

Scheduler = Callable[[int, Callable[[], None]], None]


@dataclass
class InjectResult:
    ok: bool
    method: str
    ms: float
    clipboard_only: bool = False


class Injector:
    def __init__(self, config, schedule: Scheduler | None = None) -> None:
        self.config = config
        self.session = session_type()
        self.schedule = schedule or (lambda ms, fn: threading.Timer(ms / 1000, fn).start())
        self._clip: Any = None
        self.portal: Any = None
        if self.session == "wayland":
            try:
                from voicewright.hotkey.portals import RemoteDesktopPortal
                self.portal = RemoteDesktopPortal(on_restore_token=self._store_token)
            except Exception:  # noqa: BLE001
                self.portal = None

    def _store_token(self, token: str) -> None:
        self.config.set("portal_restore_token", token)

    def connect_portal(self, interactive: bool = False) -> None:
        """Connect in the background. ``interactive`` allows the KDE dialog."""
        if self.portal is None or self.portal.connected:
            return
        token = self.config.get("portal_restore_token", "")
        if not token and not interactive:
            return

        def run() -> None:
            ok = self.portal.connect(restore_token=token)
            if not ok and token:
                # Token revoked or expired: forget it, ask again only interactively.
                self.config.set("portal_restore_token", "")
        threading.Thread(target=run, daemon=True, name="portal-connect").start()

    def describe(self) -> str:
        if self.session == "wayland":
            clip = "wl-clipboard" if self._clipboard_name() == "wl-clipboard" else "Qt"
            keys = ("Portal verbunden" if self.portal and self.portal.connected
                    else "wtype" if kb.wtype_available() else "Portal nicht verbunden")
            return f"Zwischenablage: {clip}, Tasten: {keys}"
        return {"windows": "SendInput Unicode / Strg+V", "macos": "CGEvent Unicode / Cmd+V",
                "x11": "XTEST-Tippen / Strg+V"}.get(self.session, self.session)

    def _clipboard(self):
        if self._clip is None:
            self._clip = best_clipboard(self.session)
        return self._clip

    def _clipboard_name(self) -> str:
        c = self._clipboard()
        return getattr(c, "name", "") if c else ""

    def insert(self, text: str) -> InjectResult:
        t0 = time.perf_counter()
        if not text:
            return InjectResult(True, "none", 0.0)
        if self.config.get("append_space", True) and not text.endswith((" ", "\n")):
            text += " "
        method = self.config.get("inject_method", "auto")
        short = len(text) <= int(self.config.get("type_max_chars", 300))
        app = active_app(self.session) if self.config.get("terminal_paste_shift", True) else ""
        terminal = is_terminal(app)

        if method == "type" or (method == "auto" and short):
            typed = self._type(text, explicit=(method == "type"))
            if typed:
                return InjectResult(True, typed, (time.perf_counter() - t0) * 1000)
        res = self._paste(text, terminal)
        res.ms = (time.perf_counter() - t0) * 1000
        return res

    def _type(self, text: str, explicit: bool) -> str:
        if self.session == "windows":
            return "sendinput" if kb.win_type(text) else ""
        if self.session == "macos":
            return "cgevent" if kb.mac_type(text) else ""
        if self.session == "x11":
            return "xtest" if kb.x11_type(text) else ""
        if self.session == "wayland" and explicit:
            if self.portal is not None and self.portal.connected and self.portal.type_text(text):
                return "portal-keysym"
            if kb.wtype_available() and kb.wtype_type(text):
                return "wtype"
        return ""

    def _paste(self, text: str, terminal: bool) -> InjectResult:
        clip = self._clipboard()
        if clip is None:
            return InjectResult(False, "none", 0.0)
        snap = clip.save() if self.config.get("restore_clipboard", True) else None
        if not clip.set_text(text):
            return InjectResult(False, "clipboard-failed", 0.0)
        time.sleep(0.015)  # let the clipboard owner settle before the paste key
        method = self._send_paste(terminal)
        if not method:
            # Leave the text in the clipboard so the user can press Ctrl+V.
            return InjectResult(False, "clipboard-only", 0.0, clipboard_only=True)
        if snap is not None:
            self.schedule(int(self.config.get("clipboard_restore_delay_ms", 300)), lambda: clip.restore(snap))
        return InjectResult(True, method, 0.0)

    def _send_paste(self, terminal: bool) -> str:
        if self.session == "windows":
            return "clipboard+sendinput" if kb.win_paste(terminal) else ""
        if self.session == "macos":
            return "clipboard+cmdv" if kb.mac_paste() else ""
        if self.session == "x11":
            return "clipboard+xtest" if kb.x11_paste(terminal) else ""
        if self.portal is not None and self.portal.connected and self.portal.paste(shift=terminal):
            return "clipboard+portal"
        if kb.wtype_available() and kb.wtype_paste(terminal):
            return "clipboard+wtype"
        if self.config.get("allow_ydotool", False) and kb.ydotool_paste(terminal):
            return "clipboard+ydotool"
        return ""

    def shutdown(self) -> None:
        if self.portal is not None:
            self.portal.disconnect()

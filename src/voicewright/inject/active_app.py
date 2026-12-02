"""Best-effort name of the focused application (for Ctrl+Shift+V in terminals).

* X11: ``xprop`` on the active window (WM_CLASS)
* KDE Wayland: ``kdotool`` if installed (optional), else unknown
* Windows: process name of the foreground window
* macOS: frontmost application via ``osascript``
Unknown means "not a terminal" (normal Ctrl+V).
"""
from __future__ import annotations

import ctypes
import logging
import re
import shutil
import subprocess

log = logging.getLogger(__name__)

TERMINALS = {"konsole", "yakuake", "gnome-terminal", "gnome-terminal-server", "kgx", "ptyxis", "tilix",
             "xterm", "uxterm", "alacritty", "kitty", "wezterm", "wezterm-gui", "foot", "terminator",
             "xfce4-terminal", "lxterminal", "terminology", "st", "urxvt", "ghostty", "blackbox",
             "org.kde.konsole", "org.gnome.terminal", "org.gnome.ptyxis", "com.mitchellh.ghostty"}


def _run(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=0.3).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def active_app(session: str) -> str:
    try:
        if session == "x11" and shutil.which("xprop"):
            wid = _run(["xprop", "-root", "_NET_ACTIVE_WINDOW"]).split()[-1]
            m = re.findall(r'"([^"]+)"', _run(["xprop", "-id", wid, "WM_CLASS"]))
            return m[-1].lower() if m else ""
        if session == "wayland" and shutil.which("kdotool"):
            return _run(["kdotool", "getactivewindow", "getwindowclassname"]).lower()
        if session == "windows":
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            hwnd = user32.GetForegroundWindow()
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            h = kernel32.OpenProcess(0x1000, False, pid.value)
            buf = ctypes.create_unicode_buffer(260)
            size = ctypes.c_ulong(260)
            kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
            kernel32.CloseHandle(h)
            return buf.value.rsplit("\\", 1)[-1].lower()
        if session == "macos":
            return _run(["osascript", "-e", 'tell application "System Events" to get name of first '
                                             'application process whose frontmost is true']).lower()
    except Exception as exc:  # noqa: BLE001
        log.debug("active app detection failed: %s", exc)
    return ""


def is_terminal(app: str) -> bool:
    return bool(app) and (app in TERMINALS or app.split(".")[-1] in TERMINALS)

"""Start with the desktop session (Linux .desktop, Windows Run key, macOS LaunchAgent)."""
from __future__ import annotations

import logging
import os
import shlex
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)
APP_ID = "io.github.mixxermannipro.Voicewright"
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--background"]
    return [sys.executable, "-m", "voicewright", "--background"]


def _linux_file() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "autostart" / f"{APP_ID}.desktop"


def _mac_file() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{APP_ID}.plist"


def is_enabled() -> bool:
    if sys.platform.startswith("win"):
        try:
            import winreg  # type: ignore
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as k:
                winreg.QueryValueEx(k, "Voicewright")
                return True
        except OSError:
            return False
    if sys.platform == "darwin":
        return _mac_file().exists()
    return _linux_file().exists()


def set_enabled(enabled: bool) -> bool:
    try:
        if sys.platform.startswith("win"):
            import winreg  # type: ignore
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_SET_VALUE) as k:
                if enabled:
                    winreg.SetValueEx(k, "Voicewright", 0, winreg.REG_SZ, subprocess.list2cmdline(_command()))
                else:
                    try:
                        winreg.DeleteValue(k, "Voicewright")
                    except OSError:
                        pass
            return True
        if sys.platform == "darwin":
            f = _mac_file()
            if enabled:
                f.parent.mkdir(parents=True, exist_ok=True)
                args = "".join(f"<string>{a}</string>" for a in _command())
                f.write_text(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                    '"http://<scrubbed-url-domain>/DTDs/PropertyList-1.0.dtd">\n'
                    f'<plist version="1.0"><dict><key>Label</key><string>{APP_ID}</string>'
                    f'<key>ProgramArguments</key><array>{args}</array>'
                    '<key>RunAtLoad</key><true/></dict></plist>\n', encoding="utf-8")
            else:
                f.unlink(missing_ok=True)
            return True
        f = _linux_file()
        if enabled:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("[Desktop Entry]\nType=Application\nName=Voicewright\n"
                         f"Exec={shlex.join(_command())}\nIcon=audio-input-microphone\n"
                         "X-GNOME-Autostart-enabled=true\nX-KDE-autostart-phase=2\nNoDisplay=true\n",
                         encoding="utf-8")
        else:
            f.unlink(missing_ok=True)
        return True
    except OSError as exc:
        log.warning("Autostart change failed: %s", exc)
        return False

"""Clipboard save / set / restore without destroying other formats.

* Qt (X11, Windows, macOS): every MIME format of the current QMimeData is
  copied and restored, so images, file lists and HTML survive.
* wl-clipboard (Wayland, KDE/GNOME/wlroots): data-control protocol, works
  without focus. ``wl-copy`` can serve one MIME type per process, so the
  richest format is restored (image > file list > HTML > text).
"""
from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

_PREFERENCE = ("image/png", "image/jpeg", "image/bmp", "text/uri-list", "x-special/gnome-copied-files",
               "text/html", "text/plain;charset=utf-8", "UTF8_STRING", "text/plain")


@dataclass
class Snapshot:
    formats: dict[str, bytes] = field(default_factory=dict)
    empty: bool = True


class WlClipboard:
    name = "wl-clipboard"

    @staticmethod
    def available() -> bool:
        return bool(shutil.which("wl-copy") and shutil.which("wl-paste"))

    def save(self) -> Snapshot:
        try:
            types = subprocess.run(["wl-paste", "--list-types"], capture_output=True, timeout=0.5)
        except (OSError, subprocess.TimeoutExpired):
            return Snapshot()
        listed = [t.strip() for t in types.stdout.decode("utf-8", "replace").splitlines() if t.strip()]
        if types.returncode != 0 or not listed:
            return Snapshot()
        for pref in _PREFERENCE:
            if pref in listed:
                try:
                    data = subprocess.run(["wl-paste", "--no-newline", "--type", pref],
                                          capture_output=True, timeout=1.0).stdout
                except (OSError, subprocess.TimeoutExpired):
                    continue
                return Snapshot({pref: data}, empty=False)
        return Snapshot()

    def set_text(self, text: str) -> bool:
        try:
            p = subprocess.run(["wl-copy", "--type", "text/plain;charset=utf-8"], input=text.encode("utf-8"),
                               timeout=1.0)
            return p.returncode == 0
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.debug("wl-copy failed: %s", exc)
            return False

    def restore(self, snap: Snapshot) -> None:
        try:
            if snap.empty:
                subprocess.run(["wl-copy", "--clear"], timeout=1.0)
                return
            mime, data = next(iter(snap.formats.items()))
            subprocess.run(["wl-copy", "--type", mime], input=data, timeout=1.0)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.debug("clipboard restore failed: %s", exc)


class QtClipboard:
    """Must be called from the Qt main thread."""
    name = "qt"

    def __init__(self) -> None:
        from PySide6.QtGui import QGuiApplication  # type: ignore
        self.cb = QGuiApplication.clipboard()

    def save(self) -> Snapshot:
        md = self.cb.mimeData()
        if md is None or not md.formats():
            return Snapshot()
        return Snapshot({f: bytes(md.data(f).data()) for f in md.formats()}, empty=False)

    def set_text(self, text: str) -> bool:
        self.cb.setText(text)
        return True

    def restore(self, snap: Snapshot) -> None:
        from PySide6.QtCore import QMimeData  # type: ignore
        if snap.empty:
            self.cb.clear()
            return
        md = QMimeData()
        for fmt, data in snap.formats.items():
            md.setData(fmt, data)
        self.cb.setMimeData(md)


def best(session: str) -> object | None:
    if session == "wayland" and WlClipboard.available():
        return WlClipboard()
    try:
        return QtClipboard()
    except Exception:  # noqa: BLE001
        return None

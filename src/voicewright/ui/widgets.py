"""Reusable widgets: model dropdown with recommendations, shortcut recorder,
download button with progress."""
from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QWidget,
)

from voicewright import models as M
from voicewright.hotkey import keys


class ModelCombo(QComboBox):
    """Grouped by hardware tier, recommendation marked, unrunnable greyed out."""

    def __init__(self, catalog: list[M.Model], recs: dict[str, M.Recommendation], hw,
                 sherpa_ok: bool, whisper_ok: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(380)
        model = QStandardItemModel(self)
        rec_ids = {r.model_id: r for r in recs.values()}
        slots = {"fast": "schnell", "accurate": "genau"}
        for tier, title in (("small", "Kleine Hardware (ohne GPU)"), ("large", "Gute Hardware (GPU / viel RAM)")):
            header = QStandardItem(f"── {title} ──")
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            model.appendRow(header)
            for m in [m for m in catalog if m.tier == tier]:
                tags = []
                if m.id in rec_ids:
                    which = " & ".join(slots[r.slot] for r in recs.values() if r.model_id == m.id)
                    tags.append(f"★ Empfohlen ({which})")
                tags.append(f"{m.size_mb} MB")
                tags.append("●" * m.speed + "○" * (5 - m.speed) + " Tempo")
                tags.append("●" * m.accuracy + "○" * (5 - m.accuracy) + " Genauigkeit")
                if M.is_downloaded(m.id):
                    tags.append("geladen")
                item = QStandardItem(f"{m.name}   ·   " + "   ·   ".join(tags))
                item.setData(m.id, Qt.ItemDataRole.UserRole)
                reason = M.runnable_reason(m, hw, sherpa_ok, whisper_ok)
                tip = m.note + (f"\n{rec_ids[m.id].reason}" if m.id in rec_ids else "")
                if reason:
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                    tip += f"\nNicht verfügbar: {reason}"
                item.setToolTip(tip)
                model.appendRow(item)
        self.setModel(model)

    def set_model_id(self, model_id: str) -> None:
        for i in range(self.count()):
            if self.itemData(i, Qt.ItemDataRole.UserRole) == model_id:
                self.setCurrentIndex(i)
                return

    def model_id(self) -> str:
        return self.currentData(Qt.ItemDataRole.UserRole) or ""


class HotkeyEdit(QLineEdit):
    """Press the desired combination; Backspace clears."""
    changed = Signal(str)

    def __init__(self, value: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setPlaceholderText("Hier klicken und Tasten drücken …")
        self.value = value
        self.setText(keys.display(value))

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        k = e.key()
        if k in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self.value = ""
            self.setText("")
            return
        mods = []
        m = e.modifiers()
        if m & Qt.KeyboardModifier.ControlModifier:
            mods.append("ctrl")
        if m & Qt.KeyboardModifier.AltModifier:
            mods.append("alt")
        if m & Qt.KeyboardModifier.ShiftModifier:
            mods.append("shift")
        if m & Qt.KeyboardModifier.MetaModifier:
            mods.append("meta")
        if k in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_AltGr):
            # Lone modifier: only the right-hand side is allowed (native scan codes X11/evdev/Windows).
            sides: dict[int, str] = {105: "ctrl_r", 97: "ctrl_r", 285: "ctrl_r", 108: "alt_r", 312: "alt_r"}
            side = sides.get(int(e.nativeScanCode()))
            if side:
                self._set(side)
            return
        named = {Qt.Key.Key_Space: "space", Qt.Key.Key_Return: "enter", Qt.Key.Key_Enter: "enter",
                 Qt.Key.Key_Escape: "escape", Qt.Key.Key_Tab: "tab", Qt.Key.Key_Pause: "pause",
                 Qt.Key.Key_ScrollLock: "scroll_lock", Qt.Key.Key_Insert: "insert"}
        name = next((v for key, v in named.items() if key == k), None)
        if name is None and Qt.Key.Key_F1 <= k <= Qt.Key.Key_F24:
            name = f"f{k - Qt.Key.Key_F1 + 1}"
        if name is None:
            text = e.text().lower()
            name = text if text and text.isprintable() and len(text) == 1 else ""
            if not name and Qt.Key.Key_A <= k <= Qt.Key.Key_Z:
                name = chr(k).lower()
            if not name and Qt.Key.Key_0 <= k <= Qt.Key.Key_9:
                name = chr(k)
        if not name:
            return
        if not mods and len(name) == 1:
            self.setToolTip("Einzelne Buchstaben würden beim Tippen auslösen. Bitte mit Strg/Alt/Meta kombinieren.")
            return
        self._set("+".join(mods + [name]))

    def _set(self, value: str) -> None:
        self.value = value
        self.setText(keys.display(value))
        hint = keys.collision(value)
        self.setToolTip(f"Achtung: kollidiert mit „{hint}“" if hint else "")
        self.changed.emit(value)


class _DlSignals(QObject):
    progress = Signal(int, int, str)
    finished = Signal(bool, str)


class DownloadButton(QWidget):
    """Download/delete a model with a progress bar. ``get_id`` returns the model to act on."""
    done = Signal()

    def __init__(self, get_id: Callable[[], str], parent: QWidget | None = None,
                 extra: Callable[[Callable], None] | None = None) -> None:
        super().__init__(parent)
        self.get_id = get_id
        self.extra = extra
        self.btn = QPushButton("Herunterladen")
        self.delete = QPushButton("Löschen")
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.label = QLabel("")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.btn)
        lay.addWidget(self.delete)
        lay.addWidget(self.bar, 1)
        lay.addWidget(self.label)
        self.sig = _DlSignals()
        self.sig.progress.connect(self._on_progress)
        self.sig.finished.connect(self._on_finished)
        self.btn.clicked.connect(self._start)
        self.delete.clicked.connect(self._delete)
        self._cancel: threading.Event | None = None
        self.refresh()

    def refresh(self) -> None:
        mid = self.get_id()
        have = bool(mid) and M.is_downloaded(mid)
        busy = self._cancel is not None
        self.btn.setText("Abbrechen" if busy else ("Vorhanden ✓" if have else "Herunterladen"))
        self.btn.setEnabled(bool(mid) and (not have or busy))
        self.delete.setEnabled(have and not busy)

    def _start(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            return
        mid = self.get_id()
        cancel = self._cancel = threading.Event()
        self.bar.setVisible(True)
        self.bar.setValue(0)
        self.refresh()

        def progress(d: int, t: int, n: str) -> None:
            self.sig.progress.emit(d, t, n)

        def run() -> None:
            try:
                M.download_model(mid, progress, cancel)
                if self.extra is not None:
                    self.extra(progress)
                self.sig.finished.emit(True, "")
            except M.DownloadCancelled:
                self.sig.finished.emit(False, "Abgebrochen")
            except Exception as exc:  # noqa: BLE001
                self.sig.finished.emit(False, str(exc)[:80])
        threading.Thread(target=run, daemon=True).start()

    def _on_progress(self, done: int, total: int, _name: str) -> None:
        self.bar.setMaximum(1000)
        self.bar.setValue(int(1000 * done / max(1, total)))
        self.label.setText(f"{done / 1e6:.0f} / {total / 1e6:.0f} MB")

    def _on_finished(self, ok: bool, msg: str) -> None:
        self._cancel = None
        self.bar.setVisible(False)
        self.label.setText("Fertig" if ok else msg)
        self.refresh()
        if ok:
            self.done.emit()

    def _delete(self) -> None:
        mid = self.get_id()
        if QMessageBox.question(self, "Modell löschen", f"{mid} wirklich löschen?") == QMessageBox.StandardButton.Yes:
            M.delete_model(mid)
            self.refresh()
            self.done.emit()

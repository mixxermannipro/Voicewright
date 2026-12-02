"""System tray icon (KDE StatusNotifierItem, Windows tray, macOS menu bar)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from voicewright.hotkey import keys
from voicewright.ui.icons import mic_icon

if TYPE_CHECKING:
    from voicewright.app import Controller


class Tray(QSystemTrayIcon):
    def __init__(self, ctl: Controller) -> None:
        super().__init__(mic_icon("idle"))
        self.ctl = ctl
        menu = QMenu()
        self.toggle_action = QAction("Diktat starten", menu)
        self.toggle_action.triggered.connect(ctl.toggle)
        self.cancel_action = QAction("Abbrechen", menu)
        self.cancel_action.triggered.connect(ctl.cancel)
        self.cancel_action.setEnabled(False)
        settings = QAction("Einstellungen …", menu)
        settings.triggered.connect(ctl.show_settings)
        setup = QAction("Einrichtung erneut starten …", menu)
        setup.triggered.connect(ctl.show_onboarding)
        quit_ = QAction("Beenden", menu)
        quit_.triggered.connect(ctl.quit)
        menu.addAction(self.toggle_action)
        menu.addAction(self.cancel_action)
        menu.addSeparator()
        menu.addAction(settings)
        menu.addAction(setup)
        menu.addSeparator()
        menu.addAction(quit_)
        self._menu = menu
        self.setContextMenu(menu)
        self.activated.connect(self._activated)
        self.set_state("idle")

    def _activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.ctl.toggle()

    def set_state(self, state: str, detail: str = "") -> None:
        self.setIcon(mic_icon(state))
        rec = state == "recording"
        self.toggle_action.setText("Diktat beenden und einfügen" if rec else "Diktat starten")
        self.cancel_action.setEnabled(rec)
        hk = keys.display(self.ctl.config.get("hotkey", ""))
        tip = {"idle": f"Voicewright – bereit ({hk})", "recording": "Voicewright – hört zu",
               "processing": "Voicewright – verarbeitet", "done": "Voicewright – eingefügt",
               "error": "Voicewright – Fehler"}.get(state, "Voicewright")
        self.setToolTip(tip + (f"\n{detail}" if detail else ""))

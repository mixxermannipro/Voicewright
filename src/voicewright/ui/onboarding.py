"""First-run assistant: name, language, shortcut, models, permissions, test."""
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWizard,
    QWizardPage,
)

from voicewright import dialect
from voicewright import models as M
from voicewright.hotkey import keys
from voicewright.hotkey.backends import desktop, session_type
from voicewright.ui.settings import LANGUAGES, wrap
from voicewright.ui.widgets import DownloadButton, HotkeyEdit, ModelCombo

if TYPE_CHECKING:
    from voicewright.app import Controller


class _CallbackPage(QWizardPage):
    """QWizardPage whose initializePage runs a Python callback."""

    def __init__(self, on_init) -> None:
        super().__init__()
        self._on_init = on_init

    def initializePage(self) -> None:  # noqa: N802
        self._on_init()


class Onboarding(QWizard):
    def __init__(self, ctl: Controller) -> None:
        super().__init__()
        self.ctl, self.cfg = ctl, ctl.config
        self.setWindowTitle("Voicewright einrichten")
        self.setMinimumSize(720, 520)
        self.addPage(self._welcome())
        self.addPage(self._shortcut())
        self.addPage(self._asr())
        self.addPage(self._cleanup())
        if session_type() == "wayland":
            self.addPage(self._permissions())
        self.addPage(self._test())
        self.button(QWizard.WizardButton.FinishButton).clicked.connect(self._finish)

    def _welcome(self) -> QWizardPage:
        p = QWizardPage()
        p.setTitle("Willkommen")
        p.setSubTitle("Voicewright läuft im Hintergrund. Kürzel drücken, sprechen – der Text landet im "
                      "Feld, in dem Sie gerade schreiben.")
        f = QFormLayout(p)
        self.name = QLineEdit(self.cfg.get("user_name", ""))
        self.name.setPlaceholderText("Ihr Vorname und Nachname")
        f.addRow("Ihr Name", self.name)
        f.addRow("", wrap("Der Name kommt ins Wörterbuch, damit er immer richtig geschrieben wird."))
        self.language = QComboBox()
        for code, label in LANGUAGES:
            self.language.addItem(label, code)
        self.language.setCurrentIndex(max(0, self.language.findData(self.cfg.get("language", "de"))))
        f.addRow("Sprache", self.language)
        self.dialect = QComboBox()
        for code, label in dialect.LABELS.items():
            self.dialect.addItem(label, code)
        self.dialect.setCurrentIndex(max(0, self.dialect.findData(self.cfg.get("dialect", "standard"))))
        f.addRow("Dialekt / Akzent", self.dialect)
        return p

    def _shortcut(self) -> QWizardPage:
        p = QWizardPage()
        p.setTitle("Tastenkürzel und Modus")
        lay = QVBoxLayout(p)
        self.hotkey = HotkeyEdit(self.cfg.get("hotkey", "ctrl+shift+space"))
        lay.addWidget(QLabel("Kürzel (Feld anklicken, dann Tasten drücken):"))
        lay.addWidget(self.hotkey)
        self.modes = QButtonGroup(p)
        for mode, label in (("hold", "Halten – sprechen solange gedrückt, loslassen fügt ein"),
                            ("toggle", "Umschalten – einmal drücken startet, nochmal drücken fügt ein"),
                            ("hybrid", "Beides – kurz tippen = Umschalten, halten = Halten (empfohlen)")):
            rb = QRadioButton(label)
            rb.setProperty("mode", mode)
            rb.setChecked(self.cfg.get("hotkey_mode", "hybrid") == mode)
            self.modes.addButton(rb)
            lay.addWidget(rb)
        if session_type() == "wayland" and desktop() == "kde":
            lay.addWidget(wrap("KDE Plasma fragt beim ersten Start einmal nach dem Kürzel. Bitte dort bestätigen."))
        lay.addStretch(1)
        return p

    def _asr(self) -> QWizardPage:
        p = QWizardPage()
        p.setTitle("Spracherkennung")
        p.setSubTitle(f"Erkannte Hardware: {self.ctl.hardware.summary()}")
        lay = QVBoxLayout(p)
        recs = M.asr_recommendations(self.ctl.hardware, self.ctl.sherpa_ok)
        self.asr = ModelCombo(M.ASR_CATALOG, recs, self.ctl.hardware, self.ctl.sherpa_ok, self.ctl.whisper_ok)
        self.asr.set_model_id(recs["fast"].model_id)
        lay.addWidget(self.asr)
        lay.addWidget(wrap("<br>".join(f"<b>{'Schnell' if k == 'fast' else 'Genau'}:</b> "
                                       f"{M.ALL_BY_ID[r.model_id].name} – {r.reason}" for k, r in recs.items())))
        self.asr_dl = DownloadButton(self.asr.model_id)
        self.asr.currentIndexChanged.connect(lambda _i: self.asr_dl.refresh())
        lay.addWidget(self.asr_dl)
        lay.addWidget(wrap("Cloud-Erkennung mit eigenem API-Schlüssel lässt sich später in den Einstellungen "
                           "einschalten."))
        lay.addStretch(1)
        return p

    def _cleanup(self) -> QWizardPage:
        p = QWizardPage()
        p.setTitle("Bereinigung")
        lay = QVBoxLayout(p)
        self.cleanup = QComboBox()
        self.cleanup.addItem("Nur Regeln – sofort, ohne Download", "rules")
        self.cleanup.addItem("Lokale KI – bessere Zeichensetzung, offline", "local")
        self.cleanup.setCurrentIndex(max(0, self.cleanup.findData(self.cfg.get("cleanup_provider", "rules"))))
        lay.addWidget(self.cleanup)
        recs = M.cleanup_recommendations(self.ctl.hardware)
        self.cl_model = ModelCombo(M.CLEANUP_CATALOG, recs, self.ctl.hardware, True, True)
        self.cl_model.set_model_id(recs["fast"].model_id)
        lay.addWidget(self.cl_model)

        def runtime(progress) -> None:
            if not self.ctl.llama.available():
                M.download_llama_runtime(progress)
        self.cl_dl = DownloadButton(self.cl_model.model_id, extra=runtime)
        self.cl_model.currentIndexChanged.connect(lambda _i: self.cl_dl.refresh())
        lay.addWidget(self.cl_dl)
        lay.addWidget(wrap("Die KI darf nur Füllwörter entfernen und Satzzeichen setzen. Eine Schutzprüfung "
                           "verwirft jede Antwort, die Wörter oder Namen ändert."))
        lay.addStretch(1)
        return p

    def _permissions(self) -> QWizardPage:
        p = QWizardPage()
        p.setTitle("Tastatur-Freigabe (Wayland)")
        lay = QVBoxLayout(p)
        lay.addWidget(wrap("Damit Voicewright den Text einfügen darf, fragt KDE einmal nach der Freigabe "
                           "„Eingabegeräte steuern“. Bitte „Erlauben“ wählen. Die Freigabe wird gespeichert."))
        btn = QPushButton("Freigabe jetzt anfordern")
        btn.clicked.connect(lambda: self.ctl.injector.connect_portal(interactive=True))
        lay.addWidget(btn)
        lay.addWidget(wrap("Ohne Freigabe landet der Text in der Zwischenablage und Sie drücken selbst Strg+V. "
                           "Für die Zwischenablage ohne Fensterfokus wird <code>wl-clipboard</code> benötigt "
                           "(<code>sudo dnf install wl-clipboard</code>)."))
        lay.addStretch(1)
        return p

    def _test(self) -> QWizardPage:
        p = _CallbackPage(self._init_test)
        p.setTitle("Ausprobieren")
        lay = QVBoxLayout(p)
        self.test_hint = QLabel("")
        lay.addWidget(self.test_hint)
        box = QPlainTextEdit()
        box.setPlaceholderText("Hier klicken, Kürzel drücken und sprechen …")
        lay.addWidget(box)
        return p

    def _init_test(self) -> None:
        self._save()
        self.test_hint.setText(f"Kürzel: {keys.display(self.cfg.get('hotkey'))}. "
                               "Nach „Fertig“ läuft Voicewright im Hintergrund.")

    def _save(self) -> None:
        mode = next((b.property("mode") for b in self.modes.buttons() if b.isChecked()), "hybrid")
        self.cfg.update({
            "user_name": self.name.text().strip(), "language": self.language.currentData(),
            "dialect": self.dialect.currentData(), "hotkey": self.hotkey.value or "ctrl+shift+space",
            "hotkey_mode": mode, "speech_model": self.asr.model_id() or "parakeet-v3",
            "cleanup_provider": self.cleanup.currentData(),
            "cleanup_model": self.cl_model.model_id() or "qwen3-1.7b-q4",
        })
        self.ctl.apply_settings()

    def _finish(self) -> None:
        self._save()
        self.cfg.set("onboarding_done", True)

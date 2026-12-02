"""Settings window. Every control maps to one config key."""
from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from voicewright import audio, autostart, dialect, history, keystore
from voicewright import models as M
from voicewright import providers as P
from voicewright.dictionary import Entry, export_text, import_text
from voicewright.engines.cloud import test_key
from voicewright.hotkey import keys
from voicewright.hotkey.backends import desktop, session_type
from voicewright.paths import logs_dir
from voicewright.ui.widgets import DownloadButton, HotkeyEdit, ModelCombo

if TYPE_CHECKING:
    from voicewright.app import Controller

LANGUAGES = [("de", "Deutsch"), ("en", "Englisch"), ("auto", "Automatisch erkennen"), ("fr", "Französisch"),
             ("it", "Italienisch"), ("es", "Spanisch"), ("nl", "Niederländisch"), ("pl", "Polnisch")]


def wrap(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setTextFormat(Qt.TextFormat.RichText)
    lab.setOpenExternalLinks(True)
    return lab


def _row(*widgets, stretch_first: bool = True) -> QWidget:
    holder = QWidget()
    lay = QHBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    for i, w in enumerate(widgets):
        lay.addWidget(w, 1 if (i == 0 and stretch_first) else 0)
    return holder


def _cell(table: QTableWidget, r: int, c: int, default: str = "") -> str:
    item = table.item(r, c)
    return item.text() if item is not None else default


class _Sig(QObject):
    result = Signal(str, bool, str)
    models = Signal(object, list)


class SettingsDialog(QDialog):
    def __init__(self, ctl: Controller) -> None:
        super().__init__()
        self.ctl = ctl
        self.cfg = ctl.config
        self.setWindowTitle("Voicewright – Einstellungen")
        self.setMinimumSize(800, 620)
        self.sig = _Sig()
        self.sig.result.connect(self._on_key_test)
        self.sig.models.connect(self._on_models)
        tabs = QTabWidget()
        for page, title in ((self._general(), "Allgemein"), (self._shortcut(), "Kürzel"),
                            (self._recognition(), "Erkennung"), (self._cleanup(), "Bereinigung"),
                            (self._cloud(), "Cloud-Schlüssel"), (self._dictionary(), "Wörterbuch"),
                            (self._insert(), "Einfügen & Mikrofon"), (self._privacy(), "Datenschutz")):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            tabs.addTab(scroll, title)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Apply
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)

    # ------------------------------------------------------------------ pages
    def _general(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.user_name = QLineEdit(self.cfg.get("user_name", ""))
        self.user_name.setPlaceholderText("z. B. Manuel – wird immer richtig geschrieben")
        f.addRow("Ihr Name", self.user_name)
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
        f.addRow("", wrap("Die Ausgabe bleibt Standard-Schriftdeutsch. Der Dialekt wirkt auf Wörterbuch, "
                          "Nachbearbeitung und den KI-Hinweis."))
        self.autostart = QCheckBox("Beim Anmelden starten")
        self.autostart.setChecked(autostart.is_enabled())
        f.addRow("", self.autostart)
        self.pill = QCheckBox("Status-Pille anzeigen")
        self.pill.setChecked(self.cfg.get("pill_enabled", True))
        f.addRow("", self.pill)
        self.preload = QCheckBox("Modelle beim Start laden und warm halten (schnelleres erstes Diktat)")
        self.preload.setChecked(self.cfg.get("preload_models", True))
        f.addRow("", self.preload)
        hw = self.ctl.hardware
        f.addRow("Hardware", QLabel(f"{hw.summary()} – Stufe: {'gut' if hw.tier == 'large' else 'klein'}"))
        return w

    def _shortcut(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.hotkey = HotkeyEdit(self.cfg.get("hotkey", "ctrl+shift+space"))
        f.addRow("Tastenkürzel", self.hotkey)
        self.mode_group = QButtonGroup(w)
        box = QVBoxLayout()
        for mode, label in (("hold", "Halten: Taste halten, sprechen, loslassen fügt ein"),
                            ("toggle", "Umschalten: einmal drücken startet, nochmal drücken fügt ein"),
                            ("hybrid", "Beides automatisch: kurz tippen = Umschalten, halten = Halten")):
            rb = QRadioButton(label)
            rb.setProperty("mode", mode)
            rb.setChecked(self.cfg.get("hotkey_mode", "hybrid") == mode)
            self.mode_group.addButton(rb)
            box.addWidget(rb)
        holder = QWidget()
        holder.setLayout(box)
        f.addRow("Modus", holder)
        self.tap_ms = QSpinBox()
        self.tap_ms.setRange(150, 1000)
        self.tap_ms.setSuffix(" ms")
        self.tap_ms.setValue(int(self.cfg.get("hybrid_tap_ms", 300)))
        f.addRow("Grenze Tippen/Halten", self.tap_ms)
        st, de = session_type(), desktop()
        info = f"Sitzung: {st} / {de}. Aktive Methode: {self.ctl.hotkey_status()}."
        if st == "wayland":
            info += ("<br>Unter Wayland vergibt KDE Plasma das Kürzel über das Portal „Globale Kürzel“. "
                     "Beim ersten Start fragt KDE nach; ändern unter Systemeinstellungen → Tastatur → "
                     "Kurzbefehle → Voicewright.<br>Ohne Portal: in KDE einen eigenen Kurzbefehl mit dem "
                     "Befehl <code>voicewright --toggle</code> anlegen (nur Umschalt-Modus).")
        f.addRow("", wrap(info))
        return w

    def _recognition(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        f = QFormLayout()
        self.asr_provider = QComboBox()
        self.asr_provider.addItem("Lokal (offline, privat)", "local")
        for p in P.ASR_CLOUD:
            self.asr_provider.addItem(f"Cloud: {p.label}", p.id)
        self.asr_provider.setCurrentIndex(max(0, self.asr_provider.findData(self.cfg.get("asr_provider", "local"))))
        f.addRow("Erkennung", self.asr_provider)
        lay.addLayout(f)

        local = QGroupBox("Lokales Modell (auch Rückfall bei Cloud-Fehlern)")
        lf = QFormLayout(local)
        recs = M.asr_recommendations(self.ctl.hardware, self.ctl.sherpa_ok)
        self.asr_model = ModelCombo(M.ASR_CATALOG, recs, self.ctl.hardware, self.ctl.sherpa_ok, self.ctl.whisper_ok)
        self.asr_model.set_model_id(self.cfg.get("speech_model"))
        lf.addRow("Modell", self.asr_model)
        rec_text = "<br>".join(f"<b>{'Schnell' if k == 'fast' else 'Genau'}:</b> "
                               f"{M.ALL_BY_ID[r.model_id].name} – {r.reason}" for k, r in recs.items())
        if dialect.prefer_accurate(self.cfg.get("dialect", "standard")):
            rec_text += "<br>Für Dialekt: das genaueste Modell oder Cloud verwenden (siehe docs/dialect.md)."
        lf.addRow("Empfehlung", wrap(rec_text))
        self.asr_dl = DownloadButton(self.asr_model.model_id)
        self.asr_model.currentIndexChanged.connect(lambda _i: self.asr_dl.refresh())
        lf.addRow("", self.asr_dl)
        lay.addWidget(local)

        cloud = QGroupBox("Cloud-Modell")
        cf = QFormLayout(cloud)
        self.asr_cloud_model = QComboBox()
        self.asr_cloud_model.setEditable(True)
        refresh = QPushButton("Liste laden")
        refresh.clicked.connect(lambda: self._load_models(self.asr_cloud_model, self.asr_provider.currentData(), "asr"))
        cf.addRow("Modell", _row(self.asr_cloud_model, refresh))
        self.asr_cloud_note = wrap("")
        cf.addRow("", self.asr_cloud_note)
        lay.addWidget(cloud)
        self.asr_provider.currentIndexChanged.connect(lambda _i: self._asr_provider_changed())
        self._asr_provider_changed()

        bias = QGroupBox("Wörterbuch beim Erkennen")
        bf = QFormLayout(bias)
        self.hotwords = QCheckBox("Hotwords (Biasing) für Parakeet verwenden")
        self.hotwords.setChecked(self.cfg.get("hotwords_enabled", True))
        bf.addRow("", self.hotwords)
        self.hotword_score = QDoubleSpinBox()
        self.hotword_score.setRange(0.5, 4.0)
        self.hotword_score.setSingleStep(0.25)
        self.hotword_score.setValue(float(self.cfg.get("hotword_score", 1.5)))
        bf.addRow("Stärke", self.hotword_score)
        self.beam = QSpinBox()
        self.beam.setRange(1, 8)
        self.beam.setValue(int(self.cfg.get("beam_size", 4)))
        bf.addRow("Suchbreite (Beam)", self.beam)
        self.whisper_device = QComboBox()
        for code, label in (("auto", "Automatisch"), ("cuda", "NVIDIA-GPU"), ("cpu", "Nur CPU")):
            self.whisper_device.addItem(label, code)
        self.whisper_device.setCurrentIndex(max(0, self.whisper_device.findData(self.cfg.get("whisper_device", "auto"))))
        bf.addRow("Whisper-Gerät", self.whisper_device)
        status = ("aktiv" if self.ctl.transcriber.hotwords_active else
                  "nicht aktiv (Modell/Version ohne Biasing oder Wörterbuch leer) – Nachkorrektur läuft trotzdem")
        bf.addRow("Status", wrap(status))
        lay.addWidget(bias)
        lay.addStretch(1)
        return w

    def _asr_provider_changed(self) -> None:
        pid = self.asr_provider.currentData()
        local = pid == "local"
        self.asr_cloud_model.setEnabled(not local)
        if not local:
            self._fill(self.asr_cloud_model, list(P.PROVIDERS[pid].asr_models))
            self.asr_cloud_model.setCurrentText(P.chosen_model(self.cfg, pid, "asr"))
            self.asr_cloud_note.setText(P.PROVIDERS[pid].asr_note + "<br>Gesendet wird: " + P.PROVIDERS[pid].sends
                                        + ". Bei Fehlern wird automatisch lokal erkannt (falls aktiviert).")
        else:
            self.asr_cloud_note.setText("Nur aktiv, wenn oben ein Cloud-Anbieter gewählt ist.")

    def _cleanup(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        f = QFormLayout()
        self.cleanup_provider = QComboBox()
        for code, label in (("off", "Aus (Rohtext, nur Wörterbuch)"), ("rules", "Nur Regeln (am schnellsten)"),
                            ("local", "Lokale KI (offline)")):
            self.cleanup_provider.addItem(label, code)
        for p in P.CLEANUP_CLOUD:
            self.cleanup_provider.addItem(f"Cloud: {p.label}", p.id)
        self.cleanup_provider.setCurrentIndex(max(0, self.cleanup_provider.findData(self.cfg.get("cleanup_provider"))))
        f.addRow("Bereinigung", self.cleanup_provider)
        lay.addLayout(f)

        local = QGroupBox("Lokales KI-Modell (llama.cpp)")
        lf = QFormLayout(local)
        recs = M.cleanup_recommendations(self.ctl.hardware)
        self.cleanup_model = ModelCombo(M.CLEANUP_CATALOG, recs, self.ctl.hardware, True, True)
        self.cleanup_model.set_model_id(self.cfg.get("cleanup_model"))
        lf.addRow("Modell", self.cleanup_model)
        server = "gefunden" if self.ctl.llama.available() else "fehlt – wird mit dem Modell geladen (CPU-Version)"
        lf.addRow("llama-server", QLabel(server))
        self.llama_path = QLineEdit(self.cfg.get("llama_server_path", ""))
        self.llama_path.setPlaceholderText("optional: eigener llama-server (z. B. mit Vulkan/CUDA)")
        lf.addRow("Pfad", self.llama_path)
        self.gpu_layers = QLineEdit(str(self.cfg.get("gpu_layers", "auto")))
        self.gpu_layers.setPlaceholderText("auto oder Zahl (0 = nur CPU)")
        lf.addRow("GPU-Schichten", self.gpu_layers)

        def runtime(progress) -> None:
            if not self.ctl.llama.available():
                M.download_llama_runtime(progress)
        self.cleanup_dl = DownloadButton(self.cleanup_model.model_id, extra=runtime)
        self.cleanup_model.currentIndexChanged.connect(lambda _i: self.cleanup_dl.refresh())
        lf.addRow("", self.cleanup_dl)
        lay.addWidget(local)

        cloud = QGroupBox("Cloud-Modell")
        cf = QFormLayout(cloud)
        self.cleanup_cloud_model = QComboBox()
        self.cleanup_cloud_model.setEditable(True)
        refresh = QPushButton("Liste laden")
        refresh.clicked.connect(lambda: self._load_models(self.cleanup_cloud_model,
                                                          self.cleanup_provider.currentData(), "cleanup"))
        cf.addRow("Modell", _row(self.cleanup_cloud_model, refresh))
        self.cleanup_cloud_note = wrap("")
        cf.addRow("", self.cleanup_cloud_note)
        lay.addWidget(cloud)
        self.cleanup_provider.currentIndexChanged.connect(lambda _i: self._cleanup_provider_changed())
        self._cleanup_provider_changed()

        safety = QGroupBox("Sicherheit und Regeln")
        sf = QVBoxLayout(safety)
        self.guard = QCheckBox("Schutzprüfung: KI darf keine Wörter oder Namen ändern (empfohlen)")
        self.guard.setChecked(self.cfg.get("guard_enabled", True))
        self.fallback_rules = QCheckBox("Bei Verstoß den regelbereinigten Text einfügen (sonst Rohtext)")
        self.fallback_rules.setChecked(self.cfg.get("cleanup_fallback_rules", True))
        self.cloud_fallback = QCheckBox("Bei Cloud-Fehlern automatisch lokal weitermachen")
        self.cloud_fallback.setChecked(self.cfg.get("cloud_fallback_local", True))
        self.spoken = QCheckBox("Gesprochene Satzzeichen („Komma“, „neue Zeile“) – aus empfohlen")
        self.spoken.setChecked(self.cfg.get("spoken_punctuation", False))
        self.smart = QCheckBox("E-Mail- und Web-Adressen formatieren („max at example punkt de“)")
        self.smart.setChecked(self.cfg.get("smart_format", True))
        for cb in (self.guard, self.fallback_rules, self.cloud_fallback, self.spoken, self.smart):
            sf.addWidget(cb)
        lay.addWidget(safety)
        lay.addStretch(1)
        return w

    def _cleanup_provider_changed(self) -> None:
        pid = self.cleanup_provider.currentData()
        cloud = pid in P.PROVIDERS
        self.cleanup_cloud_model.setEnabled(cloud)
        if cloud:
            self._fill(self.cleanup_cloud_model, list(P.PROVIDERS[pid].cleanup_models))
            self.cleanup_cloud_model.setCurrentText(P.chosen_model(self.cfg, pid, "cleanup"))
            p = P.PROVIDERS[pid]
            self.cleanup_cloud_note.setText((p.cleanup_note + "<br>" if p.cleanup_note else "")
                                            + "Gesendet wird: " + p.sends)
        else:
            self.cleanup_cloud_note.setText("Nur aktiv, wenn oben ein Cloud-Anbieter gewählt ist.")

    def _cloud(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        if not keystore.available():
            lay.addWidget(wrap("<b>Kein Schlüsselbund gefunden.</b> Schlüssel werden nie im Klartext "
                               "gespeichert. Bitte KWallet bzw. GNOME Keyring aktivieren."))
        lay.addWidget(wrap("Schlüssel liegen nur im System-Schlüsselbund, nie in der Konfiguration und nie im Log."))
        self.key_edits: dict[str, QLineEdit] = {}
        self.key_status: dict[str, QLabel] = {}
        self.consent: dict[str, QCheckBox] = {}
        consent = self.cfg.get("cloud_consent", {})
        for p in P.PROVIDERS.values():
            box = QGroupBox(p.label)
            g = QFormLayout(box)
            edit = QLineEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            existing = keystore.get_key(p.id)
            edit.setPlaceholderText(f"gespeichert ({keystore.mask(existing)})" if existing else "API-Schlüssel")
            test = QPushButton("Testen")
            test.clicked.connect(lambda _c=False, pid=p.id: self._test_key(pid))
            g.addRow("Schlüssel", _row(edit, test))
            status = QLabel("")
            g.addRow("", status)
            cb = QCheckBox(f"Einverstanden: {p.sends}")
            cb.setChecked(bool(consent.get(p.id)))
            g.addRow("", cb)
            g.addRow("", wrap(f'<a href="{p.console}">Schlüssel beim Anbieter erstellen</a>'))
            self.key_edits[p.id], self.key_status[p.id], self.consent[p.id] = edit, status, cb
            lay.addWidget(box)
        lay.addStretch(1)
        return w

    def _dictionary(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(wrap("Namen und Fachwörter, die immer richtig geschrieben werden sollen. "
                           "„Ähnlich klingend“: Schreibweisen, die das Modell fälschlich erkennt "
                           "(z. B. Mandel für Manuel). Ihr Name aus „Allgemein“ wird automatisch aufgenommen."))
        self.dict_table = QTableWidget(0, 3)
        self.dict_table.setHorizontalHeaderLabels(["Wort", "Ähnlich klingend (Komma-getrennt)", "Gewicht"])
        self.dict_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.dict_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for raw in self.cfg.get("dictionary", []):
            e = Entry.from_any(raw)
            if e:
                self._add_row(e)
        lay.addWidget(self.dict_table)
        row = QHBoxLayout()
        for label, fn in (("Hinzufügen", lambda: self._add_row(Entry(""))), ("Entfernen", self._remove_rows),
                          ("Importieren …", self._import_dict), ("Exportieren …", self._export_dict)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        return w

    def _add_row(self, e: Entry) -> None:
        r = self.dict_table.rowCount()
        self.dict_table.insertRow(r)
        self.dict_table.setItem(r, 0, QTableWidgetItem(e.word))
        self.dict_table.setItem(r, 1, QTableWidgetItem(", ".join(e.sounds_like)))
        self.dict_table.setItem(r, 2, QTableWidgetItem(f"{e.weight:g}"))

    def _remove_rows(self) -> None:
        for r in sorted({i.row() for i in self.dict_table.selectedIndexes()}, reverse=True):
            self.dict_table.removeRow(r)

    def _entries(self) -> list[Entry]:
        out = []
        for r in range(self.dict_table.rowCount()):
            word = _cell(self.dict_table, r, 0).strip()
            if not word:
                continue
            var = _cell(self.dict_table, r, 1)
            try:
                weight = float(_cell(self.dict_table, r, 2, "1.5").replace(",", "."))
            except ValueError:
                weight = 1.5
            out.append(Entry(word, [v.strip() for v in var.split(",") if v.strip()], weight))
        return out

    def _import_dict(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Wörterbuch importieren", "", "Text (*.txt);;Alle (*)")
        if path:
            with open(path, encoding="utf-8") as fh:
                for e in import_text(fh.read()):
                    self._add_row(e)

    def _export_dict(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Wörterbuch exportieren", "voicewright-woerterbuch.txt")
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(export_text(self._entries()))

    def _insert(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.inject_method = QComboBox()
        for code, label in (("auto", "Automatisch (empfohlen)"), ("type", "Direkt tippen (unter Wayland experimentell)"),
                            ("paste", "Immer über die Zwischenablage")):
            self.inject_method.addItem(label, code)
        self.inject_method.setCurrentIndex(max(0, self.inject_method.findData(self.cfg.get("inject_method", "auto"))))
        f.addRow("Einfügen", self.inject_method)
        self.type_max = QSpinBox()
        self.type_max.setRange(0, 5000)
        self.type_max.setValue(int(self.cfg.get("type_max_chars", 300)))
        f.addRow("Direkt tippen bis Zeichen", self.type_max)
        self.terminal_shift = QCheckBox("In Terminals Strg+Umschalt+V verwenden")
        self.terminal_shift.setChecked(self.cfg.get("terminal_paste_shift", True))
        f.addRow("", self.terminal_shift)
        self.restore_clip = QCheckBox("Vorherigen Inhalt der Zwischenablage wiederherstellen")
        self.restore_clip.setChecked(self.cfg.get("restore_clipboard", True))
        f.addRow("", self.restore_clip)
        self.restore_delay = QSpinBox()
        self.restore_delay.setRange(50, 3000)
        self.restore_delay.setSuffix(" ms")
        self.restore_delay.setValue(int(self.cfg.get("clipboard_restore_delay_ms", 300)))
        f.addRow("Wiederherstellen nach", self.restore_delay)
        self.append_space = QCheckBox("Leerzeichen nach dem Text anhängen")
        self.append_space.setChecked(self.cfg.get("append_space", True))
        f.addRow("", self.append_space)
        self.ydotool = QCheckBox("ydotool erlauben (braucht uinput-Rechte, nur wenn nichts anderes geht)")
        self.ydotool.setChecked(self.cfg.get("allow_ydotool", False))
        f.addRow("", self.ydotool)
        f.addRow("Status", QLabel(self.ctl.injector.describe()))
        if session_type() == "wayland":
            grant = QPushButton("Tastatur-Freigabe bei KDE anfordern")
            grant.clicked.connect(lambda: self.ctl.injector.connect_portal(interactive=True))
            f.addRow("", grant)
        self.mic = QComboBox()
        self.mic.addItem("Systemstandard", None)
        for idx, name in audio.list_devices():
            self.mic.addItem(name, idx)
        self.mic.setCurrentIndex(max(0, self.mic.findData(self.cfg.get("mic_device"))))
        f.addRow("Mikrofon", self.mic)
        self.mic_mode = QComboBox()
        self.mic_mode.addItem("Warm halten (kein abgeschnittener Anfang, Mikrofon bleibt aktiv)", "warm")
        self.mic_mode.addItem("Nur beim Diktieren öffnen (privater, Anfang kann fehlen)", "on_demand")
        self.mic_mode.setCurrentIndex(max(0, self.mic_mode.findData(self.cfg.get("mic_mode", "warm"))))
        f.addRow("Mikrofon-Modus", self.mic_mode)
        self.preroll = QSpinBox()
        self.preroll.setRange(0, 1000)
        self.preroll.setSuffix(" ms")
        self.preroll.setValue(int(self.cfg.get("preroll_ms", 300)))
        f.addRow("Vorlauf-Puffer", self.preroll)
        self.trim = QCheckBox("Stille am Anfang und Ende abschneiden")
        self.trim.setChecked(self.cfg.get("trim_silence", True))
        f.addRow("", self.trim)
        self.max_rec = QSpinBox()
        self.max_rec.setRange(10, 3600)
        self.max_rec.setSuffix(" s")
        self.max_rec.setValue(int(self.cfg.get("max_record_seconds", 300)))
        f.addRow("Maximale Aufnahme", self.max_rec)
        return w

    def _privacy(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(wrap("Spracherkennung läuft standardmäßig lokal. Ins Log kommen nur Längen, Zeiten "
                           "und Methoden, nie der diktierte Text."))
        self.history_on = QCheckBox("Verlauf speichern (lokal, nur auf diesem Rechner)")
        self.history_on.setChecked(self.cfg.get("history_enabled", False))
        lay.addWidget(self.history_on)
        self.history_max = QSpinBox()
        self.history_max.setRange(10, 10000)
        self.history_max.setValue(int(self.cfg.get("history_max", 200)))
        lay.addWidget(_row(QLabel("Maximal Einträge"), self.history_max, stretch_first=False))
        self.history_list = QListWidget()
        for e in reversed(history.load(200)):
            self.history_list.addItem(e.get("text", ""))
        lay.addWidget(self.history_list)
        self.log_level = QComboBox()
        for lvl in ("INFO", "DEBUG", "WARNING"):
            self.log_level.addItem(lvl, lvl)
        self.log_level.setCurrentIndex(max(0, self.log_level.findData(self.cfg.get("log_level", "INFO"))))
        lay.addWidget(_row(QLabel("Log-Stufe (wirkt nach Neustart)"), self.log_level, stretch_first=False))
        clear = QPushButton("Verlauf löschen")
        clear.clicked.connect(self._clear_history)
        logs = QPushButton("Log-Ordner öffnen")
        logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(logs_dir()))))
        lay.addWidget(_row(clear, logs, stretch_first=False))
        return w

    # --------------------------------------------------------------- helpers
    def _clear_history(self) -> None:
        history.clear()
        self.history_list.clear()

    def _fill(self, combo: QComboBox, items: list[str]) -> None:
        current = combo.currentText()
        combo.clear()
        combo.addItems(items)
        if current:
            combo.setCurrentText(current)

    def _on_models(self, combo: QComboBox, items: list) -> None:
        self._fill(combo, [str(i) for i in items])

    def _load_models(self, combo: QComboBox, provider: str, kind: str) -> None:
        if provider not in P.PROVIDERS:
            return
        threading.Thread(target=lambda: self.sig.models.emit(combo, P.list_models(provider, kind, refresh=True)),
                         daemon=True).start()

    def _test_key(self, pid: str) -> None:
        key = self.key_edits[pid].text().strip() or keystore.get_key(pid) or ""
        if not key:
            self.key_status[pid].setText("Kein Schlüssel eingegeben")
            return
        self.key_status[pid].setText("Teste …")
        threading.Thread(target=lambda: self.sig.result.emit(pid, *test_key(pid, key)), daemon=True).start()

    def _on_key_test(self, pid: str, ok: bool, msg: str) -> None:
        self.key_status[pid].setText(("✓ " if ok else "✗ ") + msg)

    # ----------------------------------------------------------------- apply
    def apply(self) -> None:
        mode = next((b.property("mode") for b in self.mode_group.buttons() if b.isChecked()), "hybrid")
        hk = self.hotkey.value or self.cfg.get("hotkey")
        try:
            keys.parse(hk)
        except ValueError as exc:
            QMessageBox.warning(self, "Kürzel", str(exc))
            return
        consent = {pid: cb.isChecked() for pid, cb in self.consent.items()}
        for pid, edit in self.key_edits.items():
            if edit.text().strip():
                if not keystore.set_key(pid, edit.text().strip()):
                    QMessageBox.warning(self, "Schlüssel", "Konnte nicht im Schlüsselbund speichern.")
                edit.clear()
        asr_models = dict(self.cfg.get("cloud_asr_models", {}))
        if self.asr_provider.currentData() in P.PROVIDERS:
            asr_models[self.asr_provider.currentData()] = self.asr_cloud_model.currentText().strip()
        cl_models = dict(self.cfg.get("cloud_cleanup_models", {}))
        if self.cleanup_provider.currentData() in P.PROVIDERS:
            cl_models[self.cleanup_provider.currentData()] = self.cleanup_cloud_model.currentText().strip()
        for pid in {self.asr_provider.currentData(), self.cleanup_provider.currentData()}:
            if pid in P.PROVIDERS and not consent.get(pid):
                QMessageBox.information(self, "Cloud", f"Bitte unter „Cloud-Schlüssel“ der Übertragung an "
                                                       f"{P.PROVIDERS[pid].label} zustimmen. Bis dahin wird lokal gearbeitet.")
        gpu = self.gpu_layers.text().strip() or "auto"
        values = {
            "user_name": self.user_name.text().strip(),
            "language": self.language.currentData(),
            "dialect": self.dialect.currentData(),
            "pill_enabled": self.pill.isChecked(),
            "preload_models": self.preload.isChecked(),
            "hotkey": hk, "hotkey_mode": mode, "hybrid_tap_ms": self.tap_ms.value(),
            "asr_provider": self.asr_provider.currentData(),
            "speech_model": self.asr_model.model_id() or self.cfg.get("speech_model"),
            "cloud_asr_models": asr_models,
            "hotwords_enabled": self.hotwords.isChecked(), "hotword_score": self.hotword_score.value(),
            "beam_size": self.beam.value(), "whisper_device": self.whisper_device.currentData(),
            "cleanup_provider": self.cleanup_provider.currentData(),
            "cleanup_model": self.cleanup_model.model_id() or self.cfg.get("cleanup_model"),
            "cloud_cleanup_models": cl_models,
            "llama_server_path": self.llama_path.text().strip(),
            "gpu_layers": gpu if gpu == "auto" or gpu.isdigit() else "auto",
            "guard_enabled": self.guard.isChecked(), "cleanup_fallback_rules": self.fallback_rules.isChecked(),
            "cloud_fallback_local": self.cloud_fallback.isChecked(),
            "spoken_punctuation": self.spoken.isChecked(), "smart_format": self.smart.isChecked(),
            "cloud_consent": consent,
            "dictionary": [e.to_dict() for e in self._entries()],
            "inject_method": self.inject_method.currentData(), "type_max_chars": self.type_max.value(),
            "terminal_paste_shift": self.terminal_shift.isChecked(),
            "restore_clipboard": self.restore_clip.isChecked(),
            "clipboard_restore_delay_ms": self.restore_delay.value(),
            "append_space": self.append_space.isChecked(), "allow_ydotool": self.ydotool.isChecked(),
            "mic_device": self.mic.currentData(), "mic_mode": self.mic_mode.currentData(),
            "preroll_ms": self.preroll.value(), "trim_silence": self.trim.isChecked(),
            "max_record_seconds": self.max_rec.value(),
            "history_enabled": self.history_on.isChecked(), "history_max": self.history_max.value(),
            "log_level": self.log_level.currentData(),
            "autostart": self.autostart.isChecked(),
        }
        self.cfg.update(values)
        autostart.set_enabled(self.autostart.isChecked())
        self.ctl.apply_settings()

    def _ok(self) -> None:
        self.apply()
        self.accept()

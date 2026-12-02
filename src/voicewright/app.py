"""Application controller: hotkey -> recorder -> worker (ASR, cleanup) -> injector.

Threads
  * Qt main thread: UI, tray, pill, clipboard, text insertion
  * hotkey backend thread (portal / pynput): only emits signals
  * one worker thread: recognition and cleanup, strictly in order
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication

from voicewright import engines, hardware, history
from voicewright.audio import Recorder
from voicewright.cleanup.pipeline import Cleaner
from voicewright.config import Config
from voicewright.engines import sherpa as sherpa_mod
from voicewright.engines import whisper as whisper_mod
from voicewright.flow import DictationFlow, FlowResult
from voicewright.hotkey import backends
from voicewright.hotkey.state import Action, DictationMachine
from voicewright.inject.injector import Injector
from voicewright.models import ALL_BY_ID, is_downloaded
from voicewright.runtime import LlamaServer
from voicewright.ui.pill import Pill
from voicewright.ui.tray import Tray

log = logging.getLogger(__name__)

ERRORS = {
    "NO_SPEECH": ("nospeech", ""),
    "EMPTY": ("nospeech", ""),
    "SHERPA_MISSING": ("error", "sherpa-onnx fehlt"),
    "WHISPER_MISSING": ("error", "faster-whisper fehlt"),
    "MODEL_MISSING": ("error", "Modell fehlt – bitte in den Einstellungen herunterladen"),
}


class Controller(QObject):
    sig_press = Signal(str)
    sig_release = Signal(str)
    sig_cancel = Signal()
    sig_result = Signal(object, float)
    sig_level = Signal(float)

    def __init__(self, app: QApplication, config: Config) -> None:
        super().__init__()
        self.app = app
        self.config = config
        self.hardware = hardware.detect()
        self.sherpa_ok = sherpa_mod.available()
        self.whisper_ok = whisper_mod.available()
        self.llama = LlamaServer(config)
        self.transcriber = engines.Transcriber(config)
        self.cleaner = Cleaner(config, self.llama)
        self.flow = DictationFlow(config, self.transcriber, self.cleaner)
        self.injector = Injector(config, schedule=lambda ms, fn: QTimer.singleShot(ms, fn))
        self.recorder = Recorder(config, on_level=self.sig_level.emit)
        self.machine = DictationMachine(config.get("hotkey_mode"), int(config.get("hybrid_tap_ms")), self._on_action)
        self.hotkey: backends.Backend = backends.Backend()
        self.pill = Pill()
        self.tray = Tray(self)
        self._jobs: queue.Queue = queue.Queue()
        self._busy = 0
        self._settings: Any = None
        self._wizard: Any = None

        self.sig_press.connect(self._press)
        self.sig_release.connect(self._release)
        self.sig_cancel.connect(self.cancel)
        self.sig_result.connect(self._deliver)
        self.sig_level.connect(self.pill.set_level)
        threading.Thread(target=self._worker, daemon=True, name="dictation-worker").start()

    # ----------------------------------------------------------- lifecycle
    def start(self) -> None:
        self._ensure_runnable_model()
        self.tray.show()
        self._start_hotkey()
        self.recorder.warm_up()
        self.injector.connect_portal(interactive=False)
        if self.config.get("preload_models", True):
            self.transcriber.preload()
            provider = self.config.get("cleanup_provider")
            if provider == "local" or (provider not in ("off", "rules", "local")
                                       and self.config.get("cloud_fallback_local", True)
                                       and is_downloaded(self.config.get("cleanup_model"))):
                self.llama.preload()
        if not self.config.get("onboarding_done", False):
            QTimer.singleShot(200, self.show_onboarding)

    def _ensure_runnable_model(self) -> None:
        m = ALL_BY_ID.get(self.config.get("speech_model"))
        if m is not None and m.engine == "sherpa-onnx" and not self.sherpa_ok and self.whisper_ok:
            log.warning("sherpa-onnx missing; switching to whisper-small")
            self.config.set("speech_model", "whisper-small")

    def _start_hotkey(self) -> None:
        self.hotkey.stop()
        self.hotkey = backends.create()
        args = (self.sig_press.emit, self.sig_release.emit, self.sig_cancel.emit)
        try:
            ok = self.hotkey.start(self.config.get("hotkey"), *args)
        except ValueError as exc:
            log.warning("Invalid shortcut %r (%s); using the default", self.config.get("hotkey"), exc)
            self.config.set("hotkey", "ctrl+shift+space")
            ok = self.hotkey.start("ctrl+shift+space", *args)
        if not ok:
            log.warning("Hotkey backend %s failed: %s", self.hotkey.kind, self.hotkey.error)
            self.tray.showMessage("Voicewright", "Globales Kürzel nicht verfügbar. Tray-Symbol anklicken "
                                                 "oder 'voicewright --toggle' als Kurzbefehl einrichten.")

    def hotkey_status(self) -> str:
        if self.hotkey.kind == "none":
            return "keine (nur 'voicewright --toggle' / Tray)"
        return self.hotkey.kind + (f" – Fehler: {self.hotkey.error}" if self.hotkey.error else "")

    def apply_settings(self) -> None:
        self.machine.mode = self.config.get("hotkey_mode", "hybrid")
        self.machine.tap_ms = int(self.config.get("hybrid_tap_ms", 300))
        self._start_hotkey()
        self.recorder.apply_settings()
        self.transcriber.reload()
        if self.config.get("cleanup_provider") == "local" and self.config.get("preload_models", True):
            self.llama.preload()
        if not self.config.get("pill_enabled", True):
            self.pill.hide()

    def quit(self) -> None:
        self.hotkey.stop()
        self.recorder.shutdown()
        self.llama.stop()
        self.injector.shutdown()
        self._jobs.put(("quit",))
        self.app.quit()

    # ------------------------------------------------------------ commands
    def handle_command(self, cmd: str) -> None:
        """Commands from a second instance (``voicewright --toggle`` etc.)."""
        cmd = cmd.strip()
        if cmd == "toggle":
            self.toggle()
        elif cmd == "press":
            self._press("cli")
        elif cmd == "release":
            self._release("cli")
        elif cmd == "cancel":
            self.cancel()
        elif cmd == "settings":
            self.show_settings()
        elif cmd == "quit":
            self.quit()

    @Slot()
    def toggle(self) -> None:
        self.machine.toggle()

    @Slot()
    def cancel(self) -> None:
        self.machine.cancel()

    @Slot(str)
    def _press(self, _sid: str) -> None:
        self.machine.press(time.monotonic())

    @Slot(str)
    def _release(self, _sid: str) -> None:
        self.machine.release(time.monotonic())

    def _on_action(self, action: Action) -> None:
        if action is Action.START:
            if not self.recorder.start():
                self.machine.reset()
                self._state("error", "Mikrofon: " + self.recorder.error[:60], 4000)
                return
            self.hotkey.set_recording(True)
            self._state("recording")
        elif action is Action.STOP:
            self.hotkey.set_recording(False)
            released = time.perf_counter()
            audio, rate = self.recorder.stop()
            self._busy += 1
            self._state("processing")
            self._jobs.put(("audio", audio, rate, released))
        elif action is Action.CANCEL:
            self.hotkey.set_recording(False)
            self.recorder.cancel()
            self._state("cancelled", "", 1200)

    # -------------------------------------------------------------- worker
    def _worker(self) -> None:
        while True:
            job = self._jobs.get()
            if job[0] == "quit":
                return
            _, audio, rate, released = job
            try:
                res = self.flow.process(audio, rate)
            except Exception as exc:  # noqa: BLE001
                log.exception("Dictation failed")
                res = FlowResult(error=type(exc).__name__)
            self.sig_result.emit(res, released)

    @Slot(object, float)
    def _deliver(self, res: FlowResult, released: float) -> None:
        self._busy = max(0, self._busy - 1)
        if res.error:
            code = res.error.split(":")[0]
            state, detail = ERRORS.get(code, ("error", res.error[:60]))
            self._state(state, detail, 3500)
            return
        ir = self.injector.insert(res.text)
        res.timings["inject_ms"] = ir.ms
        res.timings["release_to_text_ms"] = (time.perf_counter() - released) * 1000
        log.info("Inserted via %s in %.0f ms; release -> text %.0f ms",
                 ir.method, ir.ms, res.timings["release_to_text_ms"])
        history.add(self.config, res.raw, res.text, {"engine": res.engine, "cleanup": res.cleanup,
                                                     "timings": res.timings, "inject": ir.method})
        detail = ""
        if res.guard_ok is False:
            detail = "KI-Änderung verworfen"
        elif any(n.endswith((":timeout", ":offline", ":rate", ":auth", ":server")) for n in res.notes):
            detail = "Cloud nicht erreichbar – lokal"
        if ir.clipboard_only:
            self._state("clipboard", "", 5000)
        elif not ir.ok:
            self._state("error", "Einfügen fehlgeschlagen", 4000)
        else:
            self._state("done", detail, 2500 if detail else 1200)

    # ------------------------------------------------------------------ ui
    def _state(self, state: str, detail: str = "", timeout_ms: int = 0) -> None:
        tray_state = {"clipboard": "done", "nospeech": "idle", "cancelled": "idle"}.get(state, state)
        if self._busy and state != "recording" and not self.recorder.recording:
            tray_state = "processing"
        if self.recorder.recording:
            tray_state = "recording"
        self.tray.set_state(tray_state, detail)
        if self.config.get("pill_enabled", True):
            if self.recorder.recording and state != "recording":
                return
            self.pill.set_state(state, detail, timeout_ms)

    def show_settings(self) -> None:
        from voicewright.ui.settings import SettingsDialog
        if self._settings is None or not self._settings.isVisible():
            self._settings = SettingsDialog(self)
        self._settings.show()
        self._settings.raise_()
        self._settings.activateWindow()

    def show_onboarding(self) -> None:
        from voicewright.ui.onboarding import Onboarding
        if self._wizard is None or not self._wizard.isVisible():
            self._wizard = Onboarding(self)
        self._wizard.show()
        self._wizard.raise_()

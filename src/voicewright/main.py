"""Entry point.

  voicewright                start (or open the settings of the running instance)
  voicewright --background   start without opening any window
  voicewright --toggle       start/stop dictation in the running instance
  voicewright --press / --release / --cancel / --settings / --quit
  voicewright --transcribe FILE.wav   recognise + clean a file, print the text
  voicewright --selftest     print an environment report (no window)
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import sys
import time

from voicewright import __version__
from voicewright.paths import logs_dir, runtime_dir

SERVER_NAME = "voicewright-ipc"
COMMANDS = ("toggle", "press", "release", "cancel", "settings", "quit")


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    fh = logging.handlers.RotatingFileHandler(logs_dir() / "voicewright.log", maxBytes=1_000_000,
                                              backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root.addHandler(sh)


def _send(cmd: str, timeout_ms: int = 800) -> bool:
    """Deliver a command to a running instance. True if one answered."""
    from PySide6.QtNetwork import QLocalSocket  # type: ignore
    sock = QLocalSocket()
    sock.connectToServer(SERVER_NAME)
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write((cmd + "\n").encode())
    sock.flush()
    sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    return True


def selftest() -> int:
    from voicewright import hardware, keystore
    from voicewright.config import Config
    from voicewright.engines import sherpa, whisper
    from voicewright.hotkey.backends import desktop, session_type
    from voicewright.inject.clipboard import WlClipboard
    from voicewright.inject.keyboard import wtype_available
    from voicewright.models import ASR_CATALOG, CLEANUP_CATALOG, is_downloaded
    from voicewright.runtime import find_llama_server
    cfg = Config()
    hw = hardware.detect()
    report: dict = {
        "version": __version__, "python": sys.version.split()[0], "platform": sys.platform,
        "session": session_type(), "desktop": desktop(), "hardware": hw.summary(), "tier": hw.tier,
        "sherpa_onnx": sherpa.available(), "faster_whisper": whisper.available(),
        "llama_server": str(find_llama_server(cfg.get("llama_server_path", "")) or ""),
        "keyring": keystore.available(), "wl_clipboard": WlClipboard.available(), "wtype": wtype_available(),
        "models": {m.id: is_downloaded(m.id) for m in ASR_CATALOG + CLEANUP_CATALOG},
        "config": {k: cfg.get(k) for k in ("language", "dialect", "asr_provider", "speech_model",
                                          "cleanup_provider", "cleanup_model", "hotkey", "hotkey_mode",
                                          "inject_method", "mic_mode")},
    }
    try:
        import sounddevice  # type: ignore
        report["sounddevice"] = getattr(sounddevice, "__version__", True)
    except Exception as exc:  # noqa: BLE001
        report["sounddevice"] = f"missing: {exc}"
    try:
        import PySide6
        report["pyside6"] = PySide6.__version__
    except Exception as exc:  # noqa: BLE001
        report["pyside6"] = f"missing: {exc}"
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def transcribe_file(path: str) -> int:
    import wave

    import numpy as np

    from voicewright.cleanup.pipeline import Cleaner
    from voicewright.config import Config
    from voicewright.engines import Transcriber
    from voicewright.flow import DictationFlow
    from voicewright.runtime import LlamaServer
    cfg = Config()
    with wave.open(path, "rb") as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        print("Nur 16-bit PCM WAV wird unterstützt", file=sys.stderr)
        return 2
    audio = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        audio = audio.reshape(-1, ch).mean(axis=1)
    llama = LlamaServer(cfg)
    res = DictationFlow(cfg, Transcriber(cfg), Cleaner(cfg, llama)).process(audio, rate)
    llama.stop()
    print(json.dumps({"raw": res.raw, "text": res.text, "error": res.error, "engine": res.engine,
                      "cleanup": res.cleanup, "timings": res.timings, "notes": res.notes},
                     ensure_ascii=False, indent=2))
    return 0 if not res.error else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="voicewright", description="Lokales Diktieren mit Tastenkürzel")
    for c in COMMANDS:
        ap.add_argument(f"--{c}", action="store_true", help=f"{c} in der laufenden Instanz")
    ap.add_argument("--background", action="store_true", help="ohne Fenster starten")
    ap.add_argument("--selftest", action="store_true", help="Umgebungsbericht ausgeben")
    ap.add_argument("--transcribe", metavar="WAV", help="Datei erkennen und bereinigen")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.transcribe:
        logging.basicConfig(level=logging.WARNING)
        return transcribe_file(args.transcribe)

    from voicewright.config import Config
    cfg = Config()
    setup_logging(cfg.get("log_level", "INFO"))
    log = logging.getLogger("voicewright")

    from PySide6.QtCore import QLockFile
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWidgets import QApplication

    cmd = next((c for c in COMMANDS if getattr(args, c)), "")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Voicewright")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("io.github.mixxermannipro.Voicewright")
    app.setQuitOnLastWindowClosed(False)

    # A lock file decides who is the primary instance (fixes the 2.0 400 ms
    # socket race). A second instance only forwards its command.
    lock = QLockFile(str(runtime_dir() / "voicewright.lock"))
    if not lock.tryLock(100):
        for _ in range(10):
            if _send(cmd or "settings"):
                return 0
            app.processEvents()
            time.sleep(0.3)
        log.error("Another instance holds the lock but does not answer")
        return 1
    if cmd and cmd != "settings":
        log.info("No running instance; starting one for --%s", cmd)

    from voicewright.app import Controller
    ctl = Controller(app, cfg)
    server = QLocalServer()
    QLocalServer.removeServer(SERVER_NAME)
    if not server.listen(SERVER_NAME):
        log.warning("IPC server failed: %s", server.errorString())

    def on_conn() -> None:
        sock = server.nextPendingConnection()

        def read() -> None:
            for line in bytes(sock.readAll().data()).decode(errors="ignore").splitlines():
                ctl.handle_command(line)
        sock.readyRead.connect(read)
        sock.disconnected.connect(sock.deleteLater)
    server.newConnection.connect(on_conn)

    ctl.start()
    if cmd:
        ctl.handle_command(cmd)
    elif not args.background and cfg.get("onboarding_done", False):
        ctl.tray.showMessage("Voicewright", "Läuft im Hintergrund. Kürzel drücken und sprechen.")
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    raise SystemExit(main())

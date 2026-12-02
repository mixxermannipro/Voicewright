"""Local llama.cpp server for AI cleanup.

* One server process per model, started at app start (``preload``) and kept
  warm, so the first dictation does not wait for model loading.
* Prefers a system ``llama-server`` (e.g. Fedora package, often with GPU
  support), else the pinned CPU build downloaded by ``models.py``.
* Binds to 127.0.0.1 on a random free port only.
* GPU offload (``-ngl``) when enough VRAM is detected.
* Log file is rotated (2 MB, 3 files) and its handle is closed on stop.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from voicewright.hardware import detect, llama_gpu_layers
from voicewright.models import ALL_BY_ID, is_downloaded, llama_runtime_dir, model_path
from voicewright.paths import logs_dir

log = logging.getLogger(__name__)

LOG_MAX = 2 * 1024 * 1024


def find_llama_server(configured: str = "") -> Path | None:
    if configured and Path(configured).is_file():
        return Path(configured)
    exe = "llama-server.exe" if sys.platform.startswith("win") else "llama-server"
    system = shutil.which(exe)
    if system:
        return Path(system)
    root = llama_runtime_dir()
    if root.exists():
        for p in root.rglob(exe):
            if p.is_file():
                if not sys.platform.startswith("win"):
                    p.chmod(p.stat().st_mode | 0o111)
                return p
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _rotate(path: Path, keep: int = 3) -> None:
    if not path.exists() or path.stat().st_size < LOG_MAX:
        return
    for i in range(keep - 1, 0, -1):
        older = path.with_suffix(f".log.{i}")
        newer = path.with_suffix(f".log.{i - 1}") if i > 1 else path
        if newer.exists():
            newer.replace(older)


class LlamaServer:
    def __init__(self, config) -> None:
        self.config = config
        self._proc: subprocess.Popen | None = None
        self._log_fh: Any = None
        self._model_id = ""
        self._port = 0
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self.error = ""

    @property
    def url(self) -> str:
        return f"<scrubbed-url-domain>}"

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def available(self) -> bool:
        return find_llama_server(self.config.get("llama_server_path", "")) is not None

    def preload(self) -> None:
        threading.Thread(target=self.ensure_started, kwargs={"wait": 120}, daemon=True,
                         name="llama-preload").start()

    def ensure_started(self, wait: float = 60.0) -> bool:
        model_id = self.config.get("cleanup_model")
        with self._lock:
            if self.running and self._model_id == model_id and self._ready.is_set():
                return True
            if not (self.running and self._model_id == model_id):
                self._stop_locked()
                if not self._start_locked(model_id):
                    return False
        return self._ready.wait(wait)

    def _start_locked(self, model_id: str) -> bool:
        model = ALL_BY_ID.get(model_id)
        if model is None or not is_downloaded(model_id):
            self.error = f"Modell {model_id} fehlt"
            return False
        exe = find_llama_server(self.config.get("llama_server_path", ""))
        if exe is None:
            self.error = "llama-server nicht gefunden"
            return False
        gguf = model_path(model_id) / model.files[0].name
        self._port = _free_port()
        ngl = llama_gpu_layers(detect(), model.size_mb, self.config.get("gpu_layers", "auto"))
        threads = max(2, min(8, (os.cpu_count() or 4) - 1))
        args = [str(exe), "-m", str(gguf), "--host", "127.0.0.1", "--port", str(self._port),
                "-c", "4096", "-ngl", str(ngl), "-t", str(threads), "--parallel", "1"]
        logfile = logs_dir() / "llama-server.log"
        _rotate(logfile)
        self._log_fh = open(logfile, "ab")  # noqa: SIM115 - closed in _close_log
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
        log.info("Starting llama-server (%s, ngl=%s)", model_id, ngl)
        try:
            self._proc = subprocess.Popen(args, stdout=self._log_fh, stderr=subprocess.STDOUT,
                                          stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError as exc:
            self.error = str(exc)
            self._close_log()
            return False
        self._model_id = model_id
        self._ready.clear()
        threading.Thread(target=self._wait_health, args=(self._proc,), daemon=True).start()
        return True

    def _wait_health(self, proc: subprocess.Popen) -> None:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                with urllib.request.urlopen(f"{self.url}/health", timeout=2) as r:
                    if r.status == 200:
                        log.info("llama-server ready")
                        self._warmup()
                        self._ready.set()
                        return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        self.error = "llama-server startete nicht (siehe logs/llama-server.log)"
        log.warning(self.error)

    def _warmup(self) -> None:
        body = json.dumps({"messages": [{"role": "user", "content": "ok /no_think"}],
                           "max_tokens": 1, "chat_template_kwargs": {"enable_thinking": False}}).encode()
        req = urllib.request.Request(f"{self.url}/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=60).read()
        except Exception:  # noqa: BLE001
            pass

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        proc, self._proc = self._proc, None
        self._ready.clear()
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._close_log()

    def _close_log(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            finally:
                self._log_fh = None

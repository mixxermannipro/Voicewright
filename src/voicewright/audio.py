"""Microphone capture with a warm stream and a pre-roll ring buffer.

``mic_mode = "warm"`` keeps the input stream open while the app runs. Audio
is only held in a short in-memory ring buffer (``preroll_ms``) and dropped
continuously; nothing is stored or sent. When recording starts, the ring
buffer is prepended, so the first syllable spoken together with the key
press is not lost. KDE shows the microphone as "in use" in this mode.

``mic_mode = "on_demand"`` opens the stream only while recording (more
private, but the first ~100–300 ms can be cut off).
"""
from __future__ import annotations

import collections
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

RATE = 16000


def list_devices() -> list[tuple[int, str]]:
    try:
        import sounddevice as sd  # type: ignore
        return [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d.get("max_input_channels", 0) > 0]
    except Exception:  # noqa: BLE001
        return []


def trim_silence(audio: np.ndarray, rate: int = RATE, margin_ms: int = 250) -> np.ndarray:
    """Cut leading/trailing silence with an adaptive threshold."""
    if audio.size < rate // 10:
        return audio
    frame = int(rate * 0.03)
    n = audio.size // frame
    if n < 3:
        return audio
    rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1))
    floor = float(np.percentile(rms, 10))
    peak = float(np.percentile(rms, 95))
    # A clip that is speech from start to end has a "floor" equal to speech;
    # capping by a quarter of the peak keeps it from being dropped.
    thr = max(0.006, min(floor * 3.0, peak * 0.25))
    voiced = np.where(rms > thr)[0]
    if voiced.size == 0:
        return audio[:0]
    m = int(margin_ms / 30)
    start = max(0, voiced[0] - m) * frame
    end = min(n, voiced[-1] + 1 + m) * frame
    return audio[start:end]


def has_speech(audio: np.ndarray, rate: int = RATE) -> bool:
    return trim_silence(audio, rate, 0).size > rate * 0.15


class Recorder:
    def __init__(self, config, on_level: Callable[[float], None] | None = None) -> None:
        self.config = config
        self.on_level = on_level
        self._stream: Any = None
        self._rate = RATE
        self._lock = threading.Lock()
        self._recording = False
        self._chunks: list[np.ndarray] = []
        self._ring: collections.deque = collections.deque()
        self._ring_samples = 0
        self._started_at = 0.0
        self.error = ""

    def _open(self) -> bool:
        if self._stream is not None:
            return True
        try:
            import sounddevice as sd  # type: ignore
        except Exception as exc:  # noqa: BLE001
            self.error = f"sounddevice fehlt: {exc}"
            return False
        device = self.config.get("mic_device")
        for rate in (RATE, None):
            try:
                if rate is None:
                    info = sd.query_devices(device, "input")
                    rate = int(info["default_samplerate"])
                self._stream = sd.InputStream(samplerate=rate, channels=1, dtype="float32",
                                              device=device, blocksize=int(rate * 0.02),
                                              callback=self._callback, latency="low")
                self._stream.start()
                self._rate = rate
                self.error = ""
                log.info("Microphone open at %d Hz (%s)", rate, self.config.get("mic_mode"))
                return True
            except Exception as exc:  # noqa: BLE001
                self._stream = None
                self.error = str(exc)
        log.warning("Could not open microphone: %s", self.error)
        return False

    def _close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ARG002
        chunk = indata[:, 0].copy()
        with self._lock:
            if self._recording:
                self._chunks.append(chunk)
            else:
                self._ring.append(chunk)
                self._ring_samples += chunk.size
                limit = int(self._rate * self.config.get("preroll_ms", 300) / 1000)
                while self._ring and self._ring_samples - self._ring[0].size >= limit:
                    self._ring_samples -= self._ring.popleft().size
        if self.on_level is not None and self._recording:
            try:
                self.on_level(float(min(1.0, np.sqrt(np.mean(chunk ** 2)) * 8)))
            except Exception:  # noqa: BLE001
                pass

    def warm_up(self) -> None:
        if self.config.get("mic_mode", "warm") == "warm":
            self._open()

    def apply_settings(self) -> None:
        if self._recording:
            return
        self._close()
        self.warm_up()

    @property
    def recording(self) -> bool:
        return self._recording

    def start(self) -> bool:
        if not self._open():
            return False
        with self._lock:
            self._chunks = list(self._ring)
            self._ring.clear()
            self._ring_samples = 0
            self._recording = True
            self._started_at = time.monotonic()
        return True

    def stop(self) -> tuple[np.ndarray, int]:
        with self._lock:
            self._recording = False
            chunks, self._chunks = self._chunks, []
        if self.config.get("mic_mode", "warm") != "warm":
            self._close()
        audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        audio = audio[: self._rate * int(self.config.get("max_record_seconds", 300))]
        if self.config.get("trim_silence", True):
            audio = trim_silence(audio, self._rate)
        return audio, self._rate

    def cancel(self) -> None:
        with self._lock:
            self._recording = False
            self._chunks = []

    def elapsed(self) -> float:
        return time.monotonic() - self._started_at if self._recording else 0.0

    def shutdown(self) -> None:
        self.cancel()
        self._close()

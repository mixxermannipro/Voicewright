"""Speech recognition engines and the Transcriber facade."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger(__name__)


class EngineError(Exception):
    pass


@dataclass
class Transcript:
    text: str
    lang: str = ""
    engine: str = ""
    model: str = ""
    ms: float = 0.0
    notes: list[str] = field(default_factory=list)


class Transcriber:
    """Chooses local or cloud recognition and falls back to local on errors."""

    def __init__(self, config) -> None:
        from voicewright.engines.sherpa import SherpaEngine
        from voicewright.engines.whisper import WhisperEngine

        self.config = config
        self.sherpa = SherpaEngine(config)
        self.whisper = WhisperEngine(config)
        self._lock = threading.Lock()

    def _local(self):
        from voicewright.models import ALL_BY_ID
        model = ALL_BY_ID.get(self.config.get("speech_model"))
        if model is None:
            raise EngineError("MODEL_UNKNOWN")
        return self.sherpa if model.engine == "sherpa-onnx" else self.whisper

    def preload(self) -> None:
        def run() -> None:
            try:
                self._local().load()
                # A tiny silent decode warms caches and thread pools.
                self._local().transcribe(np.zeros(16000 // 2, dtype=np.float32))
            except Exception as exc:  # noqa: BLE001
                log.info("Preload skipped: %s", exc)
        threading.Thread(target=run, daemon=True, name="asr-preload").start()

    def reload(self) -> None:
        self.sherpa.unload()
        self.whisper.unload()
        if self.config.get("preload_models", True):
            self.preload()

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> Transcript:
        t0 = time.perf_counter()
        provider = self.config.get("asr_provider", "local")
        notes: list[str] = []
        if provider != "local":
            from voicewright.engines.cloud import CloudTranscriber
            from voicewright.net import CloudError
            try:
                text, lang, model = CloudTranscriber(self.config).transcribe(provider, audio, sample_rate)
                return Transcript(text, lang, provider, model, (time.perf_counter() - t0) * 1000)
            except CloudError as exc:
                notes.append(f"{provider}:{exc.kind}")
                if not self.config.get("cloud_fallback_local", True):
                    raise EngineError(f"CLOUD_{exc.kind.upper()}") from exc
                log.info("Cloud recognition failed (%s); using local model", exc.kind)
        engine = self._local()
        with self._lock:
            text, lang = engine.transcribe(audio, sample_rate)
        return Transcript(text, lang, engine.name, self.config.get("speech_model"),
                          (time.perf_counter() - t0) * 1000, notes)

    @property
    def hotwords_active(self) -> bool:
        return self.sherpa.hotwords_active


def resample(audio: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or audio.size == 0:
        return audio.astype(np.float32, copy=False)
    n = int(round(audio.size * dst / src))
    x_old = np.linspace(0.0, 1.0, num=audio.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)

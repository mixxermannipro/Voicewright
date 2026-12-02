"""faster-whisper engine (CTranslate2). GPU if available, CPU int8 otherwise."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

import numpy as np

from voicewright import dialect as dialect_mod
from voicewright.dictionary import load_entries, prompt_hint
from voicewright.engines import EngineError, resample
from voicewright.models import is_downloaded, model_path

log = logging.getLogger(__name__)


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def cuda_available() -> bool:
    try:
        import ctranslate2  # type: ignore
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        return False


class WhisperEngine:
    name = "faster-whisper"

    def __init__(self, config) -> None:
        self.config = config
        self._model: Any = None
        self._key: tuple | None = None
        self._lock = threading.Lock()

    def _device(self) -> tuple[str, str]:
        dev = self.config.get("whisper_device", "auto")
        if dev == "auto":
            dev = "cuda" if cuda_available() else "cpu"
        return dev, ("float16" if dev == "cuda" else "int8")

    def load(self, model_id: str | None = None) -> None:
        model_id = model_id or self.config.get("speech_model")
        if not is_downloaded(model_id):
            raise EngineError(f"MODEL_MISSING:{model_id}")
        dev, compute = self._device()
        key = (model_id, dev, compute)
        with self._lock:
            if self._model is not None and self._key == key:
                return
            try:
                from faster_whisper import WhisperModel  # type: ignore
            except Exception as exc:  # noqa: BLE001
                raise EngineError("WHISPER_MISSING") from exc
            t0 = time.perf_counter()
            try:
                self._model = WhisperModel(str(model_path(model_id)), device=dev, compute_type=compute)
            except Exception as exc:  # noqa: BLE001
                if dev != "cuda":
                    raise EngineError(str(exc)) from exc
                log.warning("CUDA load failed (%s); using CPU", exc)
                self._model = WhisperModel(str(model_path(model_id)), device="cpu", compute_type="int8")
                key = (model_id, "cpu", "int8")
            self._key = key
            log.info("Loaded Whisper %s on %s in %.1fs", model_id, key[1], time.perf_counter() - t0)

    def _prompt(self) -> str:
        d = self.config.get("dialect", "standard")
        entries = load_entries(self.config.get("dictionary", []), self.config.get("user_name", ""),
                               dialect_mod.hotwords(d) if d != "standard" else [])
        return prompt_hint(entries, 200)

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> tuple[str, str]:
        if audio is None or audio.size < sample_rate * 0.2:
            return "", ""
        self.load()
        data = resample(audio.astype(np.float32), sample_rate, 16000)
        lang = self.config.get("language", "auto")
        with self._lock:
            segments, info = self._model.transcribe(
                data, language=None if lang in ("auto", "", None) else lang,
                beam_size=5, vad_filter=True, vad_parameters={"min_silence_duration_ms": 500},
                initial_prompt=self._prompt() or None, condition_on_previous_text=False)
            text = " ".join(s.text.strip() for s in segments).strip()
        return text, getattr(info, "language", "") or ""

    def unload(self) -> None:
        with self._lock:
            self._model = None
            self._key = None

"""sherpa-onnx: Parakeet TDT (NeMo transducer) and SenseVoice.

Hotwords: with dictionary entries and a transducer model the recogniser runs
``modified_beam_search`` with a pre-tokenised hotwords file (biasing in
sherpa-onnx). If the installed sherpa-onnx rejects this for the NeMo
transducer, the engine falls back to ``greedy_search`` and reports
``hotwords_active = False``; the dictionary post-correction still runs.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from voicewright import dialect as dialect_mod
from voicewright.dictionary import load_entries, load_vocab, write_hotwords_file
from voicewright.engines import EngineError, resample
from voicewright.models import ALL_BY_ID, is_downloaded, model_path
from voicewright.paths import cache_dir

log = logging.getLogger(__name__)
_preloaded = False


def preload_libs() -> None:
    """Make the bundled onnxruntime libraries findable (venv lib/lib64 split)."""
    global _preloaded
    if _preloaded:
        return
    _preloaded = True
    for entry in sys.path:
        d = Path(entry or ".") / "sherpa_onnx" / "lib"
        if not d.is_dir():
            continue
        if sys.platform.startswith("win"):
            try:
                os.add_dll_directory(str(d))  # type: ignore[attr-defined]
            except (AttributeError, OSError):
                pass
        elif sys.platform.startswith("linux"):
            for name in ("libonnxruntime.so", "libsherpa-onnx-c-api.so", "libsherpa-onnx-cxx-api.so"):
                p = d / name
                if p.exists():
                    try:
                        ctypes.CDLL(str(p), mode=ctypes.RTLD_GLOBAL)
                    except OSError as exc:
                        log.debug("preload %s: %s", p, exc)


def available() -> bool:
    try:
        preload_libs()
        import sherpa_onnx  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _threads() -> int:
    return max(1, min(8, (os.cpu_count() or 4) // 2))


class SherpaEngine:
    name = "sherpa-onnx"

    def __init__(self, config) -> None:
        self.config = config
        self._rec: Any = None
        self._key: tuple | None = None
        self._lock = threading.Lock()
        self.hotwords_active = False

    def _hotwords(self, model_id: str) -> tuple[str, int]:
        if not self.config.get("hotwords_enabled", True) or model_id == "sensevoice":
            return "", 0
        d = self.config.get("dialect", "standard")
        entries = load_entries(self.config.get("dictionary", []), self.config.get("user_name", ""),
                               dialect_mod.hotwords(d) if d != "standard" else [])
        if not entries:
            return "", 0
        tokens = model_path(model_id) / "tokens.txt"
        if not tokens.exists():
            return "", 0
        path = cache_dir() / f"hotwords-{model_id}.txt"
        n = write_hotwords_file(entries, load_vocab(tokens), path)
        return (str(path), n) if n else ("", 0)

    def load(self, model_id: str | None = None) -> None:
        model_id = model_id or self.config.get("speech_model")
        key = (model_id, repr(self.config.get("dictionary", [])), self.config.get("user_name", ""),
               self.config.get("dialect"), self.config.get("hotwords_enabled", True),
               float(self.config.get("hotword_score", 1.5)), int(self.config.get("beam_size", 4)),
               self.config.get("language"))
        if self._rec is not None and self._key == key:
            return
        model = ALL_BY_ID.get(model_id)
        if model is None or model.kind != "sherpa":
            raise EngineError(f"NOT_SHERPA:{model_id}")
        if not is_downloaded(model_id):
            raise EngineError(f"MODEL_MISSING:{model_id}")
        if not available():
            raise EngineError("SHERPA_MISSING")
        import sherpa_onnx  # type: ignore

        hw_file, n = self._hotwords(model_id)
        files = {f.name: str(model_path(model_id) / f.name) for f in model.files}
        t0 = time.perf_counter()
        with self._lock:
            if model_id == "sensevoice":
                lang = self.config.get("language", "auto")
                rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=files["model.int8.onnx"], tokens=files["tokens.txt"], num_threads=_threads(),
                    language="" if lang in ("auto", "", None) else lang, use_itn=True)
                self.hotwords_active = False
            else:
                common = dict(encoder=files["encoder.int8.onnx"], decoder=files["decoder.int8.onnx"],
                              joiner=files["joiner.int8.onnx"], tokens=files["tokens.txt"],
                              num_threads=_threads(), sample_rate=16000, feature_dim=128,
                              model_type="nemo_transducer")
                rec = None
                if hw_file:
                    try:
                        rec = sherpa_onnx.OfflineRecognizer.from_transducer(
                            **common, decoding_method="modified_beam_search",
                            max_active_paths=int(self.config.get("beam_size", 4)),
                            hotwords_file=hw_file,
                            hotwords_score=float(self.config.get("hotword_score", 1.5)))
                        self.hotwords_active = True
                        log.info("Parakeet with %d hotwords (beam %s)", n, self.config.get("beam_size", 4))
                    except Exception as exc:  # noqa: BLE001
                        log.warning("Hotwords not supported by this sherpa-onnx build: %s", exc)
                        rec = None
                if rec is None:
                    rec = sherpa_onnx.OfflineRecognizer.from_transducer(**common, decoding_method="greedy_search")
                    self.hotwords_active = False
            self._rec = rec
            self._key = key
        log.info("Loaded %s in %.2fs", model_id, time.perf_counter() - t0)

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> tuple[str, str]:
        if audio is None or audio.size < sample_rate * 0.15:
            return "", ""
        self.load()
        data = resample(np.ascontiguousarray(audio, dtype=np.float32), sample_rate, 16000)
        # Short tail padding helps transducers emit the last word.
        data = np.concatenate([data, np.zeros(int(0.3 * 16000), dtype=np.float32)])
        with self._lock:
            stream = self._rec.create_stream()
            stream.accept_waveform(16000, data)
            self._rec.decode_stream(stream)
            result = stream.result
        text = (getattr(result, "text", "") or "").strip()
        lang = getattr(result, "lang", "") or self.config.get("language", "")
        return text, "" if lang == "auto" else lang.strip("<|>")

    def unload(self) -> None:
        with self._lock:
            self._rec = None
            self._key = None

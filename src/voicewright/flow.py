"""The dictation hot path without UI: audio -> text -> cleaned text.

Shared by the app, ``voicewright --transcribe`` and ``scripts/latency.py`` so
the measured path is exactly the one users run. Timings are recorded per
stage; text never goes into logs.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import numpy as np

from voicewright.audio import has_speech

log = logging.getLogger(__name__)


@dataclass
class FlowResult:
    raw: str = ""
    text: str = ""
    lang: str = ""
    engine: str = ""
    cleanup: str = ""
    guard_ok: bool | None = None
    notes: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    audio_s: float = 0.0
    error: str = ""


class DictationFlow:
    def __init__(self, config, transcriber, cleaner) -> None:
        self.config = config
        self.transcriber = transcriber
        self.cleaner = cleaner

    def process(self, audio: np.ndarray, rate: int) -> FlowResult:
        res = FlowResult(audio_s=audio.size / rate if rate else 0.0)
        t0 = time.perf_counter()
        if audio.size == 0 or not has_speech(audio, rate):
            res.error = "NO_SPEECH"
            return res
        try:
            tr = self.transcriber.transcribe(audio, rate)
        except Exception as exc:  # noqa: BLE001
            res.error = str(exc) or type(exc).__name__
            log.warning("Recognition failed: %s", res.error)
            return res
        res.timings["asr_ms"] = (time.perf_counter() - t0) * 1000
        res.raw, res.lang, res.engine = tr.text, tr.lang, f"{tr.engine}:{tr.model}"
        res.notes += tr.notes
        if not tr.text.strip():
            res.error = "EMPTY"
            return res
        t1 = time.perf_counter()
        cr = self.cleaner.process(tr.text, tr.lang)
        res.timings["cleanup_ms"] = (time.perf_counter() - t1) * 1000
        res.text, res.cleanup, res.guard_ok = cr.text, cr.method, cr.guard_ok
        res.notes += cr.notes
        res.timings["total_ms"] = (time.perf_counter() - t0) * 1000
        # Notes may contain dictionary words; only their kind is logged.
        kinds = ",".join(sorted({n.split(":")[0] for n in res.notes}))
        log.info("Dictation: %.1fs audio, asr %.0f ms, cleanup %.0f ms (%s), %d chars, notes=%s",
                 res.audio_s, res.timings["asr_ms"], res.timings["cleanup_ms"], res.cleanup,
                 len(res.text), kinds)
        return res

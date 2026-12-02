"""Hot path with fakes (issue #88): recognition -> cleanup, with timings."""
import numpy as np

from voicewright.cleanup.pipeline import Cleaner
from voicewright.engines import Transcript
from voicewright.flow import DictationFlow


class FakeASR:
    def __init__(self, text="ähm hallo welt", error=None):
        self.text, self.error = text, error

    def transcribe(self, audio, rate):
        if self.error:
            raise self.error
        return Transcript(self.text, "de", "fake", "m")


def speech(seconds=1.0, rate=16000):
    t = np.arange(int(seconds * rate)) / rate
    return (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_flow_ok(config):
    res = DictationFlow(config, FakeASR(), Cleaner(config)).process(speech(), 16000)
    assert res.text == "Hallo welt." and not res.error
    assert {"asr_ms", "cleanup_ms", "total_ms"} <= set(res.timings)


def test_silence_skips_recognition(config):
    asr = FakeASR(error=AssertionError("must not be called"))
    assert DictationFlow(config, asr, Cleaner(config)).process(np.zeros(16000, dtype=np.float32), 16000).error == "NO_SPEECH"


def test_engine_error_reported(config):
    res = DictationFlow(config, FakeASR(error=RuntimeError("MODEL_MISSING:x")), Cleaner(config)).process(speech(), 16000)
    assert res.error.startswith("MODEL_MISSING")


def test_empty_text(config):
    assert DictationFlow(config, FakeASR(text="  "), Cleaner(config)).process(speech(), 16000).error == "EMPTY"


def test_text_never_logged(config, caplog):
    caplog.set_level("INFO")
    config.set("user_name", "Geheimname")
    DictationFlow(config, FakeASR("geheimer inhalt von geheimname"), Cleaner(config)).process(speech(), 16000)
    assert "geheim" not in caplog.text.lower()

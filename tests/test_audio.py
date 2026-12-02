import numpy as np

from voicewright.audio import has_speech, trim_silence
from voicewright.engines import resample


def tone(sec, amp=0.2, rate=16000):
    t = np.arange(int(sec * rate)) / rate
    return (amp * np.sin(2 * np.pi * 300 * t)).astype(np.float32)


def test_trim_keeps_speech_and_margin():
    rng = np.random.default_rng(0)
    noise = (rng.standard_normal(16000) * 0.001).astype(np.float32)
    audio = np.concatenate([noise, tone(1.0), noise])
    out = trim_silence(audio)
    assert 16000 <= out.size < audio.size


def test_silence_detected():
    assert not has_speech(np.zeros(16000, dtype=np.float32))
    assert has_speech(tone(0.5))


def test_resample_length():
    assert resample(tone(1.0, rate=48000), 48000, 16000).size == 16000

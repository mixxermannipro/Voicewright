"""Recorder, providers, LLM backends, runtime helpers, transcriber fallback – all with fakes."""
import json
import sys
import types

import numpy as np
import pytest

from voicewright import keystore, net, providers
from voicewright.cleanup import llm


class FakeStream:
    def __init__(self, samplerate, callback, **kw):
        self.cb, self.rate = callback, samplerate

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        pass

    def feed(self, seconds, amp=0.2):
        n = int(self.rate * 0.02)
        t = np.arange(n) / self.rate
        for _ in range(int(round(seconds / 0.02))):
            self.cb((amp * np.sin(2 * np.pi * 300 * t)).astype(np.float32).reshape(-1, 1), n, None, None)


@pytest.fixture
def fake_sd(monkeypatch):
    holder: dict = {}

    def make(**kw):
        holder["s"] = FakeStream(**kw)
        return holder["s"]
    monkeypatch.setitem(sys.modules, "sounddevice",
                        types.SimpleNamespace(InputStream=make, query_devices=lambda *a, **k: []))
    return holder


def test_recorder_preroll_and_levels(config, fake_sd):
    from voicewright.audio import Recorder
    levels: list = []
    config.update({"mic_mode": "warm", "preroll_ms": 200, "trim_silence": False})
    r = Recorder(config, on_level=levels.append)
    r.warm_up()
    fake_sd["s"].feed(1.0)            # before the key press: only ~200 ms kept
    assert r.start()
    fake_sd["s"].feed(0.5)
    audio, rate = r.stop()
    assert rate == 16000 and 0.65 <= audio.size / rate <= 0.75
    assert levels and max(levels) > 0


def test_recorder_cancel(config, fake_sd):
    from voicewright.audio import Recorder
    r = Recorder(config)
    r.start()
    fake_sd["s"].feed(0.2)
    r.cancel()
    assert not r.recording


def test_list_models_fallback_without_key(monkeypatch):
    monkeypatch.setattr(keystore, "get_key", lambda p: None)
    assert providers.list_models("anthropic", "cleanup") == list(providers.PROVIDERS["anthropic"].cleanup_models)


def test_list_models_live_and_cache(monkeypatch):
    monkeypatch.setattr(keystore, "get_key", lambda p: "k")
    calls: list = []

    def fake(method, url, headers, payload=None, timeout=0):
        calls.append(url)
        return {"data": [{"id": "gpt-transcribe"}, {"id": "gpt-x"}, {"id": "dall-e"}]}
    monkeypatch.setattr(providers, "request_json", fake)
    assert "gpt-transcribe" in providers.list_models("openai", "asr", refresh=True)
    providers.list_models("openai", "asr")
    assert len(calls) == 1


def test_chosen_model(config):
    assert providers.chosen_model(config, "mistral", "asr") == "voxtral-mini-transcribe-3"
    config.set("cloud_asr_models", {"mistral": "voxtral-mini-latest"})
    assert providers.chosen_model(config, "mistral", "asr") == "voxtral-mini-latest"


@pytest.mark.parametrize("cls,reply,expected", [
    (llm.OpenAIBackend, {"choices": [{"message": {"content": "A."}}]}, "A."),
    (llm.MistralBackend, {"choices": [{"message": {"content": "B."}}]}, "B."),
    (llm.AnthropicBackend, {"content": [{"type": "thinking", "thinking": "x"}, {"type": "text", "text": "C."}]}, "C."),
    (llm.GeminiBackend, {"candidates": [{"content": {"parts": [{"text": "t", "thought": True}, {"text": "D."}]}}]}, "D."),
])
def test_backends_parse(monkeypatch, cls, reply, expected):
    sent: dict = {}

    def fake(method, url, headers, payload=None, timeout=0):
        sent.update(payload or {})
        return reply
    monkeypatch.setattr(llm, "request_json", fake)
    system, msgs = llm.build_messages("ähm test", "de", ["Manuel"], "")
    assert cls("key", "model").complete(system, msgs, 50, 5) == expected
    assert "Manuel" in json.dumps(sent, ensure_ascii=False)


def test_local_backend(monkeypatch):
    class Server:
        url = "http://<scrubbed-url-domain>"

        def ensure_started(self, wait):
            return True
    seen: dict = {}

    def fake(m, u, h, p=None, timeout=0):
        seen.update(p)
        return {"choices": [{"message": {"content": "<think></think>Ok."}}]}
    monkeypatch.setattr(llm, "request_json", fake)
    out = llm.strip_reasoning(llm.LocalBackend(Server()).complete("s", [{"role": "user", "content": "x"}], 10, 1))
    assert out == "Ok." and seen["chat_template_kwargs"] == {"enable_thinking": False}
    assert seen["messages"][-1]["content"].endswith("/no_think")


def test_local_backend_not_ready():
    class Server:
        def ensure_started(self, wait):
            return False
    with pytest.raises(net.CloudError):
        llm.LocalBackend(Server()).complete("s", [{"role": "user", "content": "x"}], 10, 1)


def test_build_messages_english_and_dialect():
    system, msgs = llm.build_messages("uh hi", "en", [], "ignored for english")
    assert "filler" in system and "ignored" not in system and msgs[-1]["content"] == "uh hi"
    system, _ = llm.build_messages("servus", "de", [], "Bairisch-Hinweis")
    assert "Bairisch-Hinweis" in system


def test_runtime_rotate_and_find(tmp_path):
    from voicewright import runtime
    log = tmp_path / "llama-server.log"
    log.write_bytes(b"x" * (runtime.LOG_MAX + 1))
    runtime._rotate(log)
    assert not log.exists() and (tmp_path / "llama-server.log.1").exists()
    exe = tmp_path / "llama-server"
    exe.write_text("#!/bin/sh\n")
    assert runtime.find_llama_server(str(exe)) == exe
    assert 1024 < runtime._free_port() < 65536


def test_runtime_missing_model(config):
    from voicewright.runtime import LlamaServer
    s = LlamaServer(config)
    assert not s.ensure_started(wait=0.1) and "fehlt" in s.error


def test_cloud_failure_falls_back_to_local(config, monkeypatch):
    from voicewright import engines
    from voicewright.engines import cloud
    config.update({"asr_provider": "openai", "speech_model": "parakeet-v3"})

    def boom(self, provider, audio, rate):
        raise net.CloudError("timeout")
    monkeypatch.setattr(cloud.CloudTranscriber, "transcribe", boom)
    t = engines.Transcriber(config)
    monkeypatch.setattr(t.sherpa, "transcribe", lambda a, r: ("lokal", "de"))
    res = t.transcribe(np.zeros(16000, dtype=np.float32))
    assert res.text == "lokal" and "openai:timeout" in res.notes


def test_cloud_failure_without_fallback_raises(config, monkeypatch):
    from voicewright import engines
    from voicewright.engines import cloud
    config.update({"asr_provider": "openai", "cloud_fallback_local": False})

    def boom(self, provider, audio, rate):
        raise net.CloudError("auth")
    monkeypatch.setattr(cloud.CloudTranscriber, "transcribe", boom)
    with pytest.raises(engines.EngineError):
        engines.Transcriber(config).transcribe(np.zeros(16000, dtype=np.float32))


def test_sherpa_missing_model_error(config):
    from voicewright.engines import EngineError
    from voicewright.engines.sherpa import SherpaEngine
    with pytest.raises(EngineError, match="MODEL_MISSING"):
        SherpaEngine(config).transcribe(np.ones(16000, dtype=np.float32) * 0.1)


def test_history_opt_in(config):
    from voicewright import history
    history.add(config, "raw", "text", {})
    assert history.load() == []
    config.set("history_enabled", True)
    history.add(config, "raw", "Text.", {"x": 1})
    assert history.load()[0]["text"] == "Text."
    history.clear()
    assert history.load() == []


def test_autostart_linux(monkeypatch, tmp_path):
    from voicewright import autostart
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert autostart.set_enabled(True) and autostart.is_enabled()
    assert "--background" in autostart._linux_file().read_text()
    assert autostart.set_enabled(False) and not autostart.is_enabled()


def test_wav_bytes_roundtrip():
    import io
    import wave
    data = net.wav_bytes(np.zeros(1600, dtype=np.float32))
    with wave.open(io.BytesIO(data)) as w:
        assert w.getframerate() == 16000 and w.getnframes() == 1600


def test_invalid_shortcut_raises_in_base_backend():
    from voicewright.hotkey import backends
    with pytest.raises(ValueError):
        backends.Backend().start("ctrl", lambda s: None, lambda s: None)

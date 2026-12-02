import urllib.request

import pytest

from voicewright import models as M
from voicewright.hardware import Hardware, llama_gpu_layers

SMALL = Hardware(4, 8, "", "", 0, False)
LARGE = Hardware(16, 64, "nvidia", "RTX", 16, True)


def test_catalog_ids_unique_and_pinned():
    ids = [m.id for m in M.ALL_MODELS]
    assert len(ids) == len(set(ids))
    for m in M.ALL_MODELS:
        if m.pinned:
            assert all(f.size > 0 and len(f.sha256) == 64 for f in m.files), m.id


def test_recommendations_small():
    recs = M.asr_recommendations(SMALL, sherpa_ok=True)
    assert recs["fast"].model_id == recs["accurate"].model_id == "parakeet-v3"


def test_recommendations_large_gpu():
    assert M.asr_recommendations(LARGE)["accurate"].model_id == "whisper-large-v3"
    assert M.cleanup_recommendations(LARGE)["accurate"].model_id == "qwen3-4b-q4"


def test_turbo_never_recommended():
    for hw in (SMALL, LARGE):
        assert all(r.model_id != "whisper-large-v3-turbo" for r in M.asr_recommendations(hw).values())


def test_without_sherpa():
    assert M.asr_recommendations(SMALL, sherpa_ok=False)["fast"].model_id == "whisper-small"
    assert M.runnable_reason(M.PARAKEET_V3, SMALL, False, True)


def test_runnable_reason_large_model_on_small_pc():
    assert M.runnable_reason(M.WHISPER_LARGE, SMALL, True, True)


def test_gpu_layers():
    assert llama_gpu_layers(SMALL, 1100) == 0
    assert llama_gpu_layers(LARGE, 1100) == 99
    assert llama_gpu_layers(LARGE, 1100, "12") == 12


def test_is_downloaded_and_marker():
    m = M.QWEN3_06
    p = M.model_path(m.id)
    p.mkdir(parents=True)
    (p / m.files[0].name).write_bytes(b"x")
    assert M.is_downloaded(m.id)
    (p / ".incomplete").write_text("x")
    assert not M.is_downloaded(m.id)


def test_tofu_pin(tmp_path, monkeypatch):
    src = tmp_path / "src.bin"
    src.write_bytes(b"hello")
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: open(src, "rb"))
    dest = tmp_path / "out" / "f.bin"
    M._download("http://<scrubbed-url-domain>", dest, 0, "", None, 0, 5, None, pin_key="k")
    assert M._load_pins()["k"] == M.sha256_file(dest)
    src.write_bytes(b"evil!")
    dest.unlink()
    with pytest.raises(RuntimeError):
        M._download("http://<scrubbed-url-domain>", dest, 0, "", None, 0, 5, None, pin_key="k")


def test_size_mismatch_rejected(tmp_path, monkeypatch):
    src = tmp_path / "src.bin"
    src.write_bytes(b"abc")
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: open(src, "rb"))
    with pytest.raises(RuntimeError):
        M._download("http://<scrubbed-url-domain>", tmp_path / "o.bin", 10, "", None, 0, 10, None)

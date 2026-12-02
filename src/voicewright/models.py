"""Model catalog, hardware-based recommendations and a verified downloader.

Pinned entries carry size and SHA-256 from upstream metadata (taken over from
Voicewright 2.0). Entries with ``pinned=False`` are new candidates whose hash
has not been pinned yet: the downloader computes the hash on first download,
stores it in ``pins.json`` and refuses any later file that differs (trust on
first use). ``scripts/pin_models.py`` fetches size, SHA-256 and the commit
from the Hugging Face API and prints entries ready to paste here.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import shutil
import tarfile
import threading
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from voicewright.paths import data_dir, models_dir

log = logging.getLogger(__name__)

HF_ENDPOINT = os.environ.get("HF_ENDPOINT", "https://<scrubbed-url-domain>").rstrip("/")
USER_AGENT = "Voicewright/3.0 (+https://<scrubbed-url-domain>/mixxermannipro/Voicewright)"


@dataclass(frozen=True)
class ModelFile:
    name: str
    size: int = 0
    sha256: str = ""


@dataclass(frozen=True)
class Model:
    id: str
    kind: str                 # sherpa | whisper | gguf
    name: str
    repo: str
    files: tuple[ModelFile, ...]
    size_mb: int
    engine: str               # sherpa-onnx | faster-whisper | llama.cpp
    tier: str                 # small | large  (minimum sensible hardware)
    speed: int                # 1 slow .. 5 fast
    accuracy: int             # 1 low .. 5 high
    languages: str = ""
    language_codes: tuple[str, ...] = field(default_factory=tuple)
    license: str = ""
    note: str = ""
    ram_mb: int = 0
    vram_mb: int = 0          # needed for GPU use, 0 = CPU is fine
    revision: str = "main"
    pinned: bool = True
    hotwords: bool = False    # supports decoder biasing (sherpa transducer)
    source: str = ""


# ---------------------------------------------------------------------------
# Speech recognition
# ---------------------------------------------------------------------------
_EU = ("de", "en", "fr", "es", "it", "pt", "nl", "pl", "cs", "sk", "hu", "ro", "bg",
       "hr", "sl", "sv", "da", "no", "fi", "et", "lv", "lt", "el", "mt", "ga")

PARAKEET_V3 = Model(
    id="parakeet-v3", kind="sherpa", name="Parakeet TDT 0.6B v3 (int8)",
    repo="csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
    files=(
        ModelFile("encoder.int8.onnx", 652282294,
                  "1afbe69c1ffdabee94755f42e4daf1d93549131a3da11356bda84fcef0f2c479"),
        ModelFile("decoder.int8.onnx", 11845274,
                  "0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5"),
        ModelFile("joiner.int8.onnx", 6355277,
                  "cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98"),
        ModelFile("tokens.txt", 93939,
                  "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
    ),
    size_mb=675, engine="sherpa-onnx", tier="small", speed=5, accuracy=4,
    languages="25 europäische Sprachen", language_codes=_EU, license="CC-BY-4.0",
    note="Schnell und genau, läuft ohne GPU, 0,6 Mrd. Parameter. Unterstützt Wörterbuch-Hotwords.",
    ram_mb=900, hotwords=True,
    source="https://<scrubbed-url-domain>/nvidia/parakeet-tdt-0.6b-v3",
)

SENSEVOICE = Model(
    id="sensevoice", kind="sherpa", name="SenseVoice Small (int8)",
    repo="csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
    files=(
        ModelFile("model.int8.onnx", 239233841,
                  "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
        ModelFile("tokens.txt", 315894,
                  "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"),
    ),
    size_mb=229, engine="sherpa-onnx", tier="small", speed=5, accuracy=3,
    languages="zh, en, ja, ko, yue", language_codes=("zh", "en", "ja", "ko", "yue"),
    license="Apache-2.0", note="Nur für Chinesisch, Japanisch, Koreanisch, Kantonesisch, Englisch.",
    ram_mb=500,
)

_TOK_SHA = "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"
_VOCAB_SHA = "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"
_VOCAB_JSON_SHA = "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"
_PREPROC = ModelFile("preprocessor_config.json", 340,
                     "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711")


def _wfiles(cfg: tuple[int, str], model: tuple[int, str], tok: tuple[int, str],
            vocab: tuple[str, int, str], preprocessor: bool = False) -> tuple[ModelFile, ...]:
    files = [ModelFile("config.json", *cfg), ModelFile("model.bin", *model),
             ModelFile("tokenizer.json", *tok), ModelFile(*vocab)]
    if preprocessor:
        files.append(_PREPROC)
    return tuple(files)


WHISPER_SMALL = Model(
    id="whisper-small", kind="whisper", name="Whisper Small", repo="Systran/faster-whisper-small",
    files=_wfiles((2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
                  (483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
                  (2203239, _TOK_SHA), ("vocabulary.txt", 459861, _VOCAB_SHA)),
    size_mb=485, engine="faster-whisper", tier="small", speed=4, accuracy=2,
    languages="99", license="MIT", note="Rückfall für Rechner, auf denen Parakeet nicht läuft.",
    ram_mb=900,
)

WHISPER_MEDIUM = Model(
    id="whisper-medium", kind="whisper", name="Whisper Medium", repo="Systran/faster-whisper-medium",
    files=_wfiles((2257, "3622a2ddc41ec0e0fd4e68c13c6830f03b90c38d89aaad184de02c8c642cf807"),
                  (1527906378, "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae"),
                  (2203239, _TOK_SHA), ("vocabulary.txt", 459861, _VOCAB_SHA)),
    size_mb=1530, engine="faster-whisper", tier="large", speed=2, accuracy=3,
    languages="99", license="MIT", note="Genauer als Small, auf CPU langsam.",
    ram_mb=2500, vram_mb=3000,
)

WHISPER_TURBO = Model(
    id="whisper-large-v3-turbo", kind="whisper", name="Whisper Large v3 Turbo",
    repo="mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    files=_wfiles((2263, "b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e"),
                  (1617884929, "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"),
                  (2710337, "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd"),
                  ("vocabulary.json", 1068114, _VOCAB_JSON_SHA), preprocessor=True),
    size_mb=1620, engine="faster-whisper", tier="large", speed=3, accuracy=3,
    languages="99", license="MIT",
    note="Schnell mit GPU. Für Deutsch laut Quellen schwächer als Large v3, daher keine Empfehlung.",
    ram_mb=3000, vram_mb=4000,
)

WHISPER_LARGE = Model(
    id="whisper-large-v3", kind="whisper", name="Whisper Large v3", repo="Systran/faster-whisper-large-v3",
    files=_wfiles((2394, "a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9"),
                  (3087284237, "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"),
                  (2480617, "6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca"),
                  ("vocabulary.json", 1068114, _VOCAB_JSON_SHA), preprocessor=True),
    size_mb=3090, engine="faster-whisper", tier="large", speed=1, accuracy=5,
    languages="99", license="MIT", note="Sehr genau, braucht eine NVIDIA-GPU (ca. 10 GB).",
    ram_mb=5000, vram_mb=10000,
)

WHISPER_TINY = Model(
    id="whisper-tiny", kind="whisper", name="Whisper Tiny (nur Tests)", repo="Systran/faster-whisper-tiny",
    files=_wfiles((2249, "a73a28cdfe1c43ccc7202fa333d1f89c202477271407ae9a7f19afa52039cac8"),
                  (75538270, "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1"),
                  (2203239, _TOK_SHA), ("vocabulary.txt", 459861, _VOCAB_SHA)),
    size_mb=75, engine="faster-whisper", tier="small", speed=5, accuracy=1,
    languages="99", license="MIT", note="Nur für Rauchtests in CI.", ram_mb=300,
)

ASR_CATALOG: list[Model] = [PARAKEET_V3, WHISPER_LARGE, WHISPER_MEDIUM, WHISPER_TURBO,
                            WHISPER_SMALL, SENSEVOICE, WHISPER_TINY]

# ---------------------------------------------------------------------------
# Local cleanup models (GGUF for llama.cpp)
# ---------------------------------------------------------------------------
QWEN3_06 = Model(
    id="qwen3-0.6b-q4", kind="gguf", name="Qwen3 0.6B (Q4_K_M)", repo="unsloth/Qwen3-0.6B-GGUF",
    files=(ModelFile("Qwen3-0.6B-Q4_K_M.gguf", 396705472,
                     "ac2d97712095a558e31573f62f466a3f9d93990898b0ec79d7c974c1780d524a"),),
    size_mb=397, engine="llama.cpp", tier="small", speed=5, accuracy=2, languages="multilingual",
    license="Apache-2.0", note="Sehr schnell, aber ändert öfter Wörter. Nur mit Schutzprüfung.",
    ram_mb=900,
)
QWEN3_17 = Model(
    id="qwen3-1.7b-q4", kind="gguf", name="Qwen3 1.7B (Q4_K_M)", repo="unsloth/Qwen3-1.7B-GGUF",
    files=(ModelFile("Qwen3-1.7B-Q4_K_M.gguf", 1107409472,
                     "b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897"),),
    size_mb=1107, engine="llama.cpp", tier="small", speed=4, accuracy=3, languages="multilingual",
    license="Apache-2.0", note="Guter Mittelweg für normale CPUs.", ram_mb=2200,
)
QWEN3_4 = Model(
    id="qwen3-4b-q4", kind="gguf", name="Qwen3 4B (Q4_K_M)", repo="unsloth/Qwen3-4B-GGUF",
    files=(ModelFile("Qwen3-4B-Q4_K_M.gguf"),),
    size_mb=2500, engine="llama.cpp", tier="large", speed=3, accuracy=4, languages="multilingual",
    license="Apache-2.0", note="Für starke Rechner oder GPU. Prüfsumme noch nicht gepinnt.",
    ram_mb=4500, vram_mb=4000, pinned=False,
)
CLEANUP_CATALOG: list[Model] = [QWEN3_17, QWEN3_06, QWEN3_4]

ALL_MODELS = ASR_CATALOG + CLEANUP_CATALOG
ALL_BY_ID = {m.id: m for m in ALL_MODELS}


# ---------------------------------------------------------------------------
# Recommendations
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Recommendation:
    model_id: str
    slot: str          # "fast" | "accurate"
    reason: str


def asr_recommendations(hw, sherpa_ok: bool = True) -> dict[str, Recommendation]:
    """Return the recommended ASR model per slot for this machine.

    The order follows the research summary in docs/models.md. Replace it with
    measured values once ``scripts/bench_asr.py`` has run on real hardware.
    """
    fast = "parakeet-v3" if sherpa_ok else "whisper-small"
    recs = {"fast": Recommendation(fast, "fast",
                                   "Schnell, 0,6 Mrd. Parameter, läuft ohne GPU" if sherpa_ok
                                   else "Parakeet-Laufzeit fehlt, Whisper Small als Rückfall")}
    if hw.cuda and hw.vram_gb >= 10:
        recs["accurate"] = Recommendation("whisper-large-v3", "accurate",
                                          "Höchste lokale Genauigkeit, Ihre NVIDIA-GPU reicht aus")
    else:
        recs["accurate"] = Recommendation(fast, "accurate",
                                          "Auf dieser Hardware ist Parakeet auch das genaueste "
                                          "schnelle Modell")
    return recs


def cleanup_recommendations(hw) -> dict[str, Recommendation]:
    recs = {"fast": Recommendation("qwen3-1.7b-q4", "fast", "Guter Kompromiss für normale CPUs")}
    if hw.tier == "large":
        recs["accurate"] = Recommendation("qwen3-4b-q4", "accurate",
                                          "Ändert seltener Inhalte, Ihre Hardware ist stark genug")
    else:
        recs["accurate"] = Recommendation("qwen3-1.7b-q4", "accurate", "Größere Modelle wären hier zu langsam")
    return recs


def runnable_reason(model: Model, hw, sherpa_ok: bool, whisper_ok: bool) -> str:
    """Empty string if the model can run, otherwise a short reason (German)."""
    if model.engine == "sherpa-onnx" and not sherpa_ok:
        return "sherpa-onnx fehlt"
    if model.engine == "faster-whisper" and not whisper_ok:
        return "faster-whisper fehlt"
    if model.vram_mb and model.vram_mb > 6000 and not hw.cuda and hw.ram_gb * 1024 < model.ram_mb * 2:
        return "zu wenig Speicher ohne NVIDIA-GPU"
    if model.ram_mb and hw.ram_gb * 1024 < model.ram_mb:
        return "zu wenig Arbeitsspeicher"
    return ""


# ---------------------------------------------------------------------------
# llama.cpp runtime (CPU build, used only if no llama-server is installed)
# ---------------------------------------------------------------------------
LLAMA_VERSION = "b12728"
LLAMA_RELEASE = f"https://<scrubbed-url-domain>/ggml-org/llama.cpp/releases/download/%7BLLAMA_VERSION}"
LLAMA_ASSETS: dict[str, tuple[str, int, str]] = {
    "linux-x86_64": ("llama-b12728-bin-ubuntu-x64.tar.gz", 23392294,
                     "7c8d787ff15384423d6742a42fad8e7e453d61b94a9c4cd85296e800d538b178"),
    "darwin-arm64": ("llama-b12728-bin-macos-arm64.tar.gz", 16834886,
                     "001140842db7fa5253e57f891c14db5377937faf07d955a2646b471df0e7d9bd"),
    "darwin-x86_64": ("llama-b12728-bin-macos-x64.tar.gz", 12557446,
                      "817b0faa91432ff32ccd6895a7b11a19f0d6ee57d3800c75e93c7d78265c1a9d"),
    "win32-x86_64": ("llama-b12728-bin-win-cpu-x64.zip", 25230941,
                     "a8ace09d44bb10e2617268c55c3f2db0e0adeedd9c1ba722969920665a3ae698"),
    "win32-arm64": ("llama-b12728-bin-win-cpu-arm64.zip", 13299036,
                    "c4babfa1a8ba38b7a86f3719c7254cf15b918eca81179b1a0c76a23779d3985a"),
}


def runtime_key() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    machine = {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
    prefix = {"windows": "win32"}.get(system, system)
    return f"{prefix}-{machine}"


def llama_runtime_dir() -> Path:
    return data_dir() / "runtime" / f"llama-{LLAMA_VERSION}"


# ---------------------------------------------------------------------------
# Paths and state
# ---------------------------------------------------------------------------
def model_path(model_id: str) -> Path:
    return models_dir() / model_id.replace("/", "--")


def _required(model: Model) -> tuple[str, ...]:
    if model.kind == "whisper":
        return ("model.bin", "config.json")
    return tuple(f.name for f in model.files)


def is_downloaded(model_id: str) -> bool:
    model = ALL_BY_ID.get(model_id)
    if model is None:
        return False
    p = model_path(model_id)
    if (p / ".incomplete").exists():
        return False
    return all((p / n).is_file() and (p / n).stat().st_size > 0 for n in _required(model))


def delete_model(model_id: str) -> None:
    shutil.rmtree(model_path(model_id), ignore_errors=True)


def _pins_file() -> Path:
    return data_dir() / "pins.json"


def _load_pins() -> dict[str, str]:
    try:
        return json.loads(_pins_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_pin(key: str, sha: str) -> None:
    pins = _load_pins()
    pins[key] = sha
    _pins_file().write_text(json.dumps(pins, indent=2), encoding="utf-8")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class DownloadCancelled(Exception):
    pass


def _request(url: str, headers: dict | None = None) -> urllib.request.Request:
    h = {"User-Agent": USER_AGENT}
    token = os.environ.get("HF_TOKEN")
    if token and "huggingface.co" in url:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    return urllib.request.Request(url, headers=h)


ProgressFn = Callable[[int, int, str], None]


def _download(url: str, dest: Path, size: int, sha: str, progress: ProgressFn | None,
              done_before: int, total: int, cancel: threading.Event | None,
              pin_key: str = "") -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    expected = sha or (_load_pins().get(pin_key, "") if pin_key else "")
    if dest.exists() and (not size or dest.stat().st_size == size):
        if not expected or sha256_file(dest) == expected:
            return dest.stat().st_size
    part = dest.with_name(dest.name + ".part")
    existing = part.stat().st_size if part.exists() else 0
    if size and existing >= size:
        existing = 0
    headers = {"Range": f"bytes={existing}-"} if existing else {}
    try:
        resp = urllib.request.urlopen(_request(url, headers), timeout=60)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and part.exists():
            resp = None
        else:
            raise
    if resp is not None:
        with resp as r:
            resumed = existing and getattr(r, "status", 200) == 206
            written = existing if resumed else 0
            with open(part, "ab" if resumed else "wb") as fh:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise DownloadCancelled()
                    chunk = r.read(1 << 18)
                    if not chunk:
                        break
                    fh.write(chunk)
                    written += len(chunk)
                    if progress:
                        progress(done_before + written, total, dest.name)
    actual = sha256_file(part)
    if size and part.stat().st_size != size:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"Größe stimmt nicht: {dest.name}")
    if expected and actual != expected:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"Prüfsumme stimmt nicht: {dest.name}")
    if not expected and pin_key:
        log.warning("No pinned hash for %s; recording %s (trust on first use)", pin_key, actual)
        _save_pin(pin_key, actual)
    part.replace(dest)
    return dest.stat().st_size


def download_model(model_id: str, progress: ProgressFn | None = None,
                   cancel: threading.Event | None = None) -> Path:
    model = ALL_BY_ID.get(model_id)
    if model is None:
        raise ValueError(f"Unbekanntes Modell: {model_id}")
    target = model_path(model_id)
    target.mkdir(parents=True, exist_ok=True)
    marker = target / ".incomplete"
    marker.write_text(model_id, encoding="utf-8")
    total = sum(f.size for f in model.files) or model.size_mb * 1024 * 1024
    done = 0
    for f in model.files:
        url = f"{HF_ENDPOINT}/{model.repo}/resolve/{model.revision}/{f.name}"
        log.info("Downloading %s", url)
        done += _download(url, target / f.name, f.size, f.sha256, progress, done, total, cancel,
                          pin_key="" if f.sha256 else f"{model.repo}@{model.revision}/{f.name}")
    marker.unlink(missing_ok=True)
    return target


def download_llama_runtime(progress: ProgressFn | None = None,
                           cancel: threading.Event | None = None) -> Path:
    asset = LLAMA_ASSETS.get(runtime_key())
    if asset is None:
        raise RuntimeError(f"Kein llama.cpp-Paket für {runtime_key()}")
    name, size, sha = asset
    target = llama_runtime_dir()
    target.mkdir(parents=True, exist_ok=True)
    archive = target / name
    _download(f"{LLAMA_RELEASE}/{name}", archive, size, sha, progress, 0, size, cancel)
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(target)
    else:
        with tarfile.open(archive) as tf:
            if hasattr(tarfile, "data_filter"):
                tf.extractall(target, filter="data")
            else:
                tf.extractall(target)
    archive.unlink(missing_ok=True)
    return target

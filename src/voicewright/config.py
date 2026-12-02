"""Settings stored as JSON. Every key here is read somewhere in the code
(``tests/test_config.py`` checks this).

Writes are atomic (temp file + rename) and thread-safe. API keys never go
into this file; they live in the system keyring (see ``keystore.py``).
"""
from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from voicewright.paths import config_dir

log = logging.getLogger(__name__)

SCHEMA_VERSION = 3

DIALECTS = ("standard", "bairisch", "oesterreichisch", "schweizerdeutsch",
            "schwaebisch", "fraenkisch")
HOTKEY_MODES = ("hold", "toggle", "hybrid")
ASR_PROVIDERS = ("local", "openai", "mistral", "gemini", "deepgram")
CLEANUP_PROVIDERS = ("off", "rules", "local", "openai", "anthropic", "gemini", "mistral")
INJECT_METHODS = ("auto", "type", "paste")

DEFAULTS: dict[str, Any] = {
    "version": SCHEMA_VERSION,
    "onboarding_done": False,
    # Who is speaking. The name goes into the dictionary automatically.
    "user_name": "",
    # Recognition
    "language": "de",               # "auto" or ISO code
    "dialect": "standard",
    "asr_provider": "local",
    "speech_model": "parakeet-v3",
    "cloud_asr_models": {},          # provider -> model id (empty = default)
    "hotwords_enabled": True,
    "hotword_score": 1.5,
    "beam_size": 4,
    "whisper_device": "auto",
    # Cleanup
    "cleanup_provider": "rules",
    "cleanup_model": "qwen3-1.7b-q4",
    "cloud_cleanup_models": {},
    "guard_enabled": True,
    "cleanup_fallback_rules": True,
    "spoken_punctuation": False,
    "smart_format": True,           # e-mail addresses like "max at example punkt de"
    "cloud_fallback_local": True,
    "cloud_consent": {},             # provider -> True after the one-time notice
    # Dictionary: list of {"word": str, "sounds_like": [str], "weight": float}
    "dictionary": [],
    # Hotkey
    "hotkey": "ctrl+shift+space",
    "hotkey_mode": "hybrid",
    "hybrid_tap_ms": 300,
    # Audio
    "mic_device": None,
    "mic_mode": "warm",             # warm = stream stays open with a pre-roll ring buffer
    "preroll_ms": 300,
    "trim_silence": True,
    "max_record_seconds": 300,
    # Inserting text
    "inject_method": "auto",
    "type_max_chars": 300,
    "terminal_paste_shift": True,
    "restore_clipboard": True,
    "clipboard_restore_delay_ms": 300,
    "append_space": True,
    "portal_restore_token": "",
    "allow_ydotool": False,
    # Feedback
    "pill_enabled": True,
    # Privacy / misc
    "history_enabled": False,
    "history_max": 200,
    "autostart": False,
    "preload_models": True,
    "gpu_layers": "auto",
    "llama_server_path": "",
    "log_level": "INFO",
}


class Config:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "config.json")
        self._lock = threading.RLock()
        self._data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self._listeners: list[Callable[[str, Any], None]] = []
        self.load()

    # -- persistence -------------------------------------------------------
    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                backup = self.path.with_suffix(".broken.json")
                log.error("Config unreadable (%s); keeping defaults, backup at %s", exc, backup)
                try:
                    self.path.replace(backup)
                except OSError:
                    pass
                return
            if isinstance(raw, dict):
                self._data.update(_migrate(raw))
            self._validate()

    def save(self) -> None:
        with self._lock:
            data = json.dumps(self._data, indent=2, ensure_ascii=False, sort_keys=True)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".config-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(data)
                os.replace(tmp, self.path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise

    def _validate(self) -> None:
        d = self._data
        if d.get("dialect") not in DIALECTS:
            d["dialect"] = "standard"
        if d.get("hotkey_mode") not in HOTKEY_MODES:
            d["hotkey_mode"] = "hybrid"
        if d.get("asr_provider") not in ASR_PROVIDERS:
            d["asr_provider"] = "local"
        if d.get("cleanup_provider") not in CLEANUP_PROVIDERS:
            d["cleanup_provider"] = "rules"
        if d.get("inject_method") not in INJECT_METHODS:
            d["inject_method"] = "auto"
        if not isinstance(d.get("dictionary"), list):
            d["dictionary"] = []
        d["version"] = SCHEMA_VERSION

    # -- access ------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if key in self._data:
                return copy.deepcopy(self._data[key])
            return copy.deepcopy(DEFAULTS.get(key, default))

    def set(self, key: str, value: Any, save: bool = True) -> None:
        with self._lock:
            if self._data.get(key) == value:
                return
            self._data[key] = copy.deepcopy(value)
            if save:
                self.save()
        for cb in list(self._listeners):
            try:
                cb(key, value)
            except Exception:  # noqa: BLE001
                log.exception("Config listener failed for %s", key)

    def update(self, values: dict[str, Any]) -> None:
        for k, v in values.items():
            self.set(k, v, save=False)
        self.save()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def on_change(self, cb: Callable[[str, Any], None]) -> None:
        self._listeners.append(cb)


def _migrate(raw: dict[str, Any]) -> dict[str, Any]:
    """Accept configs from Voicewright 2.x and keep what still makes sense."""
    out = dict(raw)
    version = int(raw.get("version", 1) or 1)
    if version < 3:
        # 2.x stored the dictionary as a list of strings.
        words = raw.get("custom_dictionary") or []
        if words and not raw.get("dictionary"):
            out["dictionary"] = [{"word": w, "sounds_like": [], "weight": 1.5}
                                 for w in words if isinstance(w, str) and w.strip()]
        # 2.x defaulted spoken punctuation to on, which damaged German text.
        out["spoken_punctuation"] = False
        if raw.get("hotkey_mode") == "tap":
            out["hotkey_mode"] = "toggle"
        for old in ("custom_dictionary", "wayland_inject", "initial_prompt"):
            out.pop(old, None)
    return out

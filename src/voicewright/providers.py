"""Cloud providers: defaults, notes and live model lists.

Default model IDs were checked against the vendor documentation on
2 December 2026 where listed in ``verified`` (sources in docs/cloud.md). The
settings dropdown loads the live list from the provider with the user's key
and caches it for 24 hours; the defaults below are only the fallback.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field

from voicewright import keystore
from voicewright.net import CloudError, request_json
from voicewright.paths import cache_dir

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    asr_models: tuple[str, ...] = ()
    cleanup_models: tuple[str, ...] = ()
    asr_note: str = ""
    cleanup_note: str = ""
    sends: str = ""
    console: str = ""
    verified: tuple[str, ...] = field(default_factory=tuple)


PROVIDERS: dict[str, Provider] = {
    "openai": Provider(
        "openai", "OpenAI",
        asr_models=("gpt-transcribe", "gpt-4o-mini-transcribe"),
        cleanup_models=("gpt-5-mini", "gpt-5-nano"),
        asr_note="gpt-transcribe ist laut OpenAI die Empfehlung. gpt-4o-*-transcribe "
                 "und whisper-1 werden am 26.02.2027 abgeschaltet.",
        cleanup_note="Modellname der Bereinigung bitte über 'Liste laden' prüfen.",
        sends="Audio (Erkennung) bzw. Text (Bereinigung) an api.openai.com",
        console="https://<scrubbed-url-domain>/api-keys",
        verified=("gpt-transcribe",)),
    "mistral": Provider(
        "mistral", "Mistral (Voxtral)",
        asr_models=("voxtral-mini-transcribe-3", "voxtral-mini-latest"),
        cleanup_models=("mistral-small-latest", "mistral-medium-3-5"),
        asr_note="Voxtral Transcribe 3 Mini, ca. 0,003 USD pro Minute laut Mistral. "
                 "Unterstützt Kontext-Wörter (context_bias). EU-Anbieter.",
        sends="Audio bzw. Text an api.mistral.ai",
        console="https://<scrubbed-url-domain>/api-keys",
        verified=("voxtral-mini-transcribe-3", "voxtral-mini-latest")),
    "gemini": Provider(
        "gemini", "Google Gemini",
        asr_models=("gemini-3.5-flash-lite",),
        cleanup_models=("gemini-3.5-flash-lite", "gemini-4-hydrogen"),
        asr_note="Erkennung über ein allgemeines Gemini-Modell mit Audio-Eingabe.",
        cleanup_note="Flash-Lite ist das schnellste und günstigste Modell.",
        sends="Audio bzw. Text an generativelanguage.googleapis.com",
        console="https://<scrubbed-url-domain>/apikey",
        verified=("gemini-3.5-flash-lite", "gemini-4-hydrogen")),
    "anthropic": Provider(
        "anthropic", "Anthropic Claude",
        cleanup_models=("claude-haiku-5-5", "claude-sonnet-5-5"),
        cleanup_note="Haiku 5.5 ist das schnellste Claude-Modell. Nur Bereinigung, keine Erkennung.",
        sends="Text an api.anthropic.com",
        console="https://<scrubbed-url-domain>/settings/keys",
        verified=("claude-haiku-5-5", "claude-sonnet-5-5")),
    "deepgram": Provider(
        "deepgram", "Deepgram",
        asr_models=("nova-3",),
        asr_note="Schnelle Erkennung mit Schlüsselwörtern (keyterm). Modellname nicht gegen die "
                 "aktuelle Doku geprüft.",
        sends="Audio an api.deepgram.com",
        console="https://<scrubbed-url-domain>"),
}

ASR_CLOUD = [p for p in PROVIDERS.values() if p.asr_models]
CLEANUP_CLOUD = [p for p in PROVIDERS.values() if p.cleanup_models]


def default_model(provider: str, kind: str) -> str:
    p = PROVIDERS[provider]
    models = p.asr_models if kind == "asr" else p.cleanup_models
    return models[0] if models else ""


def chosen_model(config, provider: str, kind: str) -> str:
    key = "cloud_asr_models" if kind == "asr" else "cloud_cleanup_models"
    return (config.get(key) or {}).get(provider) or default_model(provider, kind)


_CACHE_TTL = 24 * 3600


def _cache_path():
    return cache_dir() / "cloud_models.json"


def list_models(provider: str, kind: str, refresh: bool = False) -> list[str]:
    """Live model list (needs a key), cached; falls back to the defaults."""
    p = PROVIDERS[provider]
    fallback = list(p.asr_models if kind == "asr" else p.cleanup_models)
    cache: dict = {}
    try:
        cache = json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    entry = cache.get(f"{provider}:{kind}")
    if entry and not refresh and time.time() - entry.get("t", 0) < _CACHE_TTL:
        return entry["models"] or fallback
    key = keystore.get_key(provider)
    if not key:
        return fallback
    try:
        models = _fetch(provider, kind, key)
    except CloudError as exc:
        log.info("Model list for %s failed: %s", provider, exc.kind)
        return fallback
    models = sorted(set(models) | set(fallback))
    cache[f"{provider}:{kind}"] = {"t": time.time(), "models": models}
    try:
        _cache_path().write_text(json.dumps(cache), encoding="utf-8")
    except OSError:
        pass
    return models


def _fetch(provider: str, kind: str, key: str) -> list[str]:
    if provider == "openai":
        data = request_json("GET", "https://<scrubbed-url-domain>/v1/models", {"Authorization": f"Bearer {key}"}, timeout=10)
        ids = [m.get("id", "") for m in data.get("data", [])]
        return [i for i in ids if ("transcribe" in i) == (kind == "asr") and i.startswith("gpt")]
    if provider == "mistral":
        data = request_json("GET", "https://<scrubbed-url-domain>/v1/models", {"Authorization": f"Bearer {key}"}, timeout=10)
        ids = [m.get("id", "") for m in data.get("data", [])]
        return [i for i in ids if ("voxtral" in i) == (kind == "asr")]
    if provider == "gemini":
        data = request_json("GET", "https://<scrubbed-url-domain>/v1beta/models?pageSize=200",
                            {"x-goog-api-key": key}, timeout=10)
        out = [m.get("name", "").removeprefix("models/") for m in data.get("models", [])
               if "generateContent" in m.get("supportedGenerationMethods", [])]
        return [i for i in out if "gemini" in i and "tts" not in i and "image" not in i]
    if provider == "anthropic":
        data = request_json("GET", "https://<scrubbed-url-domain>/v1/models",
                            {"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=10)
        return [m.get("id", "") for m in data.get("data", [])]
    return []

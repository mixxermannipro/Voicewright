"""Cloud speech recognition with the user's own API key.

Providers: OpenAI (gpt-transcribe), Mistral (Voxtral Transcribe 3), Google
Gemini (audio input), Deepgram. Dictionary words are sent as vocabulary hints
where the API accepts them. If a provider rejects the hint field (HTTP 400),
the request is repeated once without it.

Nothing is sent before the user confirmed the one-time notice for that
provider (``cloud_consent``).
"""
from __future__ import annotations

import base64
import urllib.parse

import numpy as np

from voicewright import dialect as dialect_mod
from voicewright import keystore
from voicewright.dictionary import load_entries
from voicewright.net import CloudError, post_bytes, post_multipart, request_json, wav_bytes
from voicewright.providers import chosen_model


class CloudTranscriber:
    def __init__(self, config) -> None:
        self.config = config

    def _words(self) -> list[str]:
        d = self.config.get("dialect", "standard")
        entries = load_entries(self.config.get("dictionary", []), self.config.get("user_name", ""),
                               dialect_mod.hotwords(d) if d != "standard" else [])
        return [e.word for e in entries][:50]

    def _lang(self) -> str:
        lang = self.config.get("language", "auto")
        return "" if lang in ("auto", "", None) else lang

    def transcribe(self, provider: str, audio: np.ndarray, sample_rate: int = 16000,
                   timeout: float = 20.0) -> tuple[str, str, str]:
        if not self.config.get("cloud_consent", {}).get(provider):
            raise CloudError("auth", "no consent")
        key = keystore.get_key(provider)
        if not key:
            raise CloudError("auth", "no key")
        model = chosen_model(self.config, provider, "asr")
        fn = getattr(self, f"_{provider}", None)
        if fn is None:
            raise CloudError("other", f"unknown provider {provider}")
        text, lang = fn(key, model, wav_bytes(audio, sample_rate), timeout)
        return text.strip(), lang or self._lang(), model

    def _multipart_with_hints(self, url: str, headers: dict, base: list, hints: list, wav: bytes,
                              timeout: float) -> dict:
        try:
            return post_multipart(url, headers, base + hints, "file", "audio.wav", wav, "audio/wav", timeout)
        except CloudError as exc:
            if exc.kind != "bad_request" or not hints:
                raise
            return post_multipart(url, headers, base, "file", "audio.wav", wav, "audio/wav", timeout)

    def _openai(self, key: str, model: str, wav: bytes, timeout: float) -> tuple[str, str]:
        words = self._words()
        base = [("model", model), ("response_format", "json")]
        if self._lang():
            base.append(("language", self._lang()))
        hints = [("prompt", "Vokabular: " + ", ".join(words))] if words else []
        hints += [("keywords[]", w) for w in words]
        data = self._multipart_with_hints("https://<scrubbed-url-domain>/v1/audio/transcriptions",
                                          {"Authorization": f"Bearer {key}"}, base, hints, wav, timeout)
        return data.get("text", ""), data.get("language", "")

    def _mistral(self, key: str, model: str, wav: bytes, timeout: float) -> tuple[str, str]:
        base = [("model", model)]
        if self._lang():
            base.append(("language", self._lang()))
        hints = [("context_bias", w) for w in self._words()]
        data = self._multipart_with_hints("https://<scrubbed-url-domain>/v1/audio/transcriptions",
                                          {"Authorization": f"Bearer {key}"}, base, hints, wav, timeout)
        return data.get("text", ""), data.get("language") or ""

    def _gemini(self, key: str, model: str, wav: bytes, timeout: float) -> tuple[str, str]:
        words = self._words()
        lang = self._lang() or "der gesprochenen Sprache"
        prompt = (f"Transkribiere die Aufnahme wortgetreu in {lang}. Gib nur den Text aus, "
                  "ohne Kommentar, ohne Zeitstempel.")
        if words:
            prompt += " Diese Wörter können vorkommen: " + ", ".join(words)
        payload = {"contents": [{"role": "user", "parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav).decode()}}]}],
            "generationConfig": {"temperature": 0}}
        url = f"https://<scrubbed-url-domain>/v1beta/models/%7Bmodel%7D:generateContent"
        data = request_json("POST", url, {"x-goog-api-key": key}, payload, timeout)
        parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought")), ""

    def _deepgram(self, key: str, model: str, wav: bytes, timeout: float) -> tuple[str, str]:
        params = [("model", model), ("smart_format", "true"), ("punctuate", "true")]
        params.append(("language", self._lang()) if self._lang() else ("detect_language", "true"))
        params += [("keyterm", w) for w in self._words()]
        url = "https://<scrubbed-url-domain>/v1/listen?" + urllib.parse.urlencode(params)
        data = post_bytes(url, {"Authorization": f"Token {key}", "Content-Type": "audio/wav"}, wav, timeout)
        ch = data.get("results", {}).get("channels", [{}])[0]
        alt = (ch.get("alternatives") or [{}])[0]
        return alt.get("transcript", ""), ch.get("detected_language", "")


def test_key(provider: str, key: str) -> tuple[bool, str]:
    """Minimal call that proves the key works. Returns (ok, message in German)."""
    try:
        if provider == "openai":
            request_json("GET", "https://<scrubbed-url-domain>/v1/models", {"Authorization": f"Bearer {key}"}, timeout=10)
        elif provider == "mistral":
            request_json("GET", "https://<scrubbed-url-domain>/v1/models", {"Authorization": f"Bearer {key}"}, timeout=10)
        elif provider == "gemini":
            request_json("GET", "https://<scrubbed-url-domain>/v1beta/models?pageSize=1",
                         {"x-goog-api-key": key}, timeout=10)
        elif provider == "anthropic":
            request_json("GET", "https://<scrubbed-url-domain>/v1/models",
                         {"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=10)
        elif provider == "deepgram":
            request_json("GET", "https://<scrubbed-url-domain>/v1/projects", {"Authorization": f"Token {key}"}, timeout=10)
        else:
            return False, "Unbekannter Anbieter"
    except CloudError as exc:
        return False, {"auth": "Schlüssel ungültig oder ohne Berechtigung",
                       "rate": "Limit erreicht, später erneut testen",
                       "timeout": "Zeitüberschreitung", "offline": "Keine Verbindung"}.get(exc.kind, f"Fehler ({exc.kind})")
    return True, "Schlüssel funktioniert"

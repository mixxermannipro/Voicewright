"""AI cleanup backends (local llama.cpp server and cloud providers).

All backends receive the same short prompt. The answer is checked by the
guard afterwards, so a backend never has the last word.
"""
from __future__ import annotations

import re
from typing import Any, Protocol

from voicewright.net import CloudError, request_json

_SYSTEM_DE = (
    "Du bereinigst diktierten Text. Regeln:\n"
    "1. Entferne nur Füllwörter wie ähm, äh und Stotter-Wiederholungen.\n"
    "2. Setze Satzzeichen und Großschreibung richtig.\n"
    "3. Wenn sich der Sprecher ausdrücklich korrigiert (\"nein ich meine\"), behalte nur die Korrektur.\n"
    "4. Ersetze, ergänze oder entferne sonst KEIN Wort. Behalte die Wortreihenfolge.\n"
    "5. Namen, Fachwörter, Zahlen, E-Mail-Adressen und Links bleiben exakt so.\n"
    "6. Antworte nur mit dem bereinigten Text, ohne Erklärung, ohne Anführungszeichen."
)
_SYSTEM_EN = (
    "You clean up dictated text. Rules:\n"
    "1. Remove only filler words such as um, uh and stutter repeats.\n"
    "2. Fix punctuation and capitalisation.\n"
    "3. If the speaker explicitly corrects themselves (\"I mean\"), keep only the correction.\n"
    "4. Do NOT replace, add or remove any other word. Keep the word order.\n"
    "5. Names, technical terms, numbers, e-mail addresses and links stay exactly as they are.\n"
    "6. Reply with the cleaned text only, no explanation, no quotes."
)
_EXAMPLES = {
    "de": [("ähm also ich ich glaube das passt so", "Also, ich glaube, das passt so."),
           ("treffen am montag nein ich meine am dienstag", "Treffen am Dienstag.")],
    "en": [("uh so I I think we should um go", "So I think we should go."),
           ("call me at five no wait at six", "Call me at six.")],
}


def build_messages(text: str, lang: str, names: list[str], dialect_hint: str = "") -> tuple[str, list[dict]]:
    de = not lang.startswith("en")
    system = _SYSTEM_DE if de else _SYSTEM_EN
    if names:
        label = "Wörter, die exakt so geschrieben werden" if de else "Words spelled exactly like this"
        system += f"\n{label}: " + ", ".join(names[:40])
    if dialect_hint and de:
        system += "\n" + dialect_hint
    msgs: list[dict] = []
    for raw, clean in _EXAMPLES["de" if de else "en"]:
        msgs.append({"role": "user", "content": raw})
        msgs.append({"role": "assistant", "content": clean})
    msgs.append({"role": "user", "content": text})
    return system, msgs


_THINK = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)


def strip_reasoning(text: str) -> str:
    """Remove <think> blocks; an unclosed block means the answer is unusable."""
    out = _THINK.sub("", text or "")
    if re.search(r"<think>", out, re.IGNORECASE):
        return ""
    out = out.strip()
    if len(out) >= 2 and out[0] == out[-1] and out[0] in "\"'“”„":
        out = out[1:-1].strip()
    return out


def max_tokens_for(text: str) -> int:
    return min(1024, int(len(text.split()) * 2.5) + 48)


class Backend(Protocol):
    def complete(self, system: str, messages: list[dict], max_tokens: int, timeout: float) -> str: ...


class OpenAIBackend:
    url = "https://<scrubbed-url-domain>/v1/chat/completions"

    def __init__(self, key: str, model: str) -> None:
        self.key, self.model = key, model

    def complete(self, system: str, messages: list[dict], max_tokens: int, timeout: float) -> str:
        payload = {"model": self.model, "messages": [{"role": "system", "content": system}] + messages,
                   "max_completion_tokens": max_tokens}
        data = request_json("POST", self.url, {"Authorization": f"Bearer {self.key}"}, payload, timeout)
        return data["choices"][0]["message"].get("content") or ""


class MistralBackend(OpenAIBackend):
    url = "https://<scrubbed-url-domain>/v1/chat/completions"

    def complete(self, system: str, messages: list[dict], max_tokens: int, timeout: float) -> str:
        payload = {"model": self.model, "messages": [{"role": "system", "content": system}] + messages,
                   "max_tokens": max_tokens, "temperature": 0}
        data = request_json("POST", self.url, {"Authorization": f"Bearer {self.key}"}, payload, timeout)
        return data["choices"][0]["message"].get("content") or ""


class AnthropicBackend:
    def __init__(self, key: str, model: str) -> None:
        self.key, self.model = key, model

    def complete(self, system: str, messages: list[dict], max_tokens: int, timeout: float) -> str:
        payload = {"model": self.model, "system": system, "messages": messages,
                   "max_tokens": max_tokens + 512}
        data = request_json("POST", "https://<scrubbed-url-domain>/v1/messages",
                            {"x-api-key": self.key, "anthropic-version": "2023-06-01"}, payload, timeout)
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


class GeminiBackend:
    def __init__(self, key: str, model: str) -> None:
        self.key, self.model = key, model

    def complete(self, system: str, messages: list[dict], max_tokens: int, timeout: float) -> str:
        contents = [{"role": "model" if m["role"] == "assistant" else "user",
                     "parts": [{"text": m["content"]}]} for m in messages]
        payload = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                   "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens + 256}}
        url = f"https://<scrubbed-url-domain>/v1beta/models/%7Bself.model%7D:generateContent"
        data = request_json("POST", url, {"x-goog-api-key": self.key}, payload, timeout)
        parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))


class LocalBackend:
    """Talks to the llama.cpp server managed by ``runtime.LlamaServer``."""

    def __init__(self, server) -> None:
        self.server = server

    def complete(self, system: str, messages: list[dict], max_tokens: int, timeout: float) -> str:
        if not self.server.ensure_started(wait=timeout):
            raise CloudError("offline", "local model not ready")
        msgs = [{"role": "system", "content": system}] + [dict(m) for m in messages]
        # Qwen3 soft switch: no reasoning block, answer directly.
        msgs[-1]["content"] = msgs[-1]["content"] + " /no_think"
        payload = {"messages": msgs, "temperature": 0.1, "top_p": 0.9, "max_tokens": max_tokens,
                   "cache_prompt": True, "chat_template_kwargs": {"enable_thinking": False}}
        data = request_json("POST", f"{self.server.url}/v1/chat/completions", {}, payload, timeout)
        return data["choices"][0]["message"].get("content") or ""


def make_cloud_backend(provider: str, key: str, model: str) -> Backend | None:
    cls: Any = {"openai": OpenAIBackend, "mistral": MistralBackend, "anthropic": AnthropicBackend,
                "gemini": GeminiBackend}.get(provider)
    return cls(key, model) if cls else None

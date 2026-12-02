"""Text after recognition: dialect, dictionary, rules or AI, guard, fallback.

Order
  1. dialect normalisation (only with a dialect selected)
  2. dictionary post-correction (names, terms)
  3. cleanup by provider: off | rules | local | cloud
  4. for AI: guard check against step-2 text; on violation use the rules
     result (``cleanup_fallback_rules``) or the step-2 text
  5. cloud failure: local AI if available (``cloud_fallback_local``), else rules
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from voicewright import dialect as dialect_mod
from voicewright import keystore
from voicewright.cleanup import guard, rules
from voicewright.cleanup.llm import LocalBackend, build_messages, make_cloud_backend, max_tokens_for, strip_reasoning
from voicewright.dictionary import correct, load_entries
from voicewright.net import CloudError
from voicewright.providers import chosen_model

log = logging.getLogger(__name__)


@dataclass
class CleanResult:
    text: str
    method: str                      # off | rules | local | <provider> | rules-fallback
    guard_ok: bool | None = None
    notes: list[str] = field(default_factory=list)
    ms: float = 0.0


class Cleaner:
    def __init__(self, config, llama=None) -> None:
        self.config = config
        self.llama = llama

    def _entries(self):
        d = self.config.get("dialect", "standard")
        return load_entries(self.config.get("dictionary", []), self.config.get("user_name", ""),
                            dialect_mod.hotwords(d) if d != "standard" else [])

    def _rule_opts(self, lang: str) -> rules.RuleOptions:
        return rules.RuleOptions(lang=lang, spoken_punctuation=bool(self.config.get("spoken_punctuation")),
                                 smart_format=bool(self.config.get("smart_format", True)))

    def prepare(self, raw: str, lang: str) -> tuple[str, list[str]]:
        notes: list[str] = []
        text = raw.strip()
        d = self.config.get("dialect", "standard")
        if d != "standard" and not lang.startswith("en"):
            text = dialect_mod.normalize(text, d)
        text, fixes = correct(text, self._entries(), "en" if lang.startswith("en") else "de")
        if fixes:
            notes.append("dictionary:" + ",".join(f.replaced_by for f in fixes))
        return text, notes

    def process(self, raw: str, lang_hint: str = "") -> CleanResult:
        t0 = time.perf_counter()
        lang = rules.detect_language(raw, lang_hint or self.config.get("language", "de"))
        text, notes = self.prepare(raw, lang)
        provider = self.config.get("cleanup_provider", "rules")
        if not text:
            return CleanResult("", provider, notes=notes)
        rule_text = rules.clean(text, self._rule_opts(lang)).text
        if provider == "off":
            res = CleanResult(text, "off", notes=notes)
        elif provider == "rules":
            res = CleanResult(rule_text, "rules", notes=notes)
        else:
            res = self._ai(provider, text, rule_text, lang, notes)
        res.ms = (time.perf_counter() - t0) * 1000
        return res

    def _ai(self, provider: str, text: str, rule_text: str, lang: str, notes: list[str]) -> CleanResult:
        backend, label = self._backend(provider)
        if backend is None and provider != "local" and self.config.get("cloud_fallback_local", True):
            notes.append(f"{provider}:unavailable")
            backend, label = self._backend("local")
        if backend is None:
            notes.append("ai:unavailable")
            return CleanResult(rule_text, "rules-fallback", notes=notes)
        try:
            out = self._ask(backend, text, lang)
        except CloudError as exc:
            notes.append(f"{label}:{exc.kind}")
            local = None
            if label != "local" and self.config.get("cloud_fallback_local", True):
                local, _ = self._backend("local")
            if local is None:
                return CleanResult(rule_text, "rules-fallback", notes=notes)
            try:
                out, label = self._ask(local, text, lang), "local"
            except CloudError as exc2:
                notes.append(f"local:{exc2.kind}")
                return CleanResult(rule_text, "rules-fallback", notes=notes)
        except Exception as exc:  # noqa: BLE001
            log.warning("AI cleanup failed: %s", type(exc).__name__)
            notes.append("ai:error")
            return CleanResult(rule_text, "rules-fallback", notes=notes)

        if not self.config.get("guard_enabled", True):
            return CleanResult(rules.light_normalize(out, lang) or rule_text, label, None, notes)
        g = guard.check(text, out, lang=lang, dictionary_words=[e.word for e in self._entries()],
                        spoken_punctuation=bool(self.config.get("spoken_punctuation")),
                        dialect=self.config.get("dialect", "standard"))
        if g.ok:
            return CleanResult(rules.light_normalize(out, lang), label, True, notes)
        notes.append("guard:" + ";".join(g.reasons[:5]))
        fallback = rule_text if self.config.get("cleanup_fallback_rules", True) else text
        return CleanResult(fallback, "rules-fallback", False, notes)

    def _ask(self, backend, text: str, lang: str) -> str:
        d = self.config.get("dialect", "standard")
        system, msgs = build_messages(text, lang, [e.word for e in self._entries()],
                                      dialect_mod.prompt_hint(d))
        timeout = 20.0 if isinstance(backend, LocalBackend) else 12.0
        return strip_reasoning(backend.complete(system, msgs, max_tokens_for(text), timeout))

    def _backend(self, provider: str):
        if provider == "local":
            if self.llama is None or not self.llama.available():
                return None, "local"
            return LocalBackend(self.llama), "local"
        if not self.config.get("cloud_consent", {}).get(provider):
            return None, provider
        key = keystore.get_key(provider)
        if not key:
            return None, provider
        return make_cloud_backend(provider, key, chosen_model(self.config, provider, "cleanup")), provider

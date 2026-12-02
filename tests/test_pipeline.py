"""Cleanup pipeline with fake AI backends (issues #90, #91, #93)."""
import pytest

from voicewright.cleanup import pipeline
from voicewright.cleanup.llm import strip_reasoning
from voicewright.net import CloudError


class FakeBackend:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, 0

    def complete(self, system, messages, max_tokens, timeout):
        self.calls += 1
        if self.error:
            raise self.error
        return self.reply


@pytest.fixture
def cleaner(config):
    config.update({"cleanup_provider": "openai", "cloud_consent": {"openai": True}, "user_name": "Manuel"})
    return pipeline.Cleaner(config, llama=None)


def use(monkeypatch, c, backends):
    monkeypatch.setattr(c, "_backend", lambda p: (backends.get(p), p))


def test_ai_output_accepted(cleaner, monkeypatch):
    use(monkeypatch, cleaner, {"openai": FakeBackend("Ich glaube, das passt.")})
    r = cleaner.process("ähm ich glaube das passt", "de")
    assert r.text == "Ich glaube, das passt." and r.method == "openai" and r.guard_ok


def test_name_change_falls_back_to_rules(cleaner, monkeypatch):
    use(monkeypatch, cleaner, {"openai": FakeBackend("Hallo Mandel, wie geht es dir?")})
    r = cleaner.process("hallo manuel wie geht es dir", "de")
    assert r.method == "rules-fallback" and r.guard_ok is False
    assert "Manuel" in r.text


def test_fallback_to_raw_when_rules_disabled(cleaner, monkeypatch, config):
    config.set("cleanup_fallback_rules", False)
    use(monkeypatch, cleaner, {"openai": FakeBackend("Etwas völlig anderes.")})
    assert cleaner.process("ähm das ist ein test", "de").text == "ähm das ist ein test"


def test_guard_switch_off(cleaner, monkeypatch, config):
    config.set("guard_enabled", False)
    use(monkeypatch, cleaner, {"openai": FakeBackend("Etwas völlig anderes.")})
    assert cleaner.process("das ist ein test", "de").text == "Etwas völlig anderes."


@pytest.mark.parametrize("kind", ["timeout", "offline", "rate", "auth", "server"])
def test_cloud_error_falls_back_to_local(cleaner, monkeypatch, kind):
    local = FakeBackend("Das ist ein Test.")
    use(monkeypatch, cleaner, {"openai": FakeBackend(error=CloudError(kind)), "local": local})
    r = cleaner.process("das ist ein test", "de")
    assert r.method == "local" and r.text == "Das ist ein Test." and local.calls == 1
    assert f"openai:{kind}" in r.notes


def test_cloud_error_without_local_uses_rules(cleaner, monkeypatch):
    use(monkeypatch, cleaner, {"openai": FakeBackend(error=CloudError("timeout")), "local": None})
    r = cleaner.process("ähm das ist ein test", "de")
    assert r.method == "rules-fallback" and r.text == "Das ist ein test."


def test_no_consent_means_no_cloud(config):
    config.update({"cleanup_provider": "openai", "cloud_consent": {}})
    assert pipeline.Cleaner(config, llama=None)._backend("openai")[0] is None


def test_rules_and_off(config):
    config.set("cleanup_provider", "rules")
    assert pipeline.Cleaner(config).process("ähm hallo welt", "de").text == "Hallo welt."
    config.set("cleanup_provider", "off")
    assert pipeline.Cleaner(config).process("ähm hallo welt", "de").text == "ähm hallo welt"


def test_dictionary_correction_before_cleanup(config):
    config.update({"cleanup_provider": "rules", "user_name": "Manuel"})
    assert pipeline.Cleaner(config).process("hallo Mandel wie geht es", "de").text.startswith("Hallo Manuel")


@pytest.mark.parametrize("raw,expected", [
    ("<think>\nlet me see\n</think>\n\nHallo Welt.", "Hallo Welt."),
    ("<think>unclosed reasoning", ""),
    ('"Zitat."', "Zitat."),
    ("Plain", "Plain"),
])
def test_strip_reasoning(raw, expected):
    assert strip_reasoning(raw) == expected

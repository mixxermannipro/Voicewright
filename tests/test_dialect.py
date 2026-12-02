"""Dialect normalisation (issue #97)."""
from voicewright import dialect


def test_bavarian_to_standard():
    assert dialect.normalize("i hob heit nix gmacht", "bairisch") == "ich habe heute nichts gemacht"


def test_capitalisation_kept():
    assert dialect.normalize("Heit is schee", "bairisch").startswith("Heute ist")


def test_identity_entries_protected():
    assert dialect.normalize("pfiat di", "bairisch") == "pfiat di"


def test_standard_untouched():
    assert dialect.normalize("i is net heit", "standard") == "i is net heit"


def test_hotwords_and_prompt():
    assert "Servus" in dialect.hotwords("bairisch")
    assert "Schriftdeutsch" in dialect.prompt_hint("bairisch")
    assert dialect.prefer_accurate("bairisch") and not dialect.prefer_accurate("standard")


def test_config_dialect_effect(config):
    from voicewright.cleanup.pipeline import Cleaner
    config.update({"dialect": "bairisch", "cleanup_provider": "rules"})
    assert Cleaner(config).process("i hob heit Zeit", "de").text.startswith("Ich habe heute")

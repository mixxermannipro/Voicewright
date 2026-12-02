import json
import re
from pathlib import Path

from voicewright.config import DEFAULTS, Config


def test_defaults_and_roundtrip(tmp_path):
    c = Config(tmp_path / "c.json")
    assert c.get("cleanup_provider") == "rules"
    c.set("user_name", "Manuel")
    assert Config(tmp_path / "c.json").get("user_name") == "Manuel"


def test_migration_from_2x(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"version": 2, "custom_dictionary": ["EC4P", "Horizon"],
                             "spoken_punctuation": True, "hotkey_mode": "tap", "wayland_inject": "portal"}))
    c = Config(p)
    assert [e["word"] for e in c.get("dictionary")] == ["EC4P", "Horizon"]
    assert c.get("spoken_punctuation") is False
    assert c.get("hotkey_mode") == "toggle"


def test_broken_file_kept_as_backup(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{not json")
    c = Config(p)
    assert c.get("language") == DEFAULTS["language"]
    assert (tmp_path / "c.broken.json").exists()


def test_invalid_values_are_reset(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"dialect": "klingonisch", "asr_provider": "x", "dictionary": "oops"}))
    c = Config(p)
    assert c.get("dialect") == "standard" and c.get("asr_provider") == "local" and c.get("dictionary") == []


def test_no_api_key_fields_in_defaults():
    assert not any("key" in k and "hotkey" not in k for k in DEFAULTS)


def test_every_default_key_is_used():
    """Each setting must be read somewhere in the code (2.0 had dead switches)."""
    src = Path(__file__).resolve().parents[1] / "src" / "voicewright"
    code = "\n".join(p.read_text(encoding="utf-8") for p in src.rglob("*.py") if p.name != "config.py")
    unused = [k for k in DEFAULTS if k != "version" and not re.search(rf"[\"']{k}[\"']", code)]
    assert unused == []

"""Injector decisions with fake clipboard and keyboard (issue #96)."""
import pytest

from voicewright.inject import injector as inj
from voicewright.inject.clipboard import Snapshot


class FakeClip:
    name = "fake"

    def __init__(self):
        self.content = Snapshot({"image/png": b"PNG"}, empty=False)
        self.restored = None
        self.text = None

    def save(self):
        return self.content

    def set_text(self, text):
        self.text = text
        return True

    def restore(self, snap):
        self.restored = snap


@pytest.fixture
def make(config, monkeypatch):
    def _make(session, app="", **kb):
        monkeypatch.setattr(inj, "session_type", lambda: session)
        monkeypatch.setattr(inj, "active_app", lambda s: app)
        for name in ("win_type", "win_paste", "mac_type", "mac_paste", "x11_type", "x11_paste",
                     "wtype_available", "wtype_type", "wtype_paste", "ydotool_paste"):
            monkeypatch.setattr(inj.kb, name, kb.get(name, lambda *a, **k: False))
        later: list = []
        i = inj.Injector(config, schedule=lambda ms, fn: later.append(fn))
        i.portal = None
        clip = FakeClip()
        i._clip = clip
        return i, clip, later
    return _make


def test_windows_short_text_types_directly(make):
    typed = []
    i, clip, _ = make("windows", win_type=lambda t: typed.append(t) or True)
    r = i.insert("Hallo Welt.")
    assert r.ok and r.method == "sendinput" and typed == ["Hallo Welt. "] and clip.text is None


def test_long_text_uses_clipboard_and_restores_image(make, config):
    config.set("type_max_chars", 5)
    i, clip, later = make("windows", win_paste=lambda shift=False: True)
    r = i.insert("Ein längerer Text.")
    assert r.method == "clipboard+sendinput" and clip.text == "Ein längerer Text. "
    later[0]()
    assert clip.restored.formats == {"image/png": b"PNG"}


def test_wayland_without_keys_leaves_text_in_clipboard(make):
    i, clip, later = make("wayland")
    r = i.insert("Hallo")
    assert not r.ok and r.clipboard_only and clip.text == "Hallo " and later == []


def test_wayland_wtype_fallback(make):
    i, _, _ = make("wayland", wtype_available=lambda: True, wtype_paste=lambda shift=False: True)
    assert i.insert("Hallo").method == "clipboard+wtype"


def test_ydotool_only_when_allowed(make, config):
    i, _, _ = make("wayland", ydotool_paste=lambda shift=False: True)
    assert i.insert("x").clipboard_only
    config.set("allow_ydotool", True)
    assert i.insert("x").method == "clipboard+ydotool"


def test_terminal_gets_shift(make, config):
    seen = []
    config.set("type_max_chars", 0)
    i, _, _ = make("x11", app="konsole", x11_paste=lambda shift=False: seen.append(shift) or True)
    i.insert("ls -la")
    assert seen == [True]


def test_paste_method_forces_clipboard(make, config):
    config.set("inject_method", "paste")
    i, clip, _ = make("windows", win_type=lambda t: True, win_paste=lambda shift=False: True)
    assert i.insert("kurz").method == "clipboard+sendinput" and clip.text == "kurz "


def test_no_space_appended_when_disabled(make, config):
    config.set("append_space", False)
    typed = []
    i, _, _ = make("macos", mac_type=lambda t: typed.append(t) or True)
    i.insert("Hallo")
    assert typed == ["Hallo"]


def test_keysym_mapping():
    from voicewright.hotkey.portals import char_to_keysym
    assert char_to_keysym("a") == 0x61 and char_to_keysym("ä") == 0xE4
    assert char_to_keysym("€") == 0x01000000 + 0x20AC and char_to_keysym("\n") == 0xFF0D

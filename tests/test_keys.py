import pytest

from voicewright.hotkey import keys


def test_parse_canonical_order():
    assert keys.parse("Shift+Strg+Leertaste").canonical == "ctrl+shift+space"


def test_single_side_key():
    sc = keys.parse("ctrl_r")
    assert sc.single_key and sc.key == "ctrl_r"


@pytest.mark.parametrize("bad", ["", "ctrl", "a+b", "ctrl+shift"])
def test_invalid(bad):
    with pytest.raises(ValueError):
        keys.parse(bad)


def test_portal_trigger():
    assert keys.portal_trigger("ctrl+shift+space") == "CTRL+SHIFT+space"
    assert keys.portal_trigger("meta+f9") == "LOGO+F9"
    assert keys.portal_trigger("ctrl_r") == "Control_R"


def test_collision_hint():
    assert keys.collision("ctrl+v")
    assert keys.collision("ctrl+shift+space") == ""


def test_display():
    assert keys.display("ctrl+shift+space") == "Strg + Umschalt + Leertaste"

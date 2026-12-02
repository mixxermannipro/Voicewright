"""Dictation state machine (issue #88)."""
import pytest

from voicewright.hotkey.state import Action, DictationMachine, State


def run(mode, events, tap_ms=300):
    actions = []
    m = DictationMachine(mode, tap_ms, actions.append)
    for kind, t in events:
        getattr(m, kind)(t)
    return actions, m


def test_hold():
    acts, m = run("hold", [("press", 0.0), ("release", 2.0)])
    assert acts == [Action.START, Action.STOP] and m.state is State.IDLE


def test_hold_short_press_still_stops():
    assert run("hold", [("press", 0.0), ("release", 0.05)])[0] == [Action.START, Action.STOP]


def test_toggle():
    acts, m = run("toggle", [("press", 0), ("release", 0.1), ("press", 3), ("release", 3.1)])
    assert acts == [Action.START, Action.STOP] and m.state is State.IDLE


def test_toggle_ignores_long_hold():
    acts, m = run("toggle", [("press", 0), ("release", 5)])
    assert acts == [Action.START] and m.state is State.RECORDING


@pytest.mark.parametrize("held,expected", [(0.1, [Action.START]), (0.6, [Action.START, Action.STOP])])
def test_hybrid(held, expected):
    assert run("hybrid", [("press", 0), ("release", held)])[0] == expected


def test_hybrid_tap_then_tap():
    acts, m = run("hybrid", [("press", 0), ("release", 0.1), ("press", 4), ("release", 4.1)])
    assert acts == [Action.START, Action.STOP] and m.state is State.IDLE


def test_key_repeat_ignored():
    assert run("hold", [("press", 0), ("press", 0.05), ("press", 0.1), ("release", 1)])[0] == [Action.START, Action.STOP]


def test_release_without_press_ignored():
    assert run("hold", [("release", 1)])[0] == []


def test_cancel():
    acts = []
    m = DictationMachine("toggle", 300, acts.append)
    m.press(0)
    m.cancel()
    assert acts == [Action.START, Action.CANCEL] and m.state is State.IDLE
    assert m.cancel() is None


def test_external_toggle():
    acts = []
    m = DictationMachine("hold", 300, acts.append)
    m.toggle()
    m.toggle()
    assert acts == [Action.START, Action.STOP]


def test_tap_threshold_configurable():
    assert run("hybrid", [("press", 0), ("release", 0.4)], tap_ms=500)[0] == [Action.START]

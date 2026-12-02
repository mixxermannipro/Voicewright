"""Dictation state machine. Pure logic, no I/O, fully unit-tested.

Modes
  hold    press = start, release = stop and insert
  toggle  press = start, next press = stop and insert, release ignored
  hybrid  a short tap (< ``tap_ms``) behaves like toggle, holding longer
          behaves like hold. This is the default.

Key repeat (many press events while held) is ignored. ``cancel()`` (Escape
or tray) drops the recording without inserting anything.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum


class State(Enum):
    IDLE = "idle"
    RECORDING = "recording"


class Action(Enum):
    START = "start"
    STOP = "stop"
    CANCEL = "cancel"


@dataclass
class DictationMachine:
    mode: str = "hybrid"
    tap_ms: int = 300
    on_action: Callable[[Action], None] | None = None

    def __post_init__(self) -> None:
        self.state = State.IDLE
        self._down = False
        self._down_at = 0.0
        self._started_by_this_press = False

    def _emit(self, action: Action) -> Action:
        if self.on_action is not None:
            self.on_action(action)
        return action

    def press(self, t: float) -> Action | None:
        if self._down:
            return None  # key repeat
        self._down = True
        self._down_at = t
        if self.state is State.IDLE:
            self.state = State.RECORDING
            self._started_by_this_press = True
            return self._emit(Action.START)
        self._started_by_this_press = False
        if self.mode in ("toggle", "hybrid"):
            self.state = State.IDLE
            return self._emit(Action.STOP)
        return None

    def release(self, t: float) -> Action | None:
        if not self._down:
            return None
        self._down = False
        if self.state is not State.RECORDING or not self._started_by_this_press:
            return None
        held_ms = (t - self._down_at) * 1000
        if self.mode == "hold" or (self.mode == "hybrid" and held_ms >= self.tap_ms):
            self.state = State.IDLE
            return self._emit(Action.STOP)
        return None

    def toggle(self) -> Action:
        """External toggle (CLI ``--toggle``, tray click)."""
        self._down = False
        if self.state is State.IDLE:
            self.state = State.RECORDING
            self._started_by_this_press = False
            return self._emit(Action.START)
        self.state = State.IDLE
        return self._emit(Action.STOP)

    def cancel(self) -> Action | None:
        self._down = False
        if self.state is State.RECORDING:
            self.state = State.IDLE
            return self._emit(Action.CANCEL)
        return None

    def reset(self) -> None:
        self.state = State.IDLE
        self._down = False

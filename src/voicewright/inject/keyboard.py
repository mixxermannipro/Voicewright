"""Platform keyboard output: direct Unicode typing and paste shortcuts.

Windows: ``SendInput`` with ``KEYEVENTF_UNICODE`` (no clipboard, any layout).
macOS:   ``CGEventKeyboardSetUnicodeString`` (needs Accessibility permission).
X11:     xdotool or pynput / XTEST.
Wayland: RemoteDesktop portal keysyms (see hotkey/portals.py), ``wtype`` on
         wlroots compositors, ``ydotool`` only if explicitly allowed.
"""
from __future__ import annotations

import ctypes
import logging
import shutil
import subprocess
import sys
import time

log = logging.getLogger(__name__)

if sys.platform.startswith("win"):
    from ctypes import wintypes

    INPUT_KEYBOARD, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 1, 0x0002, 0x0004
    VK_CONTROL, VK_SHIFT, VK_V, VK_RETURN = 0x11, 0x10, 0x56, 0x0D

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG))]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG))]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def _send(inputs: list) -> bool:
        arr = (INPUT * len(inputs))(*inputs)
        sent = ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))  # type: ignore[attr-defined]
        return sent == len(inputs)

    def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
        return INPUT(type=INPUT_KEYBOARD, u=_U(ki=KEYBDINPUT(vk, scan, flags, 0, None)))

    def win_type(text: str) -> bool:
        inputs = []
        for ch in text.replace("\r\n", "\n"):
            if ch == "\n":
                inputs += [_key(VK_RETURN), _key(VK_RETURN, flags=KEYEVENTF_KEYUP)]
                continue
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                unit = int.from_bytes(data[i:i + 2], "little")
                inputs += [_key(0, unit, KEYEVENTF_UNICODE), _key(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
        return _send(inputs) if inputs else True

    def win_paste(shift: bool = False) -> bool:
        seq = [_key(VK_CONTROL)] + ([_key(VK_SHIFT)] if shift else []) + [_key(VK_V), _key(VK_V, flags=KEYEVENTF_KEYUP)]
        seq += ([_key(VK_SHIFT, flags=KEYEVENTF_KEYUP)] if shift else []) + [_key(VK_CONTROL, flags=KEYEVENTF_KEYUP)]
        return _send(seq)
else:
    def win_type(text: str) -> bool:
        return False

    def win_paste(shift: bool = False) -> bool:
        return False


def mac_type(text: str) -> bool:
    try:
        cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    except OSError:
        return False
    cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
    cg.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
    cg.CGEventKeyboardSetUnicodeString.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
    cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    data = text.encode("utf-16-le")
    units = len(data) // 2
    for start in range(0, units, 20):
        chunk = data[start * 2:(start + 20) * 2]
        buf = ctypes.create_string_buffer(chunk)
        for down in (True, False):
            ev = cg.CGEventCreateKeyboardEvent(None, 0, down)
            cg.CGEventKeyboardSetUnicodeString(ev, len(chunk) // 2, buf)
            cg.CGEventPost(0, ev)
            cf.CFRelease(ev)
        time.sleep(0.002)
    return True


def mac_paste() -> bool:
    try:
        from pynput.keyboard import Controller, Key  # type: ignore
        k = Controller()
        with k.pressed(Key.cmd):
            k.press("v")
            k.release("v")
        return True
    except Exception as exc:  # noqa: BLE001
        log.debug("mac paste failed: %s", exc)
        return False


def x11_type(text: str) -> bool:
    if shutil.which("xdotool"):
        try:
            return subprocess.run(["xdotool", "type", "--clearmodifiers", "--delay", "0", "--", text],
                                  timeout=10).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        from pynput.keyboard import Controller  # type: ignore
        Controller().type(text)
        return True
    except Exception as exc:  # noqa: BLE001
        log.debug("x11 type failed: %s", exc)
        return False


def x11_paste(shift: bool = False) -> bool:
    try:
        from pynput.keyboard import Controller, Key  # type: ignore
        k = Controller()
        mods = [Key.ctrl] + ([Key.shift] if shift else [])
        for m in mods:
            k.press(m)
        k.press("v")
        k.release("v")
        for m in reversed(mods):
            k.release(m)
        return True
    except Exception as exc:  # noqa: BLE001
        log.debug("x11 paste failed: %s", exc)
        return False


def wtype_available() -> bool:
    return bool(shutil.which("wtype"))


def wtype_type(text: str) -> bool:
    try:
        return subprocess.run(["wtype", "--", text], timeout=10, capture_output=True).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def wtype_paste(shift: bool = False) -> bool:
    args = (["wtype", "-M", "ctrl"] + (["-M", "shift"] if shift else []) + ["-k", "v"]
            + (["-m", "shift"] if shift else []) + ["-m", "ctrl"])
    try:
        return subprocess.run(args, timeout=3, capture_output=True).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ydotool_paste(shift: bool = False) -> bool:
    if not shutil.which("ydotool"):
        return False
    seq = ["29:1"] + (["42:1"] if shift else []) + ["47:1", "47:0"] + (["42:0"] if shift else []) + ["29:0"]
    try:
        return subprocess.run(["ydotool", "key", *seq], timeout=3, capture_output=True).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False

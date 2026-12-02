"""Platform paths (XDG on Linux, %APPDATA% on Windows, ~/Library on macOS).

No Qt import here, so every logic module stays testable without a display.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP = "voicewright"


def _home() -> Path:
    return Path(os.environ["VOICEWRIGHT_HOME"]) if os.environ.get("VOICEWRIGHT_HOME") else Path.home()


def config_dir() -> Path:
    if os.environ.get("VOICEWRIGHT_HOME"):
        p = Path(os.environ["VOICEWRIGHT_HOME"]) / "config"
    elif sys.platform.startswith("win"):
        p = Path(os.environ.get("APPDATA", _home() / "AppData" / "Roaming")) / "Voicewright"
    elif sys.platform == "darwin":
        p = _home() / "Library" / "Application Support" / "Voicewright"
    else:
        p = Path(os.environ.get("XDG_CONFIG_HOME", _home() / ".config")) / APP
    p.mkdir(parents=True, exist_ok=True)
    return p


def data_dir() -> Path:
    if os.environ.get("VOICEWRIGHT_HOME"):
        p = Path(os.environ["VOICEWRIGHT_HOME"]) / "data"
    elif sys.platform.startswith("win"):
        p = Path(os.environ.get("LOCALAPPDATA", _home() / "AppData" / "Local")) / "Voicewright"
    elif sys.platform == "darwin":
        p = _home() / "Library" / "Application Support" / "Voicewright"
    else:
        p = Path(os.environ.get("XDG_DATA_HOME", _home() / ".local" / "share")) / APP
    p.mkdir(parents=True, exist_ok=True)
    return p


def cache_dir() -> Path:
    if os.environ.get("VOICEWRIGHT_HOME"):
        p = Path(os.environ["VOICEWRIGHT_HOME"]) / "cache"
    elif sys.platform.startswith("win"):
        p = data_dir() / "cache"
    elif sys.platform == "darwin":
        p = _home() / "Library" / "Caches" / "Voicewright"
    else:
        p = Path(os.environ.get("XDG_CACHE_HOME", _home() / ".cache")) / APP
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_dir() -> Path:
    p = data_dir() / "models"
    p.mkdir(parents=True, exist_ok=True)
    return p


def logs_dir() -> Path:
    p = data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def runtime_dir() -> Path:
    """Per-user runtime dir for the instance lock."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    p = Path(base) / APP if base else cache_dir() / "run"
    p.mkdir(parents=True, exist_ok=True)
    return p

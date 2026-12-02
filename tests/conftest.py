import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

DATA = Path(__file__).parent / "data"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own config/data/cache directory."""
    monkeypatch.setenv("VOICEWRIGHT_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    yield tmp_path


@pytest.fixture
def config(tmp_path):
    from voicewright.config import Config
    return Config(tmp_path / "config.json")

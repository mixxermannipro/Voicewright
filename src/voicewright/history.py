"""Optional local dictation history (off by default). JSON lines, capped.

Without history only metadata is logged (lengths, timings, methods),
never the text itself.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from voicewright.paths import data_dir

_lock = threading.Lock()


def path() -> Path:
    return data_dir() / "history.jsonl"


def add(config, raw: str, final: str, meta: dict) -> None:
    if not config.get("history_enabled", False):
        return
    entry = {"t": time.time(), "raw": raw, "text": final, **meta}
    with _lock:
        p = path()
        lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
        lines.append(json.dumps(entry, ensure_ascii=False))
        lines = lines[-int(config.get("history_max", 200)):]
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load(limit: int | None = None) -> list[dict]:
    p = path()
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out[-limit:] if limit else out


def clear() -> None:
    with _lock:
        path().unlink(missing_ok=True)

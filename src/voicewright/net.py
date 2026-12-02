"""Minimal HTTP helpers on urllib (no extra dependency).

Errors are mapped to :class:`CloudError` with a ``kind`` the UI can explain.
API keys are only ever placed in headers and never appear in messages or logs.
"""
from __future__ import annotations

import io
import json
import socket
import urllib.error
import urllib.request
import uuid
import wave
from collections.abc import Iterable
from typing import Any

USER_AGENT = "Voicewright/3.0"


class CloudError(Exception):
    """kind: auth | rate | timeout | offline | bad_request | server | other"""

    def __init__(self, kind: str, message: str = "", status: int = 0) -> None:
        super().__init__(f"{kind}: {message}" if message else kind)
        self.kind = kind
        self.status = status


def _open(req: urllib.request.Request, timeout: float) -> bytes:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        status = exc.code
        kind = ("auth" if status in (401, 403) else "rate" if status == 429
                else "bad_request" if status in (400, 404, 422) else "server" if status >= 500 else "other")
        raise CloudError(kind, body[:300], status) from None
    except (socket.timeout, TimeoutError):
        raise CloudError("timeout") from None
    except urllib.error.URLError as exc:
        if isinstance(getattr(exc, "reason", None), (socket.timeout, TimeoutError)):
            raise CloudError("timeout") from None
        raise CloudError("offline", str(getattr(exc, "reason", ""))) from None


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError as exc:
        raise CloudError("other", "invalid JSON") from exc


def request_json(method: str, url: str, headers: dict[str, str], payload: dict | None = None,
                 timeout: float = 30.0) -> Any:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    h = {"User-Agent": USER_AGENT, "Accept": "application/json", **headers}
    if data is not None:
        h["Content-Type"] = "application/json"
    return _json(_open(urllib.request.Request(url, data=data, headers=h, method=method), timeout))


def post_multipart(url: str, headers: dict[str, str], fields: Iterable[tuple[str, str]],
                   file_field: str, filename: str, content: bytes, content_type: str,
                   timeout: float = 60.0) -> Any:
    boundary = "vw" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                     f"{value}\r\n".encode())
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
                 f"filename=\"{filename}\"\r\nContent-Type: {content_type}\r\n\r\n".encode())
    parts.append(content)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    h = {"User-Agent": USER_AGENT, "Accept": "application/json",
         "Content-Type": f"multipart/form-data; boundary={boundary}", **headers}
    req = urllib.request.Request(url, data=b"".join(parts), headers=h, method="POST")
    return _json(_open(req, timeout))


def post_bytes(url: str, headers: dict[str, str], content: bytes, timeout: float = 60.0) -> Any:
    h = {"User-Agent": USER_AGENT, "Accept": "application/json", **headers}
    return _json(_open(urllib.request.Request(url, data=content, headers=h, method="POST"), timeout))


def wav_bytes(audio, sample_rate: int = 16000) -> bytes:
    """16-bit PCM mono WAV from a float32 numpy array."""
    import numpy as np

    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()

"""API keys in the system keyring only (KWallet / Secret Service, Windows
Credential Manager, macOS Keychain). There is deliberately no plain-text
fallback: if no keyring backend works, cloud providers stay unavailable.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

SERVICE = "voicewright"


def _keyring():
    try:
        import keyring  # type: ignore
        from keyring.backends import fail  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    try:
        backend = keyring.get_keyring()
    except Exception:  # noqa: BLE001
        return None
    if isinstance(backend, fail.Keyring):
        return None
    return keyring


def available() -> bool:
    return _keyring() is not None


def get_key(provider: str) -> str | None:
    kr = _keyring()
    if kr is None:
        return None
    try:
        value = kr.get_password(SERVICE, provider)
    except Exception as exc:  # noqa: BLE001
        log.warning("Keyring read failed for %s: %s", provider, type(exc).__name__)
        return None
    return value or None


def set_key(provider: str, key: str) -> bool:
    kr = _keyring()
    if kr is None:
        return False
    try:
        if key:
            kr.set_password(SERVICE, provider, key.strip())
        else:
            try:
                kr.delete_password(SERVICE, provider)
            except Exception:  # noqa: BLE001
                pass
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Keyring write failed for %s: %s", provider, type(exc).__name__)
        return False


def mask(key: str | None) -> str:
    if not key:
        return ""
    return key[:3] + "…" + key[-2:] if len(key) > 8 else "…"

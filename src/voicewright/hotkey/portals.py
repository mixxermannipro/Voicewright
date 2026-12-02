"""Wayland desktop portals over D-Bus (jeepney). Taken over from 2.0 and extended.

``org.freedesktop.portal.GlobalShortcuts``
    Press and release events for the dictation shortcut (KDE Plasma 6,
    GNOME 48+). The compositor asks the user once.

``org.freedesktop.portal.RemoteDesktop``
    Keyboard events after the user granted keyboard control once.
    ``persist_mode=2`` plus the stored restore token avoid the dialog on later
    starts. New in 3.0: Ctrl+V is sent as **keysyms** (layout independent:
    QWERTZ, Dvorak, Neo) and plain text can be typed directly as keysyms
    (experimental, method "type").

``org.freedesktop.host.portal.Registry``
    Registers the app id so KDE shows the name in its dialogs (portal 1.19+).
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import Callable

log = logging.getLogger(__name__)

APP_ID = "io.github.mixxermannipro.Voicewright"
PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
IFACE_SHORTCUTS = "org.freedesktop.portal.GlobalShortcuts"
IFACE_REMOTE = "org.freedesktop.portal.RemoteDesktop"
IFACE_REQUEST = "org.freedesktop.portal.Request"

# evdev codes (fallback) and X keysyms (preferred)
KEY_LEFTCTRL, KEY_LEFTSHIFT, KEY_V = 29, 42, 47
XK_CONTROL_L, XK_SHIFT_L, XK_V, XK_RETURN, XK_TAB = 0xFFE3, 0xFFE1, 0x0076, 0xFF0D, 0xFF09


class PortalError(Exception):
    pass


def _jeepney():
    try:
        from jeepney import DBusAddress, MatchRule, MessageType, new_method_call  # type: ignore
        from jeepney.io.blocking import open_dbus_connection  # type: ignore
        return DBusAddress, MatchRule, MessageType, new_method_call, open_dbus_connection
    except Exception as exc:  # noqa: BLE001
        raise PortalError("jeepney is not installed") from exc


def _addr(interface: str):
    return _jeepney()[0](PORTAL_PATH, bus_name=PORTAL_BUS, interface=interface)


def _token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def request_path(unique_name: str, token: str) -> str:
    sender = unique_name.lstrip(":").replace(".", "_")
    return f"/org/freedesktop/portal/desktop/request/{sender}/{token}"


def _unwrap(value):
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
        return _unwrap(value[1])
    if isinstance(value, dict):
        return {k: _unwrap(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_unwrap(v) for v in value]
    return value


def _register(conn) -> None:
    """Register the app id on this connection before the first portal call."""
    try:
        _, _, MessageType, new_method_call, _ = _jeepney()
        addr = _jeepney()[0](PORTAL_PATH, bus_name=PORTAL_BUS, interface="org.freedesktop.host.portal.Registry")
        reply = conn.send_and_get_reply(new_method_call(addr, "Register", "sa{sv}", (APP_ID, {})), timeout=2)
        if getattr(reply.header, "message_type", None) == MessageType.error:
            log.debug("portal registry: %s", reply.body)
    except Exception as exc:  # noqa: BLE001
        log.debug("portal registry unavailable: %s", exc)


def _request(conn, interface: str, method: str, signature: str, body: tuple, token: str,
             timeout: float = 60.0) -> dict:
    _, MatchRule, MessageType, new_method_call, _ = _jeepney()
    rule = MatchRule(type="signal", interface=IFACE_REQUEST, member="Response",
                     path=request_path(conn.unique_name, token))
    with conn.filter(rule) as queue:
        started = time.monotonic()
        reply = conn.send_and_get_reply(new_method_call(_addr(interface), method, signature, body),
                                        timeout=timeout)
        if getattr(reply.header, "message_type", None) == MessageType.error:
            raise PortalError(f"{reply.body[0] if reply.body else 'error'}: "
                              f"{reply.body[1] if len(reply.body) > 1 else ''}")
        signal = conn.recv_until_filtered(queue, timeout=max(0.1, timeout - (time.monotonic() - started)))
    response = signal.body[0] if signal.body else 2
    if response == 1:
        raise PortalError("cancelled by user")
    if response != 0:
        raise PortalError("portal request failed")
    return _unwrap(signal.body[1]) if len(signal.body) > 1 else {}


def session_bus_available() -> bool:
    try:
        conn = _jeepney()[4](bus="SESSION")
        conn.close()
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
class GlobalShortcutsPortal:
    def __init__(self, on_press: Callable[[str], None], on_release: Callable[[str], None]) -> None:
        self.on_press, self.on_release = on_press, on_release
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._conn = None
        self._conn_lock = threading.Lock()
        self.error = ""
        self.bound = False

    def start(self, shortcuts: list[tuple[str, str, str]], wait: float = 0.5, timeout: float = 120.0) -> bool:
        self.stop()
        stop, ready = threading.Event(), threading.Event()
        self._stop = stop
        self.error, self.bound = "", False
        self._thread = threading.Thread(target=self._run, args=(shortcuts, timeout, stop, ready),
                                        daemon=True, name="portal-shortcuts")
        self._thread.start()
        ready.wait(wait)
        return self.bound or self._thread.is_alive()

    def _run(self, shortcuts, timeout, stop, ready) -> None:
        try:
            self._loop(shortcuts, timeout, stop, ready)
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            log.warning("GlobalShortcuts portal failed: %s", exc)
        finally:
            ready.set()

    def _loop(self, shortcuts, timeout, stop, ready) -> None:
        from jeepney import HeaderFields  # type: ignore
        _, MatchRule, _, _, open_conn = _jeepney()
        conn = open_conn(bus="SESSION")
        _register(conn)
        with self._conn_lock:
            self._conn = conn
        try:
            res = _request(conn, IFACE_SHORTCUTS, "CreateSession", "a{sv}",
                           ({"handle_token": ("s", _token("vw")), "session_handle_token": ("s", _token("vws"))},),
                           _token("vwc"), timeout)
            session = res.get("session_handle")
            if not session:
                raise PortalError("no session handle")
            binds = [(sid, {"description": ("s", desc), **({"preferred_trigger": ("s", trig)} if trig else {})})
                     for sid, desc, trig in shortcuts]
            res = _request(conn, IFACE_SHORTCUTS, "BindShortcuts", "oa(sa{sv})sa{sv}",
                           (session, binds, "", {"handle_token": ("s", _token("vwb"))}), _token("vwb2"), timeout)
            ids = {item[0] for item in (res.get("shortcuts") or []) if item and item[0]}
            if not ids:
                raise PortalError("compositor did not bind the shortcut")
            self.bound = True
            ready.set()
            log.info("Portal shortcuts bound: %s", ", ".join(sorted(ids)))
            with conn.filter(MatchRule(type="signal", interface=IFACE_SHORTCUTS)) as queue:
                while not stop.is_set():
                    try:
                        msg = conn.recv_until_filtered(queue, timeout=0.5)
                    except TimeoutError:
                        continue
                    member = msg.header.fields.get(HeaderFields.member)
                    body: tuple = tuple(msg.body or ())
                    if len(body) < 2 or body[0] != session or body[1] not in ids:
                        continue
                    cb = (self.on_press if member == "Activated"
                          else self.on_release if member == "Deactivated" else None)
                    if cb is not None:
                        try:
                            cb(body[1])
                        except Exception:  # noqa: BLE001
                            log.exception("shortcut handler failed")
        finally:
            with self._conn_lock:
                if self._conn is conn:
                    self._conn = None
            conn.close()

    def stop(self) -> None:
        self._stop.set()
        with self._conn_lock:
            conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None


# ---------------------------------------------------------------------------
class RemoteDesktopPortal:
    def __init__(self, on_restore_token: Callable[[str], None] | None = None) -> None:
        self.on_restore_token = on_restore_token
        self._conn = None
        self._session: str | None = None
        self._lock = threading.Lock()
        self._connecting = False
        self.error = ""
        self.keysyms_ok = True

    @property
    def connected(self) -> bool:
        return self._conn is not None and self._session is not None

    def connect(self, restore_token: str = "", timeout: float = 120.0) -> bool:
        with self._lock:
            if self.connected:
                return True
            if self._connecting:
                return False
            self._connecting = True
        try:
            self._connect(restore_token, timeout)
            return True
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            log.warning("RemoteDesktop portal failed: %s", exc)
            with self._lock:
                self._close()
            return False
        finally:
            with self._lock:
                self._connecting = False

    def _connect(self, restore_token: str, timeout: float) -> None:
        conn = _jeepney()[4](bus="SESSION")
        _register(conn)
        with self._lock:
            self._conn = conn
        res = _request(conn, IFACE_REMOTE, "CreateSession", "a{sv}",
                       ({"handle_token": ("s", _token("vw")), "session_handle_token": ("s", _token("vwr"))},),
                       _token("vwrc"), timeout)
        session = res.get("session_handle")
        if not session:
            raise PortalError("no remote desktop session")
        opts = {"types": ("u", 1), "persist_mode": ("u", 2), "handle_token": ("s", _token("vwd"))}
        if restore_token:
            opts["restore_token"] = ("s", restore_token)
        try:
            _request(conn, IFACE_REMOTE, "SelectDevices", "oa{sv}", (session, opts), _token("vwrd"), timeout)
        except PortalError as exc:
            if restore_token or "InvalidArgument" not in str(exc):
                raise
            _request(conn, IFACE_REMOTE, "SelectDevices", "oa{sv}",
                     (session, {"types": ("u", 1), "handle_token": ("s", _token("vwd"))}), _token("vwrd2"), timeout)
        res = _request(conn, IFACE_REMOTE, "Start", "osa{sv}",
                       (session, "", {"handle_token": ("s", _token("vws"))}), _token("vwrs"), timeout)
        with self._lock:
            if self._conn is not conn:
                raise PortalError("connection closed during setup")
            self._session = session
        fresh = res.get("restore_token")
        if fresh and self.on_restore_token:
            self.on_restore_token(str(fresh))

    def _call(self, method: str, signature: str, args: tuple) -> bool:
        if not self.connected:
            return False
        _, _, MessageType, new_method_call, _ = _jeepney()
        msg = new_method_call(_addr(IFACE_REMOTE), method, signature, (self._session, {}) + args)
        if not self._lock.acquire(timeout=0.25):
            return False
        try:
            if self._conn is None:
                return False
            reply = self._conn.send_and_get_reply(msg, timeout=2.0)
        except Exception as exc:  # noqa: BLE001
            log.debug("portal %s failed: %s", method, exc)
            return False
        finally:
            self._lock.release()
        return getattr(reply.header, "message_type", None) != MessageType.error

    def keysym(self, sym: int, pressed: bool) -> bool:
        return self._call("NotifyKeyboardKeysym", "oa{sv}iu", (sym, 1 if pressed else 0))

    def keycode(self, code: int, pressed: bool) -> bool:
        return self._call("NotifyKeyboardKeycode", "oa{sv}iu", (code, 1 if pressed else 0))

    def paste(self, shift: bool = False) -> bool:
        """Ctrl(+Shift)+V. Keysyms first (layout independent), keycodes as fallback."""
        if self.keysyms_ok:
            seq = ([(XK_CONTROL_L, True)] + ([(XK_SHIFT_L, True)] if shift else [])
                   + [(XK_V, True), (XK_V, False)] + ([(XK_SHIFT_L, False)] if shift else [])
                   + [(XK_CONTROL_L, False)])
            if all(self.keysym(s, p) for s, p in seq):
                return True
            self.keysyms_ok = False
            log.info("Keysym injection rejected; using keycodes")
        seq2 = ([(KEY_LEFTCTRL, True)] + ([(KEY_LEFTSHIFT, True)] if shift else [])
                + [(KEY_V, True), (KEY_V, False)] + ([(KEY_LEFTSHIFT, False)] if shift else [])
                + [(KEY_LEFTCTRL, False)])
        return all(self.keycode(c, p) for c, p in seq2)

    def type_text(self, text: str) -> bool:
        for ch in text:
            sym = char_to_keysym(ch)
            if not (self.keysym(sym, True) and self.keysym(sym, False)):
                return False
        return True

    def disconnect(self) -> None:
        with self._lock:
            self._close()

    def _close(self) -> None:
        conn, self._conn, self._session = self._conn, None, None
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def char_to_keysym(ch: str) -> int:
    if ch == "\n":
        return XK_RETURN
    if ch == "\t":
        return XK_TAB
    cp = ord(ch)
    if 0x20 <= cp <= 0x7E or 0xA0 <= cp <= 0xFF:
        return cp
    return 0x01000000 + cp

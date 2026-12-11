import logging
import os
import subprocess

log = logging.getLogger(__name__)

_WTYPE_MODIFIERS = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "shift": "shift",
    "alt": "alt",
    "altgr": "altgr",
    "super": "logo",
    "win": "logo",
    "logo": "logo",
}

_YDOTOOL_KEYS = {
    "ctrl": 29,
    "control": 29,
    "shift": 42,
    "alt": 56,
    "altgr": 100,
    "super": 125,
    "win": 125,
    "logo": 125,
    "enter": 28,
    "return": 28,
    "esc": 1,
    "escape": 1,
    "tab": 15,
    "space": 57,
    "backspace": 14,
    "delete": 111,
    "left": 105,
    "right": 106,
    "up": 103,
    "down": 108,
    "home": 102,
    "end": 107,
    "pageup": 104,
    "pagedown": 109,
    "a": 30,
    "b": 48,
    "c": 46,
    "d": 32,
    "e": 18,
    "f": 33,
    "g": 34,
    "h": 35,
    "i": 23,
    "j": 36,
    "k": 37,
    "l": 38,
    "m": 50,
    "n": 49,
    "o": 24,
    "p": 25,
    "q": 16,
    "r": 19,
    "s": 31,
    "t": 20,
    "u": 22,
    "v": 47,
    "w": 17,
    "x": 45,
    "y": 21,
    "z": 44,
    "0": 11,
    "1": 2,
    "2": 3,
    "3": 4,
    "4": 5,
    "5": 6,
    "6": 7,
    "7": 8,
    "8": 9,
    "9": 10,
    "f1": 59,
    "f2": 60,
    "f3": 61,
    "f4": 62,
    "f5": 63,
    "f6": 64,
    "f7": 65,
    "f8": 66,
    "f9": 67,
    "f10": 68,
    "f11": 87,
    "f12": 88,
}

_KEY_NAMES = {
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "left": "Left",
    "right": "Right",
    "up": "Up",
    "down": "Down",
    "home": "Home",
    "end": "End",
    "pageup": "Page_Up",
    "pagedown": "Page_Down",
    "f1": "F1",
    "f2": "F2",
    "f3": "F3",
    "f4": "F4",
    "f5": "F5",
    "f6": "F6",
    "f7": "F7",
    "f8": "F8",
    "f9": "F9",
    "f10": "F10",
    "f11": "F11",
    "f12": "F12",
}


def _x_key_name(key: str) -> str:
    return _KEY_NAMES.get(key.lower(), key)


def detect_session() -> str:
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if session in ("wayland", "x11"):
        return session
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "unknown"


_rdp_injector = None
_rdp_available: bool | None = None
_rdp_cancelled = False
_preferred_backend: str | None = None  # set after first successful type_text


def _remote_desktop_portal_protocol_available() -> bool:
    global _rdp_available
    if _rdp_available is None:
        try:
            from ._remote_desktop import RemoteDesktopInjector
            _rdp_available = RemoteDesktopInjector.check_available()
            log.debug("RemoteDesktop available=%s", _rdp_available)
        except Exception as exc:
            log.debug("RemoteDesktop availability check failed: %s", exc)
            _rdp_available = False
    return _rdp_available


def type_remote_desktop_portal_protocol(text: str):
    """Type *text* via the RemoteDesktop portal, reusing any existing
    authorised session.  Creates a new session on first call or when
    the previous one was closed."""
    global _rdp_injector
    from ._remote_desktop import (
        RemoteDesktopInjector,
        RemoteDesktopCancelError,
    )
    try:
        if _rdp_injector is None:
            _rdp_injector = RemoteDesktopInjector()
            _rdp_injector.start()
            log.info("RemoteDesktop session created")
        _rdp_injector.type_text(text)
    except RemoteDesktopCancelError:
        _rdp_injector = None
        print("\n  Keyboard access was denied. Typing via the portal will not work.")
        print("  Try a different linux_type_backend or set clipboard_free: false.\n")
        raise
    except Exception:
        _rdp_injector = None
        raise


def close_remote_desktop_portal_protocol():
    global _rdp_injector
    if _rdp_injector is not None:
        try:
            _rdp_injector.close()
        except Exception:
            log.debug("RemoteDesktop close failed", exc_info=True)
        _rdp_injector = None


def type_text(text: str, backend: str | None = None):
    global _preferred_backend, _rdp_cancelled, _rdp_injector
    from ._remote_desktop import RemoteDesktopCancelError, RemoteDesktopError
    if backend:
        _type_with_backend(text, backend)
        return
    # Use cached preferred backend if we found one that works.
    if _preferred_backend:
        try:
            _type_with_backend(text, _preferred_backend)
            return
        except RemoteDesktopCancelError:
            _preferred_backend = None
            _rdp_cancelled = True
            raise
        except RemoteDesktopError:
            _preferred_backend = None
            _rdp_injector = None
            # Fall through to auto-path which retries the portal.
    session = detect_session()
    if session == "wayland":
        try:
            type_wtype(text)
            _preferred_backend = "wtype"
            return
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass
        if _remote_desktop_portal_protocol_available() and not _rdp_cancelled:
            try:
                type_remote_desktop_portal_protocol(text)
                _preferred_backend = "remote_desktop_portal_protocol"
                return
            except RemoteDesktopCancelError:
                _rdp_cancelled = True
                raise
            except RemoteDesktopError:
                _rdp_injector = None
                log.debug("Portal session revoked — creating a new one")
                # Retry once with a fresh session.
                type_remote_desktop_portal_protocol(text)
                _preferred_backend = "remote_desktop_portal_protocol"
                return
    elif session == "x11":
        try:
            type_xdotool(text)
            _preferred_backend = "xdotool"
            return
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass
    type_ydotool(text)
    _preferred_backend = "ydotool"


def _type_with_backend(text: str, backend: str):
    if backend == "wtype":
        type_wtype(text)
    elif backend == "xdotool":
        type_xdotool(text)
    elif backend == "ydotool":
        type_ydotool(text)
    elif backend == "remote_desktop_portal_protocol":
        type_remote_desktop_portal_protocol(text)
    elif backend == "custom":
        from ._custom import type_custom
        type_custom(text)
    else:
        raise ValueError(f"Unknown Linux type backend: {backend!r}")


def type_wtype(text: str):
    try:
        subprocess.run(["wtype", "--", text], check=True, capture_output=True)
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode().strip() if exc.stderr else ""
        if stderr:
            log.debug("wtype failed: %s", stderr)
        raise


def type_xdotool(text: str):
    try:
        subprocess.run(
            ["xdotool", "type", "--clearmodifiers", "--", text],
            check=True, capture_output=True,
        )
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode().strip() if exc.stderr else ""
        if stderr:
            log.debug("xdotool failed: %s", stderr)
        raise


def type_ydotool(text: str):
    try:
        subprocess.run(["ydotool", "type", text], check=True, capture_output=True)
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode().strip() if exc.stderr else ""
        if stderr:
            log.debug("ydotool failed: %s", stderr)
        raise


def paste_clipboard_x11():
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", "ctrl+v"],
        check=True,
    )


def press_key(key: str):
    session = detect_session()
    if session == "wayland":
        try:
            subprocess.run(["wtype", "-k", _x_key_name(key)], check=True)
            return
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass
    elif session == "x11":
        try:
            subprocess.run(
                ["xdotool", "key", "--clearmodifiers", _x_key_name(key)],
                check=True,
            )
            return
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass
    _press_key_ydotool(key)


def hotkey(*keys: str):
    if not keys:
        return
    session = detect_session()
    if session == "wayland":
        try:
            _hotkey_wayland(keys)
            return
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass
    elif session == "x11":
        try:
            _hotkey_xdotool(keys)
            return
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass
    _hotkey_ydotool(keys)


def _ydotool_code(key: str) -> int:
    try:
        return _YDOTOOL_KEYS[key.lower()]
    except KeyError:
        raise ValueError(f"unknown ydotool key: {key!r}") from None


def _press_key_ydotool(key: str):
    code = _ydotool_code(key)
    subprocess.run(
        ["ydotool", "key", f"{code}:1", f"{code}:0"],
        check=True,
    )


def _hotkey_ydotool(keys: tuple[str, ...]):
    events = []
    for k in keys:
        code = _ydotool_code(k)
        events.append(f"{code}:1")
    for k in reversed(keys):
        code = _ydotool_code(k)
        events.append(f"{code}:0")
    subprocess.run(["ydotool", "key", *events], check=True)


def _hotkey_wayland(keys: tuple[str, ...]):
    mods = []
    other = []
    for k in keys:
        lower = k.lower()
        if lower in _WTYPE_MODIFIERS:
            mods.append(_WTYPE_MODIFIERS[lower])
        else:
            other.append(_x_key_name(k))

    args = ["wtype"]
    for m in mods:
        args.extend(["-M", m])
    for o in other:
        args.extend(["-k", o])
    for m in reversed(mods):
        args.extend(["-m", m])

    subprocess.run(args, check=True)


def _hotkey_xdotool(keys: tuple[str, ...]):
    combo = "+".join(_x_key_name(k) for k in keys)
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", combo],
        check=True,
    )

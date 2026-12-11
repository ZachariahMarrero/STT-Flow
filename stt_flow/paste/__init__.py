import platform
import subprocess
import time

from . import _common

_PLATFORM = platform.system()
_WINDOWS = None
_LINUX = None
_MACOS = None


def _get_windows():
    global _WINDOWS
    if _WINDOWS is None:
        from . import _windows as _WINDOWS
    return _WINDOWS


def _get_linux():
    global _LINUX
    if _LINUX is None:
        from . import _linux as _LINUX
    return _LINUX


def _get_macos():
    global _MACOS
    if _MACOS is None:
        from . import _macos as _MACOS
    return _MACOS


def paste_at_cursor(text: str, method: str = "auto", clipboard_free: bool = True, delay: float = 0.05,
                    linux_type_backend: str | None = None):
    if method == "auto":
        _paste_auto(text, clipboard_free=clipboard_free, delay=delay,
                    linux_type_backend=linux_type_backend)
        return
    uses_clipboard = method in ("pyautogui", "xdotool", "sendinputv2", "keybd", "clip", "clipboard")
    if uses_clipboard:
        _common.copy_to_clipboard(text)
        time.sleep(delay)
    _dispatch_explicit(text, method)


def paste_at_cursor_with_preserve(text: str, method: str = "auto", clipboard_free: bool = True, delay: float = 0.05,
                                  linux_type_backend: str | None = None):
    saved = _common.get_clipboard()
    try:
        paste_at_cursor(text, method, clipboard_free=clipboard_free, delay=delay,
                        linux_type_backend=linux_type_backend)
    finally:
        time.sleep(delay)
        _common.set_clipboard(saved)


def _paste_auto(text: str, clipboard_free: bool = True, delay: float = 0.05,
                linux_type_backend: str | None = None):
    if _PLATFORM == "Linux":
        _paste_auto_linux(text, clipboard_free, delay,
                          linux_type_backend=linux_type_backend)
    elif _PLATFORM == "Darwin":
        _paste_auto_macos(text, clipboard_free, delay)
    else:
        _paste_auto_windows(text, clipboard_free, delay)


def _paste_auto_linux(text: str, clipboard_free: bool, delay: float,
                      linux_type_backend: str | None = None):
    try:
        _get_linux().type_text(text, backend=linux_type_backend)
        return
    except (FileNotFoundError, subprocess.CalledProcessError):
        if clipboard_free:
            msg = (
                "No clipboard-free typing tool available.\n"
                "  Install one:\n"
                "    xdotool  X11 only\n"
                "    wtype    Wayland only\n"
                "    ydotool  works on both\n"
                "  Install:  sudo apt install wtype\n"
                "  No sudo? Download from the project's releases page\n"
                "  and place the binary in ~/.local/bin/.\n"
                "  Or set \"clipboard_free\": false in config.json"
            )
            # If the RemoteDesktop portal is available, mention it.
            try:
                from ._linux import _remote_desktop_portal_protocol_available
                if _remote_desktop_portal_protocol_available():
                    msg += (
                        "\n"
                        "  Portal keyboard protocol detected as available on this system.\n"
                        "    Set linux_type_backend: remote_desktop_portal_protocol in config\n"
                        "    and restart the client to trigger the authorization prompt.\n"
                        "    You must approve the popup dialog to enable keyboard injection."
                    )
            except Exception:
                pass
            raise RuntimeError(msg)
    _paste_clipboard_linux(text, delay)


def _paste_clipboard_linux(text: str, delay: float):
    _common.copy_to_clipboard(text)
    time.sleep(delay)
    try:
        _get_linux().paste_clipboard_x11()
    except Exception:
        _common.paste_pyautogui()


def _paste_auto_macos(text: str, clipboard_free: bool, delay: float):
    if clipboard_free:
        try:
            _get_macos().type_text(text)
            return
        except Exception as _mac_err:
            import logging as _log
            _log.getLogger("stt-flow.paste").debug("macOS type_text failed: %s", _mac_err)
            raise RuntimeError(
                "macOS clipboard-free typing failed.\n"
                "  Install:  pip install pyobjc-framework-Quartz\n"
                "  macOS blocks injected keyboard input from reaching\n"
                "  other apps by default. Grant permission in:\n"
                "    System Settings > Privacy & Security > Accessibility\n"
                "  Or set \"clipboard_free\": false in config.json"
            )
    _common.copy_to_clipboard(text)
    time.sleep(delay)
    try:
        subprocess.run(
            ["osascript", "-e",
             'tell application "System Events" to keystroke "v" using command down'],
            check=True, timeout=2, capture_output=True,
        )
    except Exception:
        _common.paste_pyautogui()


def _paste_auto_windows(text: str, clipboard_free: bool, delay: float):
    try:
        _get_windows().type_text(text)
        return
    except Exception:
        if clipboard_free:
            raise RuntimeError(
                "SendInput typing failed on Windows.\n"
                "  The target application may be running at a higher integrity level.\n"
                "  Set \"clipboard_free\": false in config.json to use clipboard paste."
            )
    _common.copy_to_clipboard(text)
    time.sleep(delay)
    _common.paste_pyautogui()


def _dispatch_explicit(text: str, method: str):
    if method == "pyautogui":
        _common.paste_pyautogui()
    elif method == "pyautogui_type":
        _common.type_pyautogui(text)
    elif method == "wtype":
        _get_linux().type_wtype(text)
    elif method == "xdotool":
        _get_linux().paste_clipboard_x11()
    elif method == "xdotool_type":
        _get_linux().type_xdotool(text)
    elif method == "ydotool":
        _get_linux().type_ydotool(text)
    elif method == "custom":
        from ._custom import type_custom
        type_custom(text)
    elif method == "clip":
        pass
    elif method == "clipboard":
        _paste_auto(text, clipboard_free=False)
    elif method == "macos_type":
        _get_macos().type_text(text)
    elif method == "type_text":
        _get_windows().type_text(text)
    elif method == "sendinputv2":
        _get_windows().paste_sendinput_v2()
    elif method == "keybd":
        _get_windows().paste_keybd()
    else:
        raise ValueError(
            f"Unknown paste method: {method!r}. "
            "Use --help-paste to see available methods."
        )

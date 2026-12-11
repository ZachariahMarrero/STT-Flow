import platform
import sys
import logging

from .keys import Key, KeyCode

logger = logging.getLogger("stt-flow.hotkey")

_PLATFORM = platform.system()


def create_listener(on_press=None, on_release=None, backend=None, hotkey=None, extra_keys=None, release_timeout_ms=None, setup_mode=False, on_key=None, physmod_poll_ms=None, on_wayland_shortcut=None, extra_bindings=None, on_action=None, toggle_mode=True, command_xml_path="", labwc_repeat_rate=0, labwc_overwrite_repeat=False, labwc_repeat_delay=-1, labwc_overwrite_repeat_delay=False, portal_timeout=2, wayland_globalshortcuts_startup_reconciliation_enabled=True, wayland_globalshortcuts_startup_auto_reconfigure=True, wayland_create_desktop_entry_file=True, wayland_portal_app_id="org.sttflow.STTFlow", wayland_globalshortcuts_exit_on_sync_failure=False, wayland_globalshortcuts_trigger_template="", wayland_globalshortcuts_trigger_placeholder="{key}", wayland_globalshortcuts_strict_trigger_matching=False, wayland_globalshortcuts_reconfigure_delay_ms=500, use_globalshortcuts_when_available=True, wayland_backend=""):
    if backend is None:
        backend = _detect_backend()
    return _load_backend(backend).create_listener(on_press, on_release, hotkey=hotkey, extra_keys=extra_keys, release_timeout_ms=release_timeout_ms, setup_mode=setup_mode, on_key=on_key, physmod_poll_ms=physmod_poll_ms, on_wayland_shortcut=on_wayland_shortcut, extra_bindings=extra_bindings, on_action=on_action, toggle_mode=toggle_mode, command_xml_path=command_xml_path, labwc_repeat_rate=labwc_repeat_rate, labwc_overwrite_repeat=labwc_overwrite_repeat, labwc_repeat_delay=labwc_repeat_delay, labwc_overwrite_repeat_delay=labwc_overwrite_repeat_delay, portal_timeout=portal_timeout, wayland_globalshortcuts_startup_reconciliation_enabled=wayland_globalshortcuts_startup_reconciliation_enabled, wayland_globalshortcuts_startup_auto_reconfigure=wayland_globalshortcuts_startup_auto_reconfigure, wayland_create_desktop_entry_file=wayland_create_desktop_entry_file, wayland_portal_app_id=wayland_portal_app_id, wayland_globalshortcuts_exit_on_sync_failure=wayland_globalshortcuts_exit_on_sync_failure, wayland_globalshortcuts_trigger_template=wayland_globalshortcuts_trigger_template, wayland_globalshortcuts_trigger_placeholder=wayland_globalshortcuts_trigger_placeholder, wayland_globalshortcuts_strict_trigger_matching=wayland_globalshortcuts_strict_trigger_matching, wayland_globalshortcuts_reconfigure_delay_ms=wayland_globalshortcuts_reconfigure_delay_ms, use_globalshortcuts_when_available=use_globalshortcuts_when_available, wayland_backend=wayland_backend)


def _detect_backend():
    if sys.platform == "win32" or _PLATFORM == "Windows":
        return "windows"
    if _PLATFORM == "Darwin":
        return "macos"
    if _PLATFORM == "Linux":
        if _is_wayland():
            return "wayland"
        # Check for Wayland socket even if env vars aren't set (e.g. over SSH)
        if _has_wayland_socket():
            return "wayland"
        return "x11"
    return "pynput"


def _is_wayland():
    import os
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if session == "wayland":
        return True
    if os.environ.get("WAYLAND_DISPLAY"):
        return True
    return False


def _has_wayland_socket():
    """Detect Wayland by checking for a Wayland display socket.
    Works even when environment variables aren't inherited (e.g. over SSH)."""
    import os
    try:
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "")
        if not runtime_dir:
            return False
        for entry in os.scandir(runtime_dir):
            if entry.name.startswith("wayland-"):
                return True
    except Exception:
        pass
    return False


_BACKENDS = frozenset({"windows", "x11", "wayland", "macos", "pynput"})


def _load_backend(name: str):
    if name not in _BACKENDS:
        raise ValueError(f"Unknown hotkey backend: {name!r} (choose from {sorted(_BACKENDS)})")
    if name == "pynput":
        from . import _pynput as mod
        logger.info("Hotkey backend: pynput")
        return mod
    try:
        if name == "windows":
            from . import _windows as mod
        elif name == "x11":
            from . import _x11 as mod
        elif name == "wayland":
            from . import _wayland as mod
        elif name == "macos":
            from . import _macos as mod
        mod.create_listener
        logger.info("Hotkey backend: %s", name)
        return mod
    except Exception as exc:
        logger.warning("Native hotkey backend '%s' unavailable (%s), falling back to pynput", name, exc)
        from . import _pynput as mod
        return mod

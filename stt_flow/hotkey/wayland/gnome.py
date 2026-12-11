"""GNOME native keyboard shortcut backend for STT-Flow.

Registers custom shortcuts via GSettings so they appear in
GNOME Settings → Keyboard → Custom Shortcuts.

Each shortcut runs a ``gdbus`` command that calls the
DBusControlService, which dispatches the action to the main thread.

Requires ``gsettings`` and ``gdbus`` (both from ``libglib2.0-bin``).
"""

import asyncio
import logging
import re
import subprocess

from .control import DBusControlService
from .portal import portal_shortcut_from_hotkey, _GNOME_KEY_NAMES

log = logging.getLogger(__name__)

# GSettings schemas
_PARENT_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
_CHILD_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
_KEY_BINDINGS = "custom-keybindings"

# Base path for STT-Flow shortcuts
_BASE_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/sttflow-"

_GNOME_ACTION_NAMES = {
    "stt_flow_hotkey": "Toggle",
    "stt_flow_pause": "Pause",
    "stt_flow_pause_recording": "PauseRecording",
    "stt_flow_toggle_mode": "ToggleMode",
    "stt_flow_llm_prompt_switch_left": "CyclePromptLeft",
    "stt_flow_llm_prompt_switch_right": "CyclePromptRight",
    "stt_flow_toggle_llm": "ToggleLLM",
    "stt_flow_reload_llm_prompts": "ReloadPrompts",
}

_GNOME_SHORT_NAMES = {
    "stt_flow_hotkey": "main",
    "stt_flow_pause": "pause",
    "stt_flow_pause_recording": "pause-rec",
    "stt_flow_toggle_mode": "toggle-mode",
    "stt_flow_llm_prompt_switch_left": "prompt-left",
    "stt_flow_llm_prompt_switch_right": "prompt-right",
    "stt_flow_toggle_llm": "toggle-llm",
    "stt_flow_reload_llm_prompts": "reload-prompts",
}


def _gnome_accel(stt_hotkey: str) -> str:
    """Convert STT-Flow hotkey to GNOME accelerator format.

    Pipeline: STT-Flow format → portal accelerator (via existing function)
    → GNOME xkbcommon key names (via existing ``_GNOME_KEY_NAMES`` table).
    """
    if not stt_hotkey:
        return ""

    try:
        portal_accel = portal_shortcut_from_hotkey(stt_hotkey)
    except (ValueError, KeyError):
        log.warning("_gnome_accel: could not convert hotkey %r", stt_hotkey)
        return ""

    parts = portal_accel.split("+")
    gnome_parts = []
    mod_map = {"CTRL": "Control", "SHIFT": "Shift", "ALT": "Alt", "SUPER": "Super"}
    for p in parts[:-1]:
        canon = mod_map.get(p)
        if canon:
            gnome_parts.append(f"<{canon}>")
    key_part = parts[-1]
    gnome_key = _GNOME_KEY_NAMES.get(key_part, key_part)
    gnome_parts.append(gnome_key)
    return "".join(gnome_parts)


def _gsetting(*args, check=True):
    """Run ``gsettings`` with *args* and return the output."""
    try:
        result = subprocess.run(
            ["gsettings", *args],
            capture_output=True, text=True, check=check,
        )
        log.debug("gsettings %s → ok", args[0])
        return result
    except FileNotFoundError:
        log.warning("gsettings not found — GNOME backend unavailable")
        return None
    except subprocess.CalledProcessError as exc:
        log.debug("gsettings %s failed: %s", args[0], exc.stderr.strip())
        return exc


def _check_tools() -> bool:
    """Return True if ``gsettings`` and ``gdbus`` are both available."""
    has_gsettings = subprocess.run(
        ["which", "gsettings"], capture_output=True,
    ).returncode == 0
    has_gdbus = subprocess.run(
        ["which", "gdbus"], capture_output=True,
    ).returncode == 0
    return has_gsettings and has_gdbus


def _existing_paths() -> list[str]:
    """Return the current ``custom-keybindings`` array."""
    r = _gsetting("get", _PARENT_SCHEMA, _KEY_BINDINGS)
    if r is None or r.returncode != 0:
        return []
    val = r.stdout.strip()
    if val in ("@as []", "[]", ""):
        return []
    # Parse GVariant array: ['/path1/', '/path2/']
    paths = []
    for m in re.finditer(r"'([^']+)'", val):
        paths.append(m.group(1))
    return paths


def _set_paths(paths: list[str]):
    """Set the ``custom-keybindings`` array."""
    formatted = "[" + ", ".join(f"'{p}'" for p in paths) + "]"
    log.debug("_set_paths: %s", formatted)
    _gsetting("set", _PARENT_SCHEMA, _KEY_BINDINGS, formatted)


def _shortcut_name(action_id: str) -> str:
    """Human-readable display name for a shortcut."""
    short = _GNOME_SHORT_NAMES.get(action_id, action_id)
    return f"STT-Flow {short}"


def _shortcut_path_id(action_id: str) -> str:
    """Stable filesystem-style path fragment for an action."""
    return _GNOME_SHORT_NAMES.get(action_id, action_id)


def _shortcut_command(action: str) -> str:
    """D-Bus command for a given short action name."""
    name = _GNOME_ACTION_NAMES.get(action, action)
    return (
        f"gdbus call --session --dest org.sttflow "
        f"--object-path /org/sttflow/Control "
        f"--method org.sttflow.Control.{name}"
    )


def _read_shortcut(path_id: str) -> dict | None:
    """Read a single shortcut's properties, or None."""
    schema = f"{_CHILD_SCHEMA}:{_BASE_PATH}{path_id}/"
    try:
        name = _gsetting("get", schema, "name")
        cmd = _gsetting("get", schema, "command")
        binding = _gsetting("get", schema, "binding")
        if not all([name, cmd, binding]):
            return None
        return {
            "name": name.stdout.strip().strip("'"),
            "command": cmd.stdout.strip().strip("'"),
            "binding": binding.stdout.strip().strip("'"),
        }
    except Exception:
        return None


def _write_shortcut(path_id: str, name: str, command: str, binding: str):
    """Create or update a single shortcut."""
    schema = f"{_CHILD_SCHEMA}:{_BASE_PATH}{path_id}/"
    log.debug("Register GNOME shortcut: %s → binding=%s command=%s", name, binding, command[:60])
    _gsetting("set", schema, "name", name)
    _gsetting("set", schema, "command", command)
    _gsetting("set", schema, "binding", binding)


def _remove_shortcut(path_id: str):
    """Reset a shortcut to defaults (removes it from the list)."""
    schema = f"{_CHILD_SCHEMA}:{_BASE_PATH}{path_id}/"
    _gsetting("set", schema, "name", "")
    _gsetting("set", schema, "command", "")
    _gsetting("set", schema, "binding", "")


def _find_sttflow_paths(all_paths: list[str]) -> list[str]:
    """Filter paths to only those owned by STT-Flow."""
    return [p for p in all_paths if p.startswith(_BASE_PATH)]


def _find_other_paths(all_paths: list[str]) -> list[str]:
    """Filter paths NOT owned by STT-Flow (preserve these)."""
    return [p for p in all_paths if not p.startswith(_BASE_PATH)]


class GnomeBackend:
    """Backend that manages STT-Flow shortcuts via GNOME GSettings.

    Starts the DBusControlService so ``gdbus`` commands from registered
    shortcuts can reach the running client.
    """

    def __init__(self, on_shortcut=None, hotkey=None, extra_bindings=None,
                 on_action=None, toggle_mode=True):
        self._on_shortcut = on_shortcut
        self._on_action = on_action
        self._hotkey = hotkey
        self._extra_bindings = extra_bindings or {}
        self._control = DBusControlService(on_shortcut=on_shortcut,
                                           on_action=on_action)
        self._toggle_mode = toggle_mode
        self._ready = False
        self._error = None
        self._caps = {"press": True, "release": False, "repeatable": True}

    @property
    def ready(self):
        return self._ready

    @property
    def error(self):
        return self._error

    @property
    def capabilities(self):
        return self._caps

    async def start(self, bus):
        """Start the D-Bus control service and register GNOME shortcuts."""
        await self._control.start(bus)
        self._sync_shortcuts()
        self._detect_repeat_settings()
        self._ready = True
        log.info("GNOME native backend active")

    def _detect_repeat_settings(self):
        """Read GNOME keyboard repeat settings and store in caps.

        Reads ``org.gnome.desktop.peripherals.keyboard`` delay and
        repeat-interval.  These are used by the heartbeat timer in
        ``on_wayland_shortcut`` for PTT mode.  Config overrides take
        priority and are applied by the caller.
        """
        delay = None
        interval = None
        try:
            r = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.peripherals.keyboard", "delay"],
                capture_output=True, text=True, timeout=2,
            )
            log.debug("gsettings delay → rc=%d stdout=%r", r.returncode, r.stdout.strip())
            if r.returncode == 0:
                val = r.stdout.strip()
                # gsettings returns "uint32 500" — take the last token.
                parts = val.split()
                try:
                    delay = int(parts[-1])
                except (ValueError, IndexError):
                    log.debug("Could not parse delay value: %r", val)
        except Exception as exc:
            log.debug("gsettings delay failed: %s", exc)

        try:
            r = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.peripherals.keyboard", "repeat-interval"],
                capture_output=True, text=True, timeout=2,
            )
            log.debug("gsettings repeat-interval → rc=%d stdout=%r", r.returncode, r.stdout.strip())
            if r.returncode == 0:
                val = r.stdout.strip()
                parts = val.split()
                try:
                    interval = int(parts[-1])
                except (ValueError, IndexError):
                    log.debug("Could not parse repeat-interval value: %r", val)
        except Exception as exc:
            log.debug("gsettings repeat-interval failed: %s", exc)

        if delay is not None:
            self._caps["gnome_repeat_delay"] = delay
            log.info("GNOME keyboard repeat delay: %d ms", delay)
        if interval is not None:
            self._caps["gnome_repeat_interval"] = interval
            log.info("GNOME keyboard repeat interval: %d ms", interval)

    def set_hotkey_active(self, active: bool):
        """Enable or disable the main dictation hotkey in GNOME.

        When *active* is False, the main shortcut is removed so the key
        passes through to applications.  When True, it is re-registered.
        """
        path_id = _shortcut_path_id("stt_flow_hotkey")
        if active and self._hotkey:
            accel = _gnome_accel(self._hotkey)
            cmd = _shortcut_command("stt_flow_hotkey")
            name = _shortcut_name("stt_flow_hotkey")
            _write_shortcut(path_id, name, cmd, accel)
            existing = _existing_paths()
            full = f"{_BASE_PATH}{path_id}/"
            if full not in existing:
                existing.append(full)
                _set_paths(existing)
        else:
            _remove_shortcut(path_id)
            existing = _existing_paths()
            sttflow = _find_sttflow_paths(existing)
            other = _find_other_paths(existing)
            full = f"{_BASE_PATH}{path_id}/"
            if full in sttflow:
                sttflow.remove(full)
            _set_paths(other + sttflow)
        log.debug("set_hotkey_active(%s): main shortcut %s", active,
                  "registered" if active else "removed")

    def resync(self, hotkey: str | None = None,
               extra_bindings: dict | None = None,
               toggle_mode: bool | None = None):
        """Re-sync shortcuts after config changes (e.g. mode toggle).

        Call this when the hotkey, extra bindings, or toggle mode change
        at runtime so that GNOME shortcuts are updated accordingly.
        """
        if hotkey is not None:
            self._hotkey = hotkey
        if extra_bindings is not None:
            self._extra_bindings = extra_bindings
        if toggle_mode is not None:
            self._toggle_mode = toggle_mode
        self._sync_shortcuts()

    async def stop(self):
        """Remove STT-Flow shortcuts and stop the control service."""
        log.debug("GnomeBackend.stop() called")
        self._remove_all()
        await self._control.stop()
        self._ready = False

    def _sync_shortcuts(self):
        """Register all configured shortcuts via GSettings."""
        all_bindings = dict(self._extra_bindings)
        if self._hotkey:
            all_bindings["stt_flow_hotkey"] = self._hotkey

        log.info("Syncing %d GNOME shortcut(s): %s", len(all_bindings), all_bindings)

        existing = _existing_paths()
        log.debug("Existing GNOME custom-keybindings: %s", existing)
        sttflow_paths = _find_sttflow_paths(existing)
        other_paths = _find_other_paths(existing)

        desired_ids = set()
        for action_id, hotkey_str in all_bindings.items():
            path_id = _shortcut_path_id(action_id)
            desired_ids.add(path_id)
            accel = _gnome_accel(hotkey_str)
            log.info("  %s → %s", action_id, accel)
            cmd = _shortcut_command(action_id)
            name = _shortcut_name(action_id)
            _write_shortcut(path_id, name, cmd, accel)

        # Remove STT-Flow shortcuts that are no longer configured.
        for p in sttflow_paths:
            path_id = p[len(_BASE_PATH):].rstrip("/")
            if path_id not in desired_ids:
                log.debug("Removing stale shortcut: %s", p)
                _remove_shortcut(path_id)

        # Update the parent array — preserve other shortcuts, add ours.
        all_paths = list(other_paths)
        for path_id in desired_ids:
            full = f"{_BASE_PATH}{path_id}/"
            if full not in all_paths:
                all_paths.append(full)
        log.debug("Setting custom-keybindings array: %s", all_paths)
        _set_paths(all_paths)

    def _remove_all(self):
        """Remove all STT-Flow shortcuts from GSettings."""
        existing = _existing_paths()
        log.debug("_remove_all: existing paths: %s", existing)
        sttflow = _find_sttflow_paths(existing)
        other = _find_other_paths(existing)

        for p in sttflow:
            path_id = p[len(_BASE_PATH):].rstrip("/")
            log.debug("_remove_all: resetting %s", path_id)
            _remove_shortcut(path_id)

        log.debug("_remove_all: setting parent array (removed %d STT-Flow paths)", len(sttflow))
        _set_paths(other)

    def list_shortcuts(self) -> dict:
        """Return a dict mapping action IDs to their current GNOME shortcuts.

        Only returns STT-Flow-owned shortcuts.
        """
        existing = _existing_paths()
        result = {}
        for p in _find_sttflow_paths(existing):
            path_id = p[len(_BASE_PATH):].rstrip("/")
            props = _read_shortcut(path_id)
            if props:
                result[path_id] = props
        return result

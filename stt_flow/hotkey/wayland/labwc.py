"""Labwc / Wayfire compositor fallback for Wayland.

Used when the GlobalShortcuts portal is unavailable.  Relies on the
compositor's native keybinding system (Labwc rc.xml, Wayfire ini) to
invoke D-Bus methods on the running STT-Flow client.
"""

import logging
import os
from pathlib import Path

from .control import DBusControlService

log = logging.getLogger(__name__)


def detect_compositor() -> str | None:
    """Return the detected compositor name, or None if unknown.

    Checks environment variables and common indicators set by
    wlroots-based compositors.
    """
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    session = os.environ.get("DESKTOP_SESSION", "").lower()

    if "wayfire" in desktop or "wayfire" in session:
        return "wayfire"
    if "labwc" in desktop or "labwc" in session:
        return "labwc"
    if "sway" in desktop or "sway" in session:
        return "sway"
    if "hyprland" in desktop or "hyprland" in session:
        return "hyprland"
    if "cage" in desktop or "cage" in session:
        return "cage"
    if "river" in desktop or "river" in session:
        return "river"

    # Fallback: check running processes.
    import subprocess
    try:
        subprocess.run(["pgrep", "-x", "wayfire"], capture_output=True, check=True)
        return "wayfire"
    except Exception:
        pass
    try:
        subprocess.run(["pgrep", "-x", "labwc"], capture_output=True, check=True)
        return "labwc"
    except Exception:
        pass

    wlr_session = os.environ.get("WLR_SESSION")
    if wlr_session:
        return "wlroots"

    return None


def detect_wayfire_capabilities(custom_path: str = "") -> dict:
    """Parse ``command.xml`` to determine available binding types.

    *custom_path* overrides automatic path detection (set via
    ``wayland_wayfire_command_xml`` config key).

    Returns a dict with boolean keys: press, repeatable, always, release.
    """
    caps = {"press": False, "repeatable": False, "always": False, "release": False}
    candidates = []
    if custom_path:
        candidates.append(Path(custom_path))
    candidates += [
        Path("/usr/share/wayfire/metadata/command.xml"),
        Path("/usr/local/share/wayfire/metadata/command.xml"),
        Path("/opt/wayfire/share/wayfire/metadata/command.xml"),
        Path.home() / ".local/share/wayfire/metadata/command.xml",
    ]
    import xml.etree.ElementTree as ET
    for path in candidates:
        if not path.exists():
            continue
        try:
            tree = ET.parse(path)
            root = tree.getroot()
            for option in root.iter("option"):
                name = option.get("name", "")
                if name == "bindings":
                    caps["press"] = True
                elif name == "repeatable_bindings":
                    caps["repeatable"] = True
                elif name == "always_bindings":
                    caps["always"] = True
                elif name == "release_bindings":
                    caps["release"] = True
        except Exception:
            log.debug("Failed to parse %s", path, exc_info=True)
        break  # use first found
    return caps


def set_hotkey_binding_prefix(action_id: str, new_prefix: str) -> tuple[bool, str]:
    """Swap the binding prefix for *action_id* in wayfire.ini.

    For example, ``binding_stt_flow_hotkey`` → ``repeatable_binding_stt_flow_hotkey``.
    The ``command_<action_id>`` line is left untouched.

    *new_prefix* should be ``"binding_"`` or ``"repeatable_binding_"``.
    Returns (success, message).
    """
    config_path = Path.home() / ".config" / "wayfire.ini"
    if not config_path.exists():
        return False, f"{config_path} does not exist"

    try:
        fd, lines = _lock_and_read(config_path)
        changed = False
        for i, l in enumerate(lines):
            s = l.strip()
            for old_pfx in ("binding_", "repeatable_binding_", "always_binding_", "release_binding_"):
                if s.startswith(f"{old_pfx}{action_id} ="):
                    new_line = f"{new_prefix}{action_id} =" + l.split("=", 1)[1]
                    if lines[i] != new_line:
                        lines[i] = new_line
                        changed = True
                    break
        if changed:
            _unlock_and_write(fd, lines)
        else:
            _unlock_and_write(fd, lines)
        return True, ""
    except Exception as e:
        return False, f"Could not update {config_path}: {e}"


def config_instructions(compositor: str | None, hotkey: str) -> str:
    """Return human-readable compositor config instructions for *hotkey*."""
    if compositor == "wayfire":
        binding = _to_wayfire_binding(hotkey)
        return (
            f"# ~/.config/wayfire.ini  (add inside [command] section)\n"
            f"# NOTE: Wayfire supports press-only bindings.\n"
            f"#       Use toggle mode (F7) for push-to-talk behaviour.\n"
            f"binding_stt_flow = {binding}\n"
            f"command_stt_flow = {_gdbus_toggle_cmd()}\n"
        )

    if compositor == "sway":
        keys = _to_sway_key(hotkey)
        return (
            f"# ~/.config/sway/config\n"
            f"# NOTE: Use toggle mode (F7) for push-to-talk behaviour.\n"
            f"bindsym {keys} exec {_gdbus_toggle_cmd()}\n"
        )

    if compositor == "labwc":
        key = _to_labwc_key(hotkey)
        return (
            f"# {_labwc_config_path()}\n"
            f"<keybind key=\"{key}\">\n"
            f"  <action name=\"Execute\" command=\"{_gdbus_activate_cmd()}\" />\n"
            f"</keybind>\n"
            f"<keybind key=\"{key}\" onRelease=\"yes\">\n"
            f"  <action name=\"Execute\" command=\"{_gdbus_deactivate_cmd()}\" />\n"
            f"</keybind>\n"
        )

    return f"Compositor-specific instructions not available for {compositor or 'unknown compositor'}."


def _strip_metadata_tags(raw: str) -> str:
    """Remove trailing metadata tags like '[wayland]' or '[display:…]'.

    The tags are appended by main.py and must be stripped before
    generating compositor-config key names.
    """
    while " [" in raw and raw.endswith("]"):
        raw, _, _ = raw.rpartition(" [")
        raw = raw.rstrip()
    return raw


def _labwc_config_path() -> Path:
    """Return the path to Labwc's rc.xml, respecting XDG_CONFIG_HOME."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    if xdg:
        return Path(xdg) / "labwc" / "rc.xml"
    return Path.home() / ".config" / "labwc" / "rc.xml"


def _to_labwc_key(hotkey: str) -> str:
    """Convert '<ctrl>+<shift>+space' to Labwc 'C-S-space'.

    Key letters are lowercase (Labwc expects ``S-a``, not ``S-A``).
    """
    clean = _strip_metadata_tags(hotkey).lower().replace(" ", "")
    parts = clean.split("+")
    mapped = []
    for p in parts:
        name = p.strip("<>")
        if name in ("ctrl", "control"):
            mapped.append("C-")
        elif name in ("shift",):
            mapped.append("S-")
        elif name in ("alt",):
            mapped.append("A-")
        elif name in ("super", "cmd", "win", "meta"):
            mapped.append("W-")
    # The last part is the key itself (no modifier prefix).
    key_part = parts[-1].strip("<>")
    # Use lowercase for single characters, capitalize for named keys.
    if len(key_part) == 1:
        mapped.append(key_part.lower())
    elif key_part == "space":
        mapped.append("space")
    elif key_part in ("enter", "return"):
        mapped.append("Return")
    elif key_part == "tab":
        mapped.append("Tab")
    elif key_part in ("esc", "escape"):
        mapped.append("Escape")
    elif key_part == "backspace":
        mapped.append("BackSpace")
    elif key_part == "delete":
        mapped.append("Delete")
    elif key_part == "home":
        mapped.append("Home")
    elif key_part == "end":
        mapped.append("End")
    elif key_part == "insert":
        mapped.append("Insert")
    elif key_part in ("page_up",):
        mapped.append("Page_Up")
    elif key_part in ("page_down",):
        mapped.append("Page_Down")
    elif key_part in ("up",):
        mapped.append("Up")
    elif key_part in ("down",):
        mapped.append("Down")
    elif key_part in ("left",):
        mapped.append("Left")
    elif key_part in ("right",):
        mapped.append("Right")
    elif key_part in ("caps_lock",):
        mapped.append("Caps_Lock")
    elif key_part.startswith("f") and len(key_part) <= 3:
        mapped.append(key_part.upper())
    else:
        mapped.append(key_part.capitalize())
    return "".join(mapped)


def _to_wayfire_binding(hotkey: str) -> str:
    """Convert '<ctrl>+<shift>+space' to Wayfire binding '<ctrl><shift> KEY_Space'.

    Wayfire's command plugin uses this format:
    ``binding_<id> = <modifiers> KEY_<keyname>``
    """
    clean = _strip_metadata_tags(hotkey).lower().replace(" ", "")
    parts = clean.split("+")
    modifiers = []
    key = None
    for p in parts:
        name = p.strip("<>")
        if name in ("ctrl", "control"):
            modifiers.append("<ctrl>")
        elif name in ("shift",):
            modifiers.append("<shift>")
        elif name in ("alt",):
            modifiers.append("<alt>")
        elif name in ("super", "cmd", "win", "meta"):
            modifiers.append("<super>")
        elif name == "space":
            key = "KEY_SPACE"
        elif name in ("enter", "return"):
            key = "KEY_ENTER"
        elif name == "tab":
            key = "KEY_TAB"
        elif name in ("esc", "escape"):
            key = "KEY_ESC"
        elif name in ("backspace",):
            key = "KEY_BACKSPACE"
        elif name == "delete":
            key = "KEY_DELETE"
        elif name in ("up",):
            key = "KEY_UP"
        elif name in ("down",):
            key = "KEY_DOWN"
        elif name in ("left",):
            key = "KEY_LEFT"
        elif name in ("right",):
            key = "KEY_RIGHT"
        elif name in ("home",):
            key = "KEY_HOME"
        elif name in ("end",):
            key = "KEY_END"
        elif name in ("insert",):
            key = "KEY_INSERT"
        elif name in ("page_up",):
            key = "KEY_PAGEUP"
        elif name in ("page_down",):
            key = "KEY_PAGEDOWN"
        elif name in ("caps_lock", "capslock"):
            key = "KEY_CAPSLOCK"
        elif name == "`":
            key = "KEY_GRAVE"
        elif len(name) == 1:
            key = f"KEY_{name.upper()}"
        elif name.startswith("f") and len(name) <= 3:
            key = f"KEY_{name.upper()}"
        else:
            key = f"KEY_{name.upper()}"
    if not key:
        return ""
    if modifiers:
        return "".join(modifiers) + " " + key
    return key


def _to_sway_key(hotkey: str) -> str:
    """Convert '<ctrl>+<shift>+space' to Sway '$mod+Shift+space' style."""
    return _to_xdg_key(hotkey, glue="+")


def _to_xdg_key(hotkey: str, glue: str = "+") -> str:
    """Normalize a hotkey string to compositor key syntax.

    Strips metadata tags before normalization.
    """
    clean = _strip_metadata_tags(hotkey).lower().replace(" ", "")
    parts = clean.split("+")
    mapped = []
    for p in parts:
        name = p.strip("<>")
        if name in ("ctrl", "control"):
            mapped.append("C")
        elif name in ("shift",):
            mapped.append("S")
        elif name in ("alt",):
            mapped.append("A")
        elif name in ("super", "cmd", "win", "meta"):
            mapped.append("W")
        elif name == "space":
            mapped.append("space")
        elif name == "enter":
            mapped.append("Return")
        elif name == "tab":
            mapped.append("Tab")
        elif name == "esc" or name == "escape":
            mapped.append("Escape")
        elif len(name) == 1:
            mapped.append(name.upper())
        else:
            mapped.append(name.capitalize())
    return glue.join(mapped)


def _gdbus_toggle_cmd() -> str:
    return (
        "gdbus call --session "
        "--dest org.sttflow "
        "--object-path /org/sttflow/Control "
        "--method org.sttflow.Control.Toggle"
    )


def _gdbus_activate_cmd() -> str:
    return (
        "gdbus call --session "
        "--dest org.sttflow "
        "--object-path /org/sttflow/Control "
        "--method org.sttflow.Control.Activate"
    )


def _gdbus_deactivate_cmd() -> str:
    return (
        "gdbus call --session "
        "--dest org.sttflow "
        "--object-path /org/sttflow/Control "
        "--method org.sttflow.Control.Deactivate"
    )


def _lock_and_read(path: Path):
    """Open *path*, acquire an exclusive lock, return (fd, lines)."""
    import fcntl
    fd = path.open("r+")
    fcntl.flock(fd, fcntl.LOCK_EX)
    lines = fd.read().split("\n")
    return fd, lines


def _unlock_and_write(fd, lines):
    """Write *lines* to *fd*, release lock, and close."""
    import fcntl
    fd.seek(0)
    fd.write("\n".join(lines))
    fd.truncate()
    fcntl.flock(fd, fcntl.LOCK_UN)
    fd.close()


def set_wayfire_hotkey_active(active: bool, hotkey: str | None,
                              use_repeatable: bool = False) -> tuple[bool, str]:
    """Enable or disable the main STT-Flow hotkey in wayfire.ini.

    When *active* is False, the ``binding_stt_flow_hotkey`` and
    ``command_stt_flow_hotkey`` lines are removed so Wayfire stops
    sending the shortcut.  When True they are restored.  Other
    stt-flow bindings (F6 pause, F7 toggle, etc.) are left in place.

    *use_repeatable* selects the ``repeatable_binding_`` prefix for
    PTT heartbeat mode.

    Returns (success, message).
    """
    if active and hotkey:
        repeatable = {"stt_flow_hotkey"} if use_repeatable else set()
        return sync_wayfire_bindings({"stt_flow_hotkey": hotkey},
                                     repeatable_actions=repeatable)
    if not active:
        config_path = Path.home() / ".config" / "wayfire.ini"
        if not config_path.exists():
            return True, ""
        try:
            fd, lines = _lock_and_read(config_path)
            kept = [l for l in lines
                    if not (l.strip().startswith("binding_stt_flow_hotkey")
                            or l.strip().startswith("command_stt_flow_hotkey"))]
            _unlock_and_write(fd, kept)
            return True, ""
        except Exception as e:
            return False, f"Could not update {config_path}: {e}"
    return True, ""


def cleanup_wayfire_bindings() -> None:
    """Remove the entire STT-Flow block from ~/.config/wayfire.ini.

    Also removes the ``[command]`` section if it becomes empty.
    """
    config_path = Path.home() / ".config" / "wayfire.ini"
    if not config_path.exists():
        return
    try:
        fd, lines = _lock_and_read(config_path)
        in_block = False
        kept = []
        for l in lines:
            if l.strip() == "# stt-flow":
                in_block = True
                continue
            if in_block:
                if l.strip() == "# end stt-flow":
                    in_block = False
                    continue
                continue
            kept.append(l)
        # Remove [command] if it now has no content.
        cmd_idx = None
        for i, l in enumerate(kept):
            if l.strip() == "[command]":
                cmd_idx = i
            elif cmd_idx is not None and l.strip().startswith("["):
                break
        if cmd_idx is not None:
            after = kept[cmd_idx + 1:]
            has_content = any(
                l.strip() and not l.strip().startswith("[")
                for l in after
            )
            if not has_content:
                kept = kept[:cmd_idx] + after
        _unlock_and_write(fd, kept)
    except Exception:
        log.debug("Wayfire cleanup failed", exc_info=True)


def cleanup_labwc_bindings() -> None:
    """Remove all STT-Flow <keybind> entries from Labwc's rc.xml."""
    config_path = _labwc_config_path()
    if not config_path.exists():
        return
    try:
        content = config_path.read_text()
        cleaned = _remove_stt_keybinds(content)
        if cleaned != content:
            config_path.write_text(cleaned)
    except Exception:
        log.debug("Labwc cleanup failed", exc_info=True)


def _ensure_command_plugin(config_path: Path) -> tuple[bool, str]:
    """Ensure the ``command`` plugin is listed in ``[core]`` plugins.

    Returns (changed, message).  *changed* is True if the file was
    modified.
    """
    if not config_path.exists():
        return False, ""

    try:
        fd, lines = _lock_and_read(config_path)
        in_core = False
        plugins_line_idx = None
        plugins_raw = None

        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped == "[core]":
                in_core = True
                continue
            if in_core and stripped.startswith("["):
                break
            if in_core and stripped.lower().startswith("plugins"):
                plugins_line_idx = i
                _, _, val = stripped.partition("=")
                plugins_raw = val.strip()
                break

        if plugins_line_idx is None:
            _unlock_and_write(fd, lines)
            return False, ""

        parts = [p.strip() for p in plugins_raw.replace(",", " ").split()]
        if "command" in parts:
            _unlock_and_write(fd, lines)
            return False, ""

        parts.append("command")
        new_val = ", ".join(part for part in parts if part)
        lines[plugins_line_idx] = f"plugins = {new_val}"
        _unlock_and_write(fd, lines)
        return True, "Added 'command' to [core] plugins."
    except Exception as e:
        return False, f"Could not update plugins in {config_path}: {e}"


_ACTION_DBUS_METHODS = {
    "stt_flow_hotkey": "Toggle",
    "stt_flow_pause": "Pause",
    "stt_flow_pause_recording": "PauseRecording",
    "stt_flow_toggle_mode": "ToggleMode",
    "stt_flow_llm_prompt_switch_left": "CyclePromptLeft",
    "stt_flow_llm_prompt_switch_right": "CyclePromptRight",
    "stt_flow_toggle_llm": "ToggleLLM",
    "stt_flow_reload_llm_prompts": "ReloadPrompts",
}


def _wayfire_gdbus_cmd(action_id: str) -> str:
    """Return the gdbus command for a given action ID."""
    method = _ACTION_DBUS_METHODS.get(action_id, "Toggle")
    return (
        "gdbus call --session "
        "--dest org.sttflow "
        "--object-path /org/sttflow/Control "
        f"--method org.sttflow.Control.{method}"
    )


def sync_wayfire_bindings(bindings: dict[str, str],
                          repeatable_actions: set[str] | None = None,
                          release_actions: set[str] | None = None) -> tuple[bool, str]:
    """Write all STT-Flow bindings to Wayfire's [command] section.

    *bindings* is a dict mapping ``action_id`` to ``hotkey_string``.
    *repeatable_actions* is a set of action IDs that should use the
    ``repeatable_binding_`` prefix instead of ``binding_`` (for PTT
    heartbeat mode).
    *release_actions* is a set of action IDs that should use a
    ``release_binding_`` prefix (native press/release PTT).

    Already-existing bindings are updated in place.  The ``command``
    plugin is enabled automatically.

    Returns (success, message).
    """
    config_path = Path.home() / ".config" / "wayfire.ini"
    header = "# stt-flow"

    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        fd = None
        if config_path.exists():
            fd, lines = _lock_and_read(config_path)
        else:
            fd = open(config_path, "w+")
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
            lines = []
        changed = False

        def _find_line(prefix: str) -> int | None:
            for i, l in enumerate(lines):
                if l.strip().startswith(prefix):
                    return i
            return None

        def _write_line(prefix: str, value: str) -> bool:
            nonlocal changed
            idx = _find_line(prefix)
            line = f"{prefix} {value}"
            # Remove the opposite prefix variant (binding_ ↔ repeatable_binding_).
            opp = None
            if prefix.startswith("binding_") and "stt_flow_" in prefix:
                opp = "repeatable_binding_" + prefix[len("binding_"):]
            elif prefix.startswith("repeatable_binding_") and "stt_flow_" in prefix:
                opp = "binding_" + prefix[len("repeatable_binding_"):]
            if opp:
                oidx = _find_line(opp)
                if oidx is not None:
                    lines.pop(oidx)
                    changed = True
                    # Adjust idx if the removal shifted it.
                    if idx is not None and oidx < idx:
                        idx -= 1
                    # Also remove the corresponding command line.
                    cmd_opp = "command_" + opp[len("binding_"):] if opp.startswith("binding_") else "command_" + opp[len("repeatable_binding_"):]
                    for ci, l in enumerate(lines):
                        if l.strip().startswith(cmd_opp):
                            lines.pop(ci)
                            changed = True
                            break

            if idx is not None:
                if lines[idx].strip() != line:
                    lines[idx] = line
                    changed = True
                return False
            end_idx = next((i for i, l in enumerate(lines)
                            if l.strip() == "# end stt-flow"), None)
            if end_idx is not None:
                lines.insert(end_idx, line)
            else:
                lines.append(header)
                lines.append(line)
                lines.append("# end stt-flow")
            changed = True
            return True

        def _ensure_block_markers():
            nonlocal changed
            # Remove any orphaned stt lines first.
            stt_prefixes = ("binding_stt_flow_", "repeatable_binding_stt_flow_",
                            "release_binding_stt_flow_",
                            "command_stt_flow_", header, "# end stt-flow")
            lines[:] = [l for l in lines
                        if not any(l.strip().startswith(p) for p in stt_prefixes)]
            # Find or create the [command] section.
            cmd_idx = next((i for i, l in enumerate(lines)
                            if l.strip() == "[command]"), None)
            if cmd_idx is None:
                lines.append("[command]")
                cmd_idx = len(lines) - 1
                changed = True
            # Insert marker right after [command] header.
            insert_at = cmd_idx + 1
            lines.insert(insert_at, header)
            lines.insert(insert_at + 1, "# end stt-flow")
            changed = True

        _ensure_block_markers()

        # Collect binding values from external (non-stt-flow) entries for conflict detection.
        external_bindings = set()
        for l in lines:
            s = l.strip()
            if s.startswith("binding_stt_flow_") or s.startswith("command_stt_flow_"):
                continue
            if s.startswith("binding_") and "=" in s:
                val = s.split("=", 1)[1].strip()
                if val:
                    external_bindings.add(val)

        for action_id, hotkey_str in bindings.items():
            binding = _to_wayfire_binding(hotkey_str)
            if not binding:
                log.warning("Could not parse binding for %s: %s", action_id, hotkey_str)
                continue
            if binding in external_bindings:
                log.warning("Binding for %s ('%s') conflicts with existing binding in wayfire.ini — skipping", action_id, binding)
                continue
            if release_actions and action_id in release_actions:
                # Native press/release PTT.
                act_id = f"{action_id}_act"
                deact_id = f"{action_id}_deact"
                _write_line(f"binding_{act_id} =", binding)
                _write_line(f"command_{act_id} =", _gdbus_activate_cmd())
                _write_line(f"release_binding_{deact_id} =", binding)
                _write_line(f"command_{deact_id} =", _gdbus_deactivate_cmd())
            else:
                prefix = "repeatable_binding_" if (repeatable_actions and action_id in repeatable_actions) else "binding_"
                _write_line(f"{prefix}{action_id} =", binding)
                _write_line(f"command_{action_id} =", _wayfire_gdbus_cmd(action_id))

        if changed:
            _unlock_and_write(fd, lines)
        else:
            _unlock_and_write(fd, lines)  # always unlock
        fd = None

        plug_ok, plug_msg = _ensure_command_plugin(config_path)
        if plug_ok:
            return True, plug_msg
        return True, ""
    except PermissionError:
        if fd is not None:
            try:
                fd.close()
            except Exception:
                pass
        return False, (
            f"Permission denied writing {config_path}.\n"
            f"  Check ownership: ls -l {config_path}\n"
            f"  Try: sudo chown $USER {config_path}"
        )
    except Exception as e:
        if fd is not None:
            try:
                fd.close()
            except Exception:
                pass
        return False, f"Could not write {config_path}: {e}"


def auto_configure(hotkey: str) -> tuple[bool, str]:
    """Auto-configure the detected compositor with a STT-Flow binding.

    Returns (success, message).  Message is empty on success or
    contains a human-readable explanation on failure.
    """
    compositor = detect_compositor()
    if compositor == "wayfire":
        bindings = {"stt_flow_hotkey": hotkey}
        return sync_wayfire_bindings(bindings)
    if compositor == "labwc":
        return _auto_configure_labwc(hotkey)
    return False, f"Auto-configuration not available for {compositor or 'unknown compositor'}."


def _labwc_ensure_repeat_delay(config_path: Path, delay_ms: int, overwrite: bool) -> tuple[bool, str]:
    """Manage Labwc's ``<repeatDelay>`` keyboard setting (child of ``<keyboard>``).

    *delay_ms* is the initial delay before repeats start, in ms.
    *overwrite* controls whether an existing element is replaced.

    Returns (changed, message).
    """
    if not config_path.exists() or delay_ms < 0:
        return False, ""
    import re
    line_re = re.compile(r'(\s*)<repeatDelay>\d+</repeatDelay>')
    try:
        content = config_path.read_text()
        m = line_re.search(content)
        if m:
            if not overwrite:
                return False, "repeatDelay exists and overwrite not enabled"
            content = line_re.sub(rf'\1<repeatDelay>{delay_ms}</repeatDelay>', content)
        else:
            # Insert after <keyboard> opening.
            content = re.sub(r'(<keyboard[^>]*>)', rf'\1\n    <repeatDelay>{delay_ms}</repeatDelay>', content, count=1)
        config_path.write_text(content)
        return True, f"repeatDelay set to {delay_ms} ms"
    except Exception as e:
        return False, f"Could not manage repeatDelay: {e}"


def _labwc_ensure_repeat_rate(config_path: Path, rate: int, overwrite: bool) -> tuple[bool, str]:
    """Manage Labwc's ``<repeatRate>`` keyboard setting (child of ``<keyboard>``).

    *rate* is events per second (0 = no repeat).  *overwrite* controls
    whether an existing element is replaced.

    Returns (changed, message).
    """
    if not config_path.exists() or rate < 0:
        return False, ""
    import re
    line_re = re.compile(r'(\s*)<repeatRate>\d+</repeatRate>')
    try:
        content = config_path.read_text()
        m = line_re.search(content)
        if m:
            if not overwrite:
                return False, "repeatRate exists and overwrite not enabled"
            content = line_re.sub(rf'\1<repeatRate>{rate}</repeatRate>', content)
        else:
            content = re.sub(r'(<keyboard[^>]*>)', rf'\1\n    <repeatRate>{rate}</repeatRate>', content, count=1)
        config_path.write_text(content)
        return True, f"repeatRate set to {rate}"
    except Exception as e:
        return False, f"Could not manage repeatRate: {e}"


def _wayfire_detect_repeat_interval(config_path: Path) -> int:
    """Read ``kb_repeat_rate`` (Hz) from Wayfire's config.

    Returns the rate in events per second (e.g. 40 Hz).  Returns 40
    if not set.
    """
    if not config_path.exists():
        return 40
    import configparser
    try:
        ini = configparser.ConfigParser()
        ini.read(str(config_path))
        val = ini.get("input", "kb_repeat_rate", fallback=None)
        if val is not None:
            hz = int(val)
            if hz > 0:
                return hz
    except Exception:
        pass
    return 40


def _wayfire_detect_repeat_delay(config_path: Path) -> int:
    """Read ``kb_repeat_delay`` from Wayfire's config.

    Returns the delay in milliseconds, or 400 (Wayfire default) if not set.
    """
    if not config_path.exists():
        return 400
    import configparser
    try:
        ini = configparser.ConfigParser()
        ini.read(str(config_path))
        val = ini.get("input", "kb_repeat_delay", fallback=None)
        if val is not None:
            return int(val)
    except Exception:
        pass
    return 400


def _labwc_detect_repeat_delay(config_path: Path) -> int:
    """Read ``<repeatDelay>`` from Labwc's rc.xml.

    Returns the delay in milliseconds, or 600 (Labwc default) if not set.
    """
    if not config_path.exists():
        return 600
    import re
    try:
        content = config_path.read_text()
        m = re.search(r'<repeatDelay>(\d+)</repeatDelay>', content)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return 600


def _labwc_detect_repeat_rate(config_path: Path) -> int:
    """Read ``<repeatRate>`` from Labwc's rc.xml.

    Returns the rate in events/second, or 25 (Labwc default) if not set.
    """
    if not config_path.exists():
        return 25
    import re
    try:
        content = config_path.read_text()
        m = re.search(r'<repeatRate>(\d+)</repeatRate>', content)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return 25


def _labwc_reconfigure():
    """Tell Labwc to reload its config."""
    import subprocess
    try:
        subprocess.run(["labwc", "--reconfigure"], capture_output=True, timeout=5)
    except Exception:
        log.debug("labwc --reconfigure failed (may not be available)")


def _labwc_key_entry(key: str, gdbus_cmd: str, release: bool = False) -> str:
    """Generate a single Labwc keybind XML entry."""
    rel_attr = ' onRelease="yes"' if release else ""
    return (
        f'    <keybind key="{key}"{rel_attr}>\n'
        f'      <action name="Execute" command="{gdbus_cmd}" />\n'
        f'    </keybind>\n'
    )


def _remove_stt_keybinds(content: str) -> str:
    """Remove all <keybind> elements whose <command> contains 'org.sttflow'.

    Works line-by-line, scanning upward from each ``org.sttflow`` to find
    the matching ``<keybind`` opener.  This is more reliable than comment
    markers — it catches orphaned entries even if markers are missing.
    """
    lines = content.split("\n")
    keep = [True] * len(lines)

    # 1. Mark comment lines that reference "stt-flow" for removal.
    for i, l in enumerate(lines):
        s = l.strip()
        if s.startswith("<!--") and "stt-flow" in s:
            keep[i] = False

    # 2. Mark <keybind> blocks that contain "org.sttflow" in their command.
    for i, l in enumerate(lines):
        if "org.sttflow" not in l or not keep[i]:
            continue
        # Walk upward to find the <keybind ...> opener for this command.
        depth = 0
        for j in range(i, -1, -1):
            if "</keybind>" in lines[j]:
                depth += 1
            if "<keybind " in lines[j] or "<keybind>" in lines[j]:
                if depth == 0:
                    # Found the opener — mark everything from j onward for removal.
                    for k in range(j, len(lines)):
                        keep[k] = False
                        if "</keybind>" in lines[k]:
                            break
                    break
                depth -= 1
    return "\n".join(l for i, l in enumerate(lines) if keep[i])


def sync_labwc_bindings(bindings: dict[str, str]) -> tuple[bool, str]:
    """Write all STT-Flow bindings to Labwc's rc.xml.

    Finds existing entries by searching for ``org.sttflow`` in the
    command text, walks up to the enclosing <keybind>, and replaces
    the block.  New entries are inserted before ``</labwc_config>``.

    *bindings* maps action_id to hotkey_string.  The main hotkey
    gets both press and release entries; other actions get press only.
    """
    config_path = _labwc_config_path()

    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        entries = []
        for action_id, hotkey_str in bindings.items():
            key = _to_labwc_key(hotkey_str)
            entries.append(_labwc_key_entry(key, _wayfire_gdbus_cmd(action_id)))

        if not entries:
            return False, "No bindings to write"

        block = "".join(entries)

        if config_path.exists():
            content = config_path.read_text()
            # Remove old stt-flow keybinds, then insert new ones.
            content = _remove_stt_keybinds(content)
            if '</keyboard>' in content:
                content = content.replace('</keyboard>', f'{block}  </keyboard>')
            else:
                content += block
            config_path.write_text(content)
            _labwc_reconfigure()
            return True, ""
        else:
            with config_path.open("w") as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<labwc_config>\n'
                    '  <keyboard>\n'
                    f'{block}'
                    '  </keyboard>\n'
                    '</labwc_config>\n'
                )
            _labwc_reconfigure()
            return True, ""
    except Exception as e:
        return False, f"Could not write {config_path}: {e}"


def _auto_configure_labwc(hotkey: str) -> tuple[bool, str]:
    """Legacy wrapper: writes just the main hotkey to Labwc's rc.xml."""
    return sync_labwc_bindings({"stt_flow_hotkey": hotkey})


class LabwcBackend:
    """Fallback backend for Labwc / Wayfire / wlroots compositors.

    Starts the DBusControlService so that compositor keybindings can
    activate/deactivate dictation via D-Bus.

    *extra_bindings* is a dict mapping action IDs to hotkey strings
    for additional Wayfire bindings (pause, toggle_mode, etc.).
    """

    def __init__(self, on_shortcut=None, hotkey=None, extra_bindings=None,
                 on_action=None, toggle_mode=True, command_xml_path="",
                 labwc_repeat_rate=0, labwc_overwrite_repeat=False,
                 labwc_repeat_delay=-1, labwc_overwrite_repeat_delay=False):
        self._on_shortcut = on_shortcut
        self._on_action = on_action
        self._hotkey = hotkey
        self._extra_bindings = extra_bindings or {}
        self._control = DBusControlService(on_shortcut=on_shortcut,
                                           on_action=on_action)
        self._compositor = detect_compositor()
        if self._compositor == "wayfire":
            self._caps = detect_wayfire_capabilities(command_xml_path)
        elif self._compositor == "labwc":
            # Labwc repeats commands at ~25Hz while held, same effect as Wayfire's repeatable_binding.
            # Caps are refined in start() after writing settings.
            self._caps = {"press": True, "release": True, "repeatable": True, "always": False}
        else:
            self._caps = {}
        self._toggle_mode = toggle_mode
        self._labwc_repeat_rate = labwc_repeat_rate
        self._labwc_overwrite_repeat = labwc_overwrite_repeat
        self._labwc_repeat_delay = labwc_repeat_delay
        self._labwc_overwrite_repeat_delay = labwc_overwrite_repeat_delay
        self._ready = False
        self._error = None

    @property
    def ready(self):
        return self._ready

    @property
    def error(self):
        return self._error

    @property
    def compositor(self):
        return self._compositor

    @property
    def capabilities(self):
        return self._caps

    async def start(self, bus):
        """Register the D-Bus control service and sync Wayfire bindings."""
        await self._control.start(bus)
        comp = self._compositor or "a wlroots-based compositor"
        if self._compositor and self._compositor not in ("labwc", "wayfire"):
            print(
                f"\n  Detected compositor: {self._compositor}.\n"
                "  STT-Flow does not have a native backend for this compositor.\n"
                "  The D-Bus control service is running — you can register shortcuts\n"
                "  manually in your compositor's config.\n"
                "  To keep this from showing again, set in config:\n"
                f'    "wayland_backend": "dbus_only"\n'
            )
        log.debug("Compositor fallback active (detected: %s)", comp)

        if self._compositor == "wayfire":
            log.info("Wayfire capabilities: %s", self._caps)

            # Sync all bindings to Wayfire config.
            all_bindings = dict(self._extra_bindings)
            if self._hotkey:
                all_bindings["stt_flow_hotkey"] = self._hotkey
            if all_bindings:
                use_rep = (not self._toggle_mode
                           and self._caps.get("repeatable")
                           and not self._caps.get("release")
                           and "stt_flow_hotkey" in all_bindings)
                use_rel = (not self._toggle_mode
                           and self._caps.get("release")
                           and "stt_flow_hotkey" in all_bindings)
                ra = {"stt_flow_hotkey"} if use_rep else set()
                rla = {"stt_flow_hotkey"} if use_rel else set()
                ok, msg = sync_wayfire_bindings(
                    all_bindings,
                    repeatable_actions=ra,
                    release_actions=rla,
                )
                if ok:
                    log.info("Wayfire bindings synced (%s)", msg or "ok")
                else:
                    log.warning("Wayfire binding sync: %s", msg)

        if self._compositor == "labwc":
            all_bindings = dict(self._extra_bindings)
            if self._hotkey:
                all_bindings["stt_flow_hotkey"] = self._hotkey
            if all_bindings:
                ok, msg = sync_labwc_bindings(all_bindings)
                if ok:
                    log.info("Labwc bindings synced (%s)", msg or "ok")
                else:
                    log.warning("Labwc binding sync: %s", msg)

            # Handle repeat delay if configured (>= 0 is a deliberate write, -1 = skip).
            if self._labwc_repeat_delay >= 0:
                dd_ok, dd_msg = _labwc_ensure_repeat_delay(
                    _labwc_config_path(),
                    self._labwc_repeat_delay,
                    self._labwc_overwrite_repeat_delay,
                )
                if dd_ok:
                    log.info("Labwc repeatDelay: %s", dd_msg)

            # Handle repeat rate if configured (>= 0 is a deliberate write, -1 = skip).
            if self._labwc_repeat_rate >= 0:
                rr_ok, rr_msg = _labwc_ensure_repeat_rate(
                    _labwc_config_path(),
                    self._labwc_repeat_rate,
                    self._labwc_overwrite_repeat,
                )
                if rr_ok:
                    log.info("Labwc repeatRate: %s", rr_msg)

            # Re-detect caps now that file has been written.
            cfg_path = _labwc_config_path()
            self._caps["labwc_repeat_rate"] = _labwc_detect_repeat_rate(cfg_path)
            self._caps["labwc_repeat_delay"] = _labwc_detect_repeat_delay(cfg_path)

            # Tell Labwc to reload — the user confirmed this is needed.
            _labwc_reconfigure()

        if self._hotkey:
            instructions = config_instructions(self._compositor, self._hotkey)
            log.debug("Hotkey config instructions:\n%s", instructions)
            gdbus_cmd = _wayfire_gdbus_cmd("stt_flow_hotkey")
            log.debug("D-Bus test command: %s", gdbus_cmd)
            print()
        self._ready = True

    async def stop(self):
        await self._control.stop()
        self._ready = False

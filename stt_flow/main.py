import argparse
import logging
import os
import platform
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from .hotkey import _detect_backend as _detect_hk_backend, create_listener, Key

from . import config as cfg_module
from .dispatcher import Dispatcher
from .history import HistoryLogger
from .llm_clients import create_llm_client
from .prompts import DEFAULT_CLEANUP_SLUG, PromptRegistry
from .paste import paste_at_cursor, paste_at_cursor_with_preserve
from .recorder import AudioRecorder, has_c, C_PROFILE, FAKE_MIC_INDEX, FAKE_MIC_NAME
from .hotkey._input_helpers import read_single_key, fallback_typed
from . import install_portaudio as _install_portaudio
from . import inspect_system as _inspect_system

logger = logging.getLogger("stt-flow")

_recording = False
_processing = False
_recorder: AudioRecorder | None = None
_dispatcher: Dispatcher | None = None
_paused = False
_toggle_mode = False
_main_key: str | None = None
_main_key_down = False
_req_mods: set[str] = set()
_held_mods: set[str] = set()
_cfg: dict = {}
_paste_fn = paste_at_cursor
_paste_method = "auto"
_linux_type_backend: str | None = None
_clipboard_free = True
_clipboard_delay = 0.05
_paste_enabled = True
_min_audio_bytes = 4096
_shutdown = False

_llm_active = False
_prompt_registry: PromptRegistry | None = None
_active_prompt_name: str = "clean_up_stt_flow_default"
_prompt_names: list[str] = []
_f8_down = False
_f9_down = False
_recording_paused = False
_history_logger: HistoryLogger | None = None
_device_name: str = ""
_verbosity = 0
_registered_action_ids: set[str] | None = None  # None = all, empty set = none, set = only these


# Physical modifier names (left/right specific) — used by _is_mod to
# preserve side identity (e.g. Key.shift_r → "shift_r") for setup mode.
_PHYSICAL_MOD_MAP = {
    "shift_l": "shift_l", "shift_r": "shift_r",
    "ctrl_l": "ctrl_l", "ctrl_r": "ctrl_r",
    "alt_l": "alt_l", "alt_r": "alt_r",
    "cmd_l": "cmd_l", "cmd_r": "cmd_r",
}

_MOD_MAP = {
    "ctrl": "ctrl", "ctrl_l": "ctrl", "ctrl_r": "ctrl",
    "shift": "shift", "shift_l": "shift", "shift_r": "shift",
    "alt": "alt", "alt_l": "alt", "alt_r": "alt",
    "option": "alt",
    "opt": "alt",
    "cmd": "cmd", "cmd_l": "cmd", "cmd_r": "cmd",
    "command": "cmd",
    "meta": "cmd",
    "win": "cmd",
    "windows": "cmd",
}

# Normalize main-key names so aliased keys work across backends.
# Key name → canonical name used by platform keycode tables.
_KEY_ALIASES = {
    "help": "insert",       # same physical key (0x72) on macOS
}


_configured_hk_backend: str | None = None
_configured_hk_display: str | None = None


def _setup_hotkey(cfg: dict):
    global _main_key, _req_mods, _configured_hk_backend, _configured_hk_display
    raw = cfg["hotkey"]
    # Strip stored tags, e.g. "vk_192 [display:'\"] [windows]" → "vk_192"
    _configured_hk_backend = None
    _configured_hk_display = None
    while " [" in raw and raw.endswith("]"):
        raw, _, tag = raw.rpartition(" [")
        tag = tag.rstrip("]")
        if tag.startswith("display:"):
            _configured_hk_display = tag[len("display:"):]
        else:
            _configured_hk_backend = tag
    parts = raw.lower().replace(" ", "").split("+")
    _req_mods = set()
    _main_key = None
    for p in parts:
        stripped = p.strip("<>")
        canon = _MOD_MAP.get(stripped)
        if canon:
            _req_mods.add(canon)
        else:
            _main_key = _KEY_ALIASES.get(stripped, stripped)

_pause_key: str | None = None
_pause_mods: set[str] = set()


def _setup_pause_key(cfg: dict):
    global _pause_key, _pause_mods
    raw = cfg["pause_key"].lower().replace(" ", "")
    parts = raw.split("+")
    _pause_mods = set()
    _pause_key = None
    for p in parts:
        stripped = p.strip("<>")
        canon = _MOD_MAP.get(stripped)
        if canon:
            _pause_mods.add(canon)
        else:
            _pause_key = _KEY_ALIASES.get(stripped, stripped)


def _detect_hotkey(timeout: float = 10, settle_sec: float = 0.15,
                   backend: str | None = None,
                   use_portal_editor: bool = False,
                   extra_bindings: dict | None = None,
                   portal_editor_timeout: float | None = None) -> str | None:
    """Wait for the user to press a hotkey combination, then return it as a
    config string like ``<ctrl>+<shift>+space``.

    The returned string may include a ``[display: …]`` tag with a
    human-readable name captured from the key object.

    On Wayland, delegates to capture_hotkey() which by default uses
    terminal-based capture.  Pass *use_portal_editor* = True to prefer
    the portal v2 native shortcut editor when available.
    """
    from .hotkey import create_listener as _create_listener, _detect_backend
    import threading

    # Wayland needs a different approach: portal ConfigureShortcuts,
    # terminal capture, or typed input.
    active = backend or _detect_backend()
    if active == "wayland":
        try:
            from .hotkey._wayland import _capture_hotkey
            return _capture_hotkey(
                timeout=portal_editor_timeout if portal_editor_timeout is not None else timeout,
                use_portal_editor=use_portal_editor,
                extra_bindings=extra_bindings,
            )
        except Exception:
            pass

    held: set[str] = set()
    settled = threading.Event()
    result: list[str] = []
    display_name: str | None = None
    lock = threading.Lock()
    settle_timer: threading.Timer | None = None
    _pending_main: str | None = None

    def _settle():
        """Called after the settling window — commit the detected combo."""
        with lock:
            if _pending_main is not None:
                parts = [f"<{m}>" for m in sorted(held)]
                parts.append(_pending_main)
                raw = "+".join(parts)
                if display_name:
                    raw += f" [display:{display_name}]"
                result.append(raw)
                settled.set()
                logger.info("_settle fired: %s", raw)

    def _restart_settle():
        nonlocal settle_timer
        if settle_timer is not None:
            settle_timer.cancel()
        # Clear any previous settle so a modifier that arrives late
        # re-opens the window instead of the caller seeing a stale result.
        settled.clear()
        result.clear()
        settle_timer = threading.Timer(settle_sec, _settle)
        settle_timer.start()

    def _key_display(key) -> str | None:
        c = getattr(key, "char", None)
        if c and isinstance(c, str) and len(c) == 1:
            if c in ("[", "]"):
                return None
            return c
        n = getattr(key, "name", None)
        if n and not n.startswith("vk_"):
            return n
        return None

    def on_key(key, is_press, state, keycode):
        """Setup-mode callback with full X11 event info.

        Reads modifier flags directly from event state rather than
        relying on separate modifier press/release events.
        """
        nonlocal _pending_main, settle_timer, display_name
        with lock:
            if is_press:
                # Import modifier state from the X11 event.
                if state & 1:
                    held.add("shift")
                if state & 4:
                    held.add("ctrl")
                if state & 8:
                    held.add("alt")
                if state & 64:
                    held.add("cmd")
                m = _is_mod(key)
                if m:
                    # If this is a physical (left/right) modifier, use the
                    # physical name (e.g. "shift_r") instead of the generic
                    # one from state bits, to build a precise hotkey string.
                    name = getattr(key, "name", None)
                    if name:
                        phys = _PHYSICAL_MOD_MAP.get(name.lower())
                        if phys:
                            held.discard(m)
                            m = phys
                    held.add(m)
                    if _pending_main is not None:
                        _restart_settle()
                else:
                    try:
                        k = _key_name(key).lower()
                    except Exception:
                        return
                    if k:
                        if settle_timer is not None:
                            settle_timer.cancel()
                        _pending_main = k
                        display_name = _key_display(key)
                        _restart_settle()
                # Clean up: if a physical modifier is present, remove the
                # corresponding generic that may have been re-added by state
                # bits from a subsequent non-modifier key event (e.g. the
                # trigger key D still has ShiftMask in event.state).
                for phys_name, base in (("shift_l", "shift"), ("shift_r", "shift"),
                                        ("ctrl_l", "ctrl"), ("ctrl_r", "ctrl"),
                                        ("alt_l", "alt"), ("alt_r", "alt"),
                                        ("cmd_l", "cmd"), ("cmd_r", "cmd")):
                    if phys_name in held and base in held:
                        held.discard(base)
            else:
                m = _is_mod(key)
                if m:
                    held.discard(m)
                    # If the held set was upgraded to a physical modifier name,
                    # also discard the generic fallback to be safe.
                    name = getattr(key, "name", None)
                    if name:
                        phys = _PHYSICAL_MOD_MAP.get(name.lower())
                        if phys:
                            held.discard(phys)

    def on_release(key):
        m = _is_mod(key)
        if m:
            with lock:
                held.discard(m)
                name = getattr(key, "name", None)
                if name:
                    phys = _PHYSICAL_MOD_MAP.get(name.lower())
                    if phys:
                        held.discard(phys)

    # For non-X11 backends (Windows, macOS, pynput) wrap on_key into on_press.
    def _on_press_wrapper(key):
        on_key(key, True, 0, 0)
    listener = _create_listener(on_key=on_key, on_press=_on_press_wrapper, on_release=on_release, backend=backend, setup_mode=True)
    listener.start()

    print(f"Press the desired hotkey combination (timeout: {timeout}s)...")
    try:
        if not settled.wait(timeout=timeout):
            with lock:
                logger.info("_detect_hotkey: timeout")
                if settle_timer is not None:
                    settle_timer.cancel()
            listener.stop()
            if not listener.wait_stopped(timeout=5.0):
                logger.warning("_detect_hotkey: listener did not stop within 5s, continuing")
            print("No key pressed within timeout.")
            return None
    except KeyboardInterrupt:
        print("\nCancelled.")
        listener.stop()
        listener.wait_stopped(timeout=5.0)
        return None

    logger.debug("_detect_hotkey: settled.wait() returned True")

    with lock:
        if settle_timer is not None:
            settle_timer.cancel()
    listener.stop()
    if not listener.wait_stopped(timeout=5.0):
        logger.warning("_detect_hotkey: listener did not stop within 5s, continuing")
    detected = result[0] if result else None

    # Flush any leftover input buffer before showing confirmation.
    _flush_stdin()

    # Confirmation loop (same pattern as Wayland terminal capture).
    while detected is not None:
        sys.stdout.write(f"\n  Detected: {detected} [{active}]\n")
        sys.stdout.write("  (Note: Ctrl+I = Tab, Ctrl+M = Enter, etc.\n")
        sys.stdout.write("   Use [M]anual if the combo looks wrong.)\n")
        sys.stdout.write("  [Enter] Accept  [R]etry  [M]anual  [C]ancel\n  ")
        sys.stdout.flush()
        try:
            choice = read_single_key()
        except (KeyboardInterrupt, EOFError):
            print("\nExiting.")
            sys.exit(0)
        if not choice or choice == "\n" or choice == "\r":
            return detected
        if choice == "r":
            result.clear()
            settled.clear()
            listener.stop()
            listener = _create_listener(on_key=on_key, on_release=on_release, backend=backend, setup_mode=True)
            listener.start()
            print(f"Press the desired hotkey combination (timeout: {timeout}s)...")
            try:
                if not settled.wait(timeout=timeout):
                    print("No key pressed within timeout.")
                    return None
            except KeyboardInterrupt:
                print("\nCancelled.")
                return None
            with lock:
                detected = result[0] if result else None
            continue
        if choice == "m":
            print()
            return fallback_typed()
        if choice == "c":
            print("\n  Hotkey setup cancelled.")
            sys.exit(0)

    return None


def _is_mod(key) -> str | None:
    """Return the generic modifier name for a key, or None.

    Always returns the generic base (e.g. 'shift' for both Key.shift
    and Key.shift_r) so runtime modifier tracking in _held_mods is
    unambiguous.  Physical-modifier identity is handled separately
    in _detect_hotkey for hotkey-string construction.
    """
    k = str(key).lower()
    for alias, canon in _MOD_MAP.items():
        if alias in k:
            return canon
    return None


def _is_action_registered(action_id: str) -> bool:
    """Check if a shortcut action is in the registered set (always true if unset)."""
    return _registered_action_ids is None or action_id in _registered_action_ids


def _clear_held_mods():
    global _main_key_down
    _held_mods.clear()
    _main_key_down = False


def _stop_and_process():
    global _recording, _processing, _recorder, _recording_paused, _wayland_last_event
    if not _recording or not _recorder:
        return
    logger.info("Recording stopped — processing")
    logger.debug("  gap=%.0fms", (time.monotonic() - _wayland_last_event) * 1000)
    _recording = False
    _recording_paused = False
    _processing = True
    _clear_held_mods()
    try:
        audio = _recorder.stop()
    except Exception:
        _log.exception("Failed to stop recorder")
        _processing = False
        return
    threading.Thread(target=_process_audio, args=(audio,), daemon=True).start()


def on_press(key):
    global _paused, _recording, _processing, _recorder, _toggle_mode, _main_key_down, _llm_active, _recording_paused
    global _f8_down, _f9_down

    if _verbosity >= 2:
        logger.debug("on_press: %s  _held_mods=%s  _main_key_down=%s", key, _held_mods, _main_key_down)

    try:
        if key == Key.f6 and _main_key != "f6" and _is_action_registered("stt_flow_pause"):
            _paused = not _paused
            logger.info("Paused: %s", _paused)
            return True
        if key == Key.f7 and _main_key != "f7" and _is_action_registered("stt_flow_toggle_mode"):
            _toggle_mode = not _toggle_mode
            logger.info("Toggle mode: %s", _toggle_mode)
            return True
    except Exception:
        pass

    if _paused:
        logger.debug("on_press: paused — ignoring %s", key)
        return
    m = _is_mod(key)
    if m:
        _held_mods.add(m)
        # If the main key was pressed first (before modifiers arrived),
        # re-check the combo now without resetting _main_key_down.
        if _main_key_down and _req_mods.issubset(_held_mods) and not _recording:
            _start_recording()
        return

    try:
        k = _key_name(key).lower()
    except Exception:
        return

    if _verbosity >= 2:
        logger.debug("on_press: k=%r _main_key=%r  held=%s  needed=%s",
                     k, _main_key, _held_mods, _req_mods)

    if k == "f8" and _main_key != "f8" and _is_action_registered("stt_flow_llm_prompt_switch_left"):
        if _f9_down:
            _refresh_prompts()
        else:
            _f8_down = True
            _cycle_prompt(-1)
        return True
    if k == "f9" and _main_key != "f9" and _is_action_registered("stt_flow_llm_prompt_switch_right"):
        if _f8_down:
            _refresh_prompts()
        else:
            _f9_down = True
            _cycle_prompt(1)
        return True
    if k == "f10" and _main_key != "f10" and _is_action_registered("stt_flow_toggle_llm"):
        if not _llm_active and _dispatcher is not None and not _dispatcher.llm_enabled:
            client = create_llm_client(_cfg)
            _dispatcher.enable_llm(client)
        _llm_active = not _llm_active
        logger.info("LLM: %s", "ON" if _llm_active else "OFF")
        return True

    if _recording and k == _pause_key and _pause_mods.issubset(_held_mods) and _is_action_registered("stt_flow_pause_recording"):
        paused = _recorder.toggle_pause()
        _recording_paused = paused
        logger.info("Recording %s", "PAUSED" if paused else "RESUMED")
        return True

    if k == _main_key:
        if _req_mods.issubset(_held_mods):
            if _processing:
                logger.debug("on_press: processing — ignoring hotkey")
                return True
            logger.debug("on_press: combo matched, starting recording")
            if _main_key_down:
                return True
            _main_key_down = True
            if _toggle_mode and _recording:
                logger.info("Toggle — stopping recording")
                threading.Thread(target=_stop_and_process, daemon=True).start()
            elif _toggle_mode:
                _start_recording()
            elif not _recording:
                _start_recording()
            return True
        elif _held_mods:
            # Some modifiers held but not all — consume and defer;
            # the next modifier arrival will re-check the combo.
            _main_key_down = True
            return True
        # No modifiers at all — plain press, let it through.

    # A non-hotkey key was pressed — cancel any deferred main key.
    _main_key_down = False


def on_release(key):
    global _paused, _main_key_down, _f8_down, _f9_down

    m = _is_mod(key)
    if m:
        _held_mods.discard(m)
        return

    try:
        k = _key_name(key).lower()
    except Exception:
        return

    if k == _main_key:
        _main_key_down = False

    if k == "f8":
        _f8_down = False
    if k == "f9":
        _f9_down = False

    # Always stop recording on main key release in push-to-talk mode.
    # Pause should only block new starts, not stops (otherwise F6 during
    # recording orphans the capture).
    if k == _main_key and _recording and not _toggle_mode:
        _stop_and_process()
        return

    if _paused:
        logger.debug("on_release: paused — ignoring %s", key)
        return
    if _processing:
        logger.debug("on_release: processing — ignoring %s", key)
        return


def _wayland_stop_repeat_timer():
    """Cancel the repeat timer and stop recording."""
    global _wayland_repeat_timer, _wayland_repeat_gen, _recording
    if _wayland_repeat_timer:
        _wayland_repeat_timer.cancel()
        _wayland_repeat_timer = None
    if _recording:
        _stop_and_process()


def _wayland_arm_repeat_timer(delay_ms: float):
    """Arm the repeat-detection timer."""
    global _wayland_repeat_timer, _wayland_repeat_gen
    _wayland_repeat_gen += 1
    gen = _wayland_repeat_gen
    if _wayland_repeat_timer:
        _wayland_repeat_timer.cancel()
    _wayland_repeat_timer = threading.Timer(
        delay_ms / 1000.0,
        lambda g=gen: _wayland_repeat_timeout(g),
    )
    _wayland_repeat_timer.start()


def _wayland_repeat_timeout(gen: int):
    """Timer fired — key was released (no repeat arrived in time)."""
    global _wayland_repeat_gen, _wayland_repeat_timer
    if gen != _wayland_repeat_gen:
        return
    _wayland_repeat_timer = None
    if _recording:
        _stop_and_process()


def on_wayland_shortcut(activated: bool):
    """Wayland portal shortcut activation/deactivation.

    In toggle mode: standard press-once behaviour.
    In PTT mode (no portal): uses repeatable binding heartbeat to
    detect key release via timing.
    """
    global _recording, _main_key_down, _held_mods, _toggle_mode, _processing, _paused
    global _wayland_repeat_timer, _wayland_repeat_gen, _wayland_last_toggle, _wayland_last_event
    global _wayland_repeat_initial_ms
    if _paused:
        return
    if not activated:
        if _recording and not _toggle_mode:
            _stop_and_process()
        return
    if _processing:
        return
    _clear_held_mods()
    if _toggle_mode:
        now = time.monotonic()
        gap = now - _wayland_last_event if _wayland_last_event > 0 else 999999
        _wayland_last_event = now
        rate = _wayland_repeat_rate_hz if _wayland_repeat_rate_hz > 0 else 25
        loggaps = f"gap={gap*1000:.0f}ms"
        if rate > 0 and gap < 999999:
            expected = 1.0 / rate
            margin = (max(0.02, expected * 0.2) if _wayland_debounce_tolerance_ms < 0
                      else _wayland_debounce_tolerance_ms / 1000.0)
            initial_delay_s = _wayland_repeat_initial_ms / 1000.0
            near_initial = abs(gap - initial_delay_s) < max(0.05, initial_delay_s * 0.1)
            near_repeat = abs(gap - expected) < margin
            loggaps += f"  exp={expected*1000:.0f}ms init={initial_delay_s*1000:.0f}ms  near_init={near_initial} near_rep={near_repeat}"
            if near_initial or near_repeat:
                logger.debug("Toggle ignore (auto-repeat)  %s", loggaps)
                return
        logger.debug("Toggle accept (genuine press)  %s", loggaps)
        _wayland_last_toggle = now
        if _recording:
            threading.Thread(target=_stop_and_process, daemon=True).start()
        else:
            _start_recording()
    else:
        # PTT mode.
        if _wayland_caps.get("release"):
            # Native press/release — no timer needed.
            if not _recording:
                _start_recording()
        else:
            # Heartbeat mode: use keyboard repeats to detect release.
            _wayland_last_event = time.monotonic()
            if not _recording:
                _start_recording()
                _wayland_arm_repeat_timer(_wayland_repeat_initial_ms)
            else:
                _wayland_arm_repeat_timer((1000 // _wayland_repeat_rate_hz) + _wayland_repeat_margin_ms)


_wayland_pending_timer: threading.Timer | None = None
_wayland_pending_action: str | None = None
_wayland_chord_window = 0.15  # seconds, overridden from config at startup
_wayland_repeat_timer: threading.Timer | None = None
_wayland_repeat_gen = 0
_wayland_repeat_initial_ms = 400
_wayland_repeat_rate_hz = 25
_wayland_repeat_margin_ms = 60
_wayland_debounce_tolerance_ms = -1  # override for toggle-mode margin (ms), -1 = auto
_wayland_caps: dict = {}
_wayland_listener: object | None = None
_wayland_pause_key = ""
_wayland_labwc_margin_ms = 50
_wayland_last_toggle = 0.0
_wayland_last_event = 0.0
_wayland_debounce_ms = 200


def _cycle_left_chord():
    """Cycle left with chord detection — F8+F9 pressed close together reloads."""
    global _wayland_pending_timer, _wayland_pending_action
    if _wayland_pending_action == "cycle_prompt_right":
        if _wayland_pending_timer:
            _wayland_pending_timer.cancel()
        _wayland_pending_timer = None
        _wayland_pending_action = None
        _refresh_prompts()
        logger.info("Chord detected: reload prompts")
        return
    _wayland_pending_action = "cycle_prompt_left"
    if _wayland_pending_timer:
        _wayland_pending_timer.cancel()
    _wayland_pending_timer = threading.Timer(
        _wayland_chord_window,
        lambda: _fire_cycle(-1),
    )
    _wayland_pending_timer.start()


def _cycle_right_chord():
    """Cycle right with chord detection."""
    global _wayland_pending_timer, _wayland_pending_action
    if _wayland_pending_action == "cycle_prompt_left":
        if _wayland_pending_timer:
            _wayland_pending_timer.cancel()
        _wayland_pending_timer = None
        _wayland_pending_action = None
        _refresh_prompts()
        logger.info("Chord detected: reload prompts")
        return
    _wayland_pending_action = "cycle_prompt_right"
    if _wayland_pending_timer:
        _wayland_pending_timer.cancel()
    _wayland_pending_timer = threading.Timer(
        _wayland_chord_window,
        lambda: _fire_cycle(1),
    )
    _wayland_pending_timer.start()


def _fire_cycle(direction: int):
    """Timer callback: execute the originally intended prompt cycle."""
    global _wayland_pending_timer, _wayland_pending_action
    _wayland_pending_timer = None
    _wayland_pending_action = None
    _cycle_prompt(direction)


# Assigned at startup — either chord or simple implementation.
_wayland_cycle_left = _cycle_left_chord
_wayland_cycle_right = _cycle_right_chord


def on_wayland_action(action: str):
    """Dispatch an action from the Wayland compositor binding."""
    global _paused, _toggle_mode, _llm_active, _f8_down, _f9_down, _dispatcher
    global _recording, _recorder, _recording_paused
    global _cfg

    if action == "pause":
        _paused = not _paused
        logger.info("Listener paused: %s", _paused)
        # Remove / re-add the main hotkey in the portal so the key is
        # released for other apps while paused.
        if _wayland_listener is not None:
            _wayland_listener.set_hotkey_active(not _paused)
        # Also toggle the Wayfire binding (compositor fallback path).
        try:
            from .hotkey.wayland.labwc import set_wayfire_hotkey_active
            if _paused:
                set_wayfire_hotkey_active(False, None)
            else:
                raw = _cfg.get("hotkey", "")
                use_rep = (not _toggle_mode and _wayland_caps.get("repeatable"))
                set_wayfire_hotkey_active(True, raw, use_repeatable=use_rep)
        except Exception:
            logger.debug("Failed to toggle wayfire hotkey binding", exc_info=True)

    elif action == "pause_recording":
        if not _toggle_mode:
            # The binding is removed in PTT mode — this shouldn't fire.
            logger.debug("Pause recording ignored — PTT mode active")
            return
        if _recording and _recorder:
            paused = _recorder.toggle_pause()
            _recording_paused = paused
            logger.info("Recording %s", "PAUSED" if paused else "RESUMED")

    elif action == "toggle_mode":
        if _paused:
            return
        if not _wayland_caps.get("repeatable") and not _wayland_caps.get("release"):
            logger.info("Toggle mode switching unavailable (no repeatable/release binding support)")
            return
        # Check that repeats are available when switching to PTT mode.
        if _toggle_mode and _wayland_caps.get("labwc_repeat_rate", 25) == 0:
            logger.info("Cannot switch to PTT — Labwc repeatRate is 0 (no repeats). Use toggle mode or enable repeats.")
            return
        _toggle_mode = not _toggle_mode
        logger.info("Toggle mode: %s", _toggle_mode)
        # Re-build the full binding dict and re-sync compositor config.
        try:
            from .hotkey.wayland.labwc import sync_wayfire_bindings, sync_labwc_bindings, detect_compositor

            _bindings = {}
            # Fixed function-key actions.
            for _action, _key in (("stt_flow_pause", "f6"),
                                  ("stt_flow_toggle_mode", "f7"),
                                  ("stt_flow_llm_prompt_switch_left", "f8"),
                                  ("stt_flow_llm_prompt_switch_right", "f9"),
                                  ("stt_flow_toggle_llm", "f10")):
                _bindings[_action] = _key
            # Reload prompts (F11, configured).
            if _cfg.get("wayland_prompt_reload_key"):
                _bindings["stt_flow_reload_llm_prompts"] = _cfg["wayland_prompt_reload_key"]
            # Pause recording (only in toggle mode).
            logger.debug("pause_key=%r toggle=%s", _wayland_pause_key, _toggle_mode)
            if _toggle_mode and _wayland_pause_key:
                _bindings["stt_flow_pause_recording"] = _wayland_pause_key
            # Main hotkey.
            raw_hk = _cfg.get("hotkey", "")
            if raw_hk:
                _bindings["stt_flow_hotkey"] = raw_hk

            comp = detect_compositor()
            if comp == "wayfire":
                use_rep = not _toggle_mode and _wayland_caps.get("repeatable") and not _wayland_caps.get("release")
                use_rel = not _toggle_mode and _wayland_caps.get("release")
                ra = {"stt_flow_hotkey"} if use_rep else set()
                rla = {"stt_flow_hotkey"} if use_rel else set()
                sync_wayfire_bindings(_bindings, repeatable_actions=ra, release_actions=rla)
            elif comp == "labwc":
                sync_labwc_bindings(_bindings)
            # Re-sync GNOME backend if active.
            if _wayland_listener is not None:
                _wayland_listener.resync(extra_bindings=_bindings, toggle_mode=_toggle_mode)
        except Exception:
            pass
        except Exception:
            logger.debug("Failed to swap binding prefix", exc_info=True)
        # If switching to toggle mode, cancel any active repeat timer.
        if _toggle_mode:
            _wayland_stop_repeat_timer()

    elif action in ("cycle_prompt_left", "cycle_prompt_right",
                    "llm_prompt_switch_left", "llm_prompt_switch_right"):
        if _paused:
            return
        if action in ("cycle_prompt_left", "llm_prompt_switch_left"):
            _wayland_cycle_left()
        else:
            _wayland_cycle_right()

    elif action == "toggle_llm":
        if _paused:
            return
        if not _llm_active and _dispatcher is not None and not _dispatcher.llm_enabled:
            from .llm_clients import create_llm_client
            client = create_llm_client(_cfg)
            _dispatcher.enable_llm(client)
        _llm_active = not _llm_active
        logger.info("LLM: %s", "ON" if _llm_active else "OFF")

    elif action == "reload_prompts":
        if _paused:
            return
        _refresh_prompts()

    else:
        logger.debug("Unknown Wayland action: %s", action)


def _key_name(key) -> str:
    if hasattr(key, "char") and key.char:
        return key.char
    if hasattr(key, "name"):
        return key.name
    return str(key)


def _start_recording():
    global _recording, _recorder, _recording_paused
    if _recording:
        return
    logger.info("Hotkey pressed — starting recording")
    _held_mods.clear()
    _recording = True
    _recording_paused = False
    _recorder.start()


def _process_audio(audio_bytes: bytes):
    global _dispatcher, _processing, _min_audio_bytes, _history_logger
    if len(audio_bytes) < _min_audio_bytes:
        logger.info("Audio too short, skipping")
        _processing = False
        return
    raw_transcript = ""
    llm_text = None
    llm_metadata = None
    try:
        t0 = time.time()
        text = _dispatcher.transcribe(audio_bytes)
        raw_transcript = text
        elapsed = time.time() - t0
        _tlen = _cfg.get("transcript_display_length", 80)
        if _tlen != 0:
            logger.info("Transcribed (%.1fs): %s", elapsed, text if _tlen < 0 else text[:_tlen])

        if text.strip():
            if _dispatcher.llm_enabled and _llm_active:
                logger.info("Sending to LLM for cleanup ...")
                prompt_config = _prompt_registry.get(_active_prompt_name)
                llm_client = getattr(_dispatcher, "_llm_client", None)
                if prompt_config and llm_client:
                    llm_metadata = {
                        "model": prompt_config.model or llm_client.model,
                        "temperature": prompt_config.temperature,
                        "max_tokens": prompt_config.max_tokens,
                        "system_prompt": prompt_config.system_prompt,
                        "user_template": prompt_config.user_template,
                        "endpoint": getattr(llm_client, "_endpoint", ""),
                    }
                text = _dispatcher.clean(text, prompt_config)
                llm_text = text
                _tlen2 = _cfg.get("transcript_display_length", 80)
                if _tlen2 != 0:
                    logger.info("Cleaned: %s", text if _tlen2 < 0 else text[:_tlen2])

            if _paste_enabled:
                _paste_fn(text, method=_paste_method, clipboard_free=_clipboard_free, delay=_clipboard_delay,
                          linux_type_backend=_linux_type_backend)
                logger.info("Pasted at cursor")
            else:
                _tlen3 = _cfg.get("transcript_display_length", 80)
                if _tlen3 != 0:
                    logger.info("Paste disabled — text captured: %s", text if _tlen3 < 0 else text[:_tlen3])

            if _history_logger:
                mic_info = {"device_name": _device_name}
                if _recorder:
                    mic_info.update({
                        "channels": _recorder.channels,
                        "device_rate": getattr(_recorder, "_actual_rate", ""),
                        "target_rate": getattr(_recorder, "_target_rate", ""),
                    })
                _history_logger.save_async(
                    audio_bytes=audio_bytes,
                    raw_transcript=raw_transcript,
                    stt_url=getattr(_dispatcher, "stt_url", ""),
                    mic_info=mic_info,
                    llm_text=llm_text,
                    llm_metadata=llm_metadata,
                )
        else:
            logger.info("No speech detected")
    except Exception as e:
        logger.error("Processing failed: %s", e)
    finally:
        _processing = False


def _cycle_prompt(direction: int):
    global _active_prompt_name
    total = len(_prompt_names)
    if not total:
        logger.debug("Prompt cycle: no prompts defined")
        return
    try:
        idx = _prompt_names.index(_active_prompt_name)
    except ValueError:
        idx = -1
    idx = (idx + direction) % total
    _active_prompt_name = _prompt_names[idx]
    cfg = _prompt_registry.get(_active_prompt_name)
    display = cfg.name if cfg else _active_prompt_name
    logger.info("Prompt: %s  (%d of %d)", display, idx + 1, total)


def _refresh_prompts():
    global _prompt_names, _active_prompt_name
    _prompt_names = [p.slug for p in _prompt_registry.list()]
    if _active_prompt_name not in _prompt_names:
        _active_prompt_name = _prompt_names[0] if _prompt_names else DEFAULT_CLEANUP_SLUG
    display_names = []
    for s in _prompt_names:
        c = _prompt_registry.get(s)
        display_names.append(c.name if c else s)
    logger.info("Prompts refreshed: %s", display_names)


def _build_extra_bindings(cfg: dict) -> dict:
    """Build the standard set of extra portal bindings from config."""
    bindings = {
        "stt_flow_pause": "f6",
        "stt_flow_toggle_mode": "f7",
        "stt_flow_llm_prompt_switch_left": "f8",
        "stt_flow_llm_prompt_switch_right": "f9",
        "stt_flow_toggle_llm": "f10",
    }
    pause_key = cfg.get("pause_key", "")
    if pause_key:
        bindings["stt_flow_pause_recording"] = pause_key
    reload_key = cfg.get("wayland_prompt_reload_key", "")
    if reload_key:
        bindings["stt_flow_reload_llm_prompts"] = reload_key
    registered = cfg.get("registered_shortcuts", [])
    if registered:
        bindings = {k: v for k, v in bindings.items() if k in registered}
    return bindings


def _resolve_device(name: str, index: int | None) -> int | None:
    if name and index is not None:
        logger.error(
            "Both device_name and device_index are set in config. "
            "Remove one to avoid conflicts."
        )
        sys.exit(1)
    if not name:
        return index
    # Fake-mic sentinel name → return the sentinel index directly.
    if name == FAKE_MIC_NAME:
        return FAKE_MIC_INDEX
    try:
        import sounddevice as sd
        devices = sd.query_devices()
        matches = []
        hostapis = sd.query_hostapis()
        for i, info in enumerate(devices):
            if info["max_input_channels"] == 0:
                continue
            ha = hostapis[info["hostapi"]]["name"]
            formatted = f"{info['name']}  [{ha}]"
            if name.lower() in info["name"].lower() or name.lower() in formatted.lower():
                matches.append((i, info["name"], ha))
        if len(matches) > 1:
            lines = "\n".join(f"  {i}: {n}  [{ha}]" for i, n, ha in matches)
            logger.error(
                "Multiple devices matched '%s'. Be more specific in device_name, "
                "or remove device_name and use device_index instead:\n%s",
                name, lines,
            )
            sys.exit(1)
        if len(matches) == 1:
            i, n, ha = matches[0]
            return i
        # Device not found — log available inputs and let interactive picker handle it
        try:
            all_devs = sd.query_devices()
            hostapis = sd.query_hostapis()
            logger.error(
                "Device name '%s' not found. Available input devices:",
                name,
            )
            for d in all_devs:
                if d["max_input_channels"] > 0:
                    ha = hostapis[d["hostapi"]]["name"]
                    logger.error("  %d: %s  [%s]", d["index"], d["name"], ha)
        except Exception:
            logger.error("Device name '%s' not found.", name)
        return None
    except Exception as e:
        logger.error("Device lookup failed: %s", e)
        sys.exit(1)


_original_getaddrinfo = socket.getaddrinfo


def _select_device_interactive() -> tuple[str, int] | None:
    """List input devices, let user pick one.
    Returns (device_name, device_index) or None if cancelled.
    """
    import sounddevice as sd
    devices = sd.query_devices()
    hostapis = sd.query_hostapis()
    inputs = []
    for i, info in enumerate(devices):
        if info["max_input_channels"] > 0:
            ha = hostapis[info["hostapi"]]["name"]
            inputs.append((i, info["name"], ha, info["default_samplerate"]))
    # Always offer a fake/test microphone option.
    inputs.append((FAKE_MIC_INDEX, FAKE_MIC_NAME, "test", 16000))
    print("  Available microphones:")
    for idx, name, ha, sr in inputs:
        print(f"    {idx}: {name}  [{ha}]  {sr:.0f} Hz")
    print()
    while True:
        try:
            choice = input("  Select a device number, or press Enter to exit: ").strip()
            if not choice:
                return None
            choice_idx = int(choice)
            for idx, name, ha, sr in inputs:
                if idx == choice_idx:
                    print(f"  Selected: {name}")
                    return (name, idx)
            print(f"  Invalid selection.")
        except (ValueError, EOFError):
            print("  Invalid selection.")


def _open_folder(path: str | Path):
    p = Path(path).resolve()
    if not p.exists():
        print(f"Folder does not exist: {p}")
        sys.exit(1)
    if sys.platform == "win32":
        os.startfile(str(p))
    elif sys.platform == "darwin":
        subprocess.run(["open", str(p)], check=True)
    else:
        subprocess.run(["xdg-open", str(p)], check=True)
    print(f"Opened: {p}")


def _apply_ip_stack(preference: str):
    if not preference:
        socket.getaddrinfo = _original_getaddrinfo
        return
    forced = socket.AF_INET if preference == "ipv4" else socket.AF_INET6
    def _patched(host, port, family=0, type=0, proto=0, flags=0):
        return _original_getaddrinfo(host, port, forced, type, proto, flags)
    socket.getaddrinfo = _patched


def _resolve_stt_response_format(cfg: dict) -> str:
    file_path = cfg["stt_response_format_file"]
    if file_path:
        p = Path(file_path).expanduser().resolve()
        fmt = p.read_text(encoding="utf-8").strip()
    else:
        fmt = cfg["stt_response_format"]
    if not fmt:
        return "text"
    # ``"."`` is a user-friendly way to say "the whole response IS the text"
    if fmt == ".":
        return ""
    return fmt


def _print_restart_instructions(compositor: str):
    if compositor == "wayfire":
        print("  Wayfire reloads automatically — the binding is active now.")
    elif compositor == "labwc":
        print("  Reload Labwc config:")
        print("    labwc --reconfigure")
    else:
        print(f"  Restart {compositor} to apply.")


def main():
    global _dispatcher
    _start_time = time.time()

    # --probe-speedup is called as a subprocess from _load_c_lib() to
    # verify a speedup library works on this CPU.
    if len(sys.argv) == 3 and sys.argv[1] == "--probe-speedup":
        from ._probe_speedup import probe
        sys.exit(0 if probe(sys.argv[2]) else 1)

    parser = argparse.ArgumentParser(prog="stt-flow")
    parser.add_argument("--microphone", type=str, choices=["clear", "select", "test", "list", "info"],
                        help="Microphone actions: clear=reset config, select=pick from list, test=record 3s, list=show devices, info=show current")
    parser.add_argument("--list-devices", action="store_true", help="List audio input devices and exit")
    parser.add_argument("--device-info", type=int, help="Show detailed info for a specific device index")
    parser.add_argument("--test-mic", type=int, nargs="?", const=-1, default=None,
                        help="Record 3 seconds to test_recording.wav (optionally specify device index)")
    parser.add_argument("--test-stt", type=int, nargs="?", const=-1, default=None,
                        help="Record 3 seconds and transcribe (optionally specify device index)")
    parser.add_argument("--help-paste", action="store_true", help="Show available paste methods and exit")
    parser.add_argument("--help-config", action="store_true", help="Show config key descriptions and exit")
    parser.add_argument("--help-hotkey", action="store_true", help="Show hotkey backend info and exit")
    parser.add_argument("--verbose", "-v", action="count", default=0, help="Increase verbosity (-v debug, -vv trace)")
    parser.add_argument("--hotkey-backend", type=str,
                        choices=["auto", "x11", "wayland", "windows", "macos", "pynput"],
                        default=None, help="Force a specific hotkey backend (default: auto-detect)")
    parser.add_argument("--config-path", type=str, default=None,
                        help="Path to config file or directory (default: platform config dir)")
    parser.add_argument("--show-config", action="store_true", help="Print config path, keys, and values")
    parser.add_argument("--init-config", action="store_true", help="Create default config and prompts (only if config doesn't exist)")
    parser.add_argument("--reset-config-to-default", action="store_true", help="Overwrite config.json with defaults")
    parser.add_argument("--reset-default-prompt", action="store_true", help="Recreate the default prompt (keeps other prompts)")
    parser.add_argument("--set", type=str, nargs="+", metavar="KEY=VALUE",
                        help="Set a config value: --set key=value or --set key value")
    parser.add_argument("--set-env", type=str, nargs="+", metavar="KEY=VALUE",
                        help="Set an env var: --set-env key=value or --set-env key value")
    parser.add_argument("--set-hotkey", action="store_true",
                        help="Interactively detect and set the hotkey")
    parser.add_argument("--create-llm-prompt", action="store_true",
                        help="Interactively create a new LLM prompt")
    parser.add_argument("--list-llm-prompts", action="store_true",
                        help="List all available LLM prompts")
    parser.add_argument("--probe-speedup", type=str, metavar="PROFILE",
                        help=argparse.SUPPRESS)
    parser.add_argument("--delete-llm-prompt", type=str, metavar="NAME",
                        help="Delete an LLM prompt by name")
    parser.add_argument("--prompts-dir", action="store_true",
                        help="Show the prompts directory path")
    parser.add_argument("--open-history", action="store_true",
                        help="Open the history folder in your file manager")
    parser.add_argument("--open-prompts", action="store_true",
                        help="Open the prompts folder in your file manager")
    parser.add_argument("--install-portaudio", action="store_true",
                        help="Download and configure PortAudio library (no sudo needed)")
    parser.add_argument("--inspect-system", action="store_true",
                        help="Print system information for debugging")
    args = parser.parse_args()

    config_path = args.config_path

    if args.show_config:
        path = cfg_module.get_path(config_path)
        cfg = cfg_module.load(custom=config_path)
        ep = cfg_module.env_path(config_path)
        print(f"Config path: {path}{'  (not found)' if not path.exists() else ''}")
        print(f"Env file:    {ep}{'  (not found)' if not ep.exists() else ''}")
        print()
        for k, v in cfg.items():
            display = v
            if isinstance(v, str) and not v:
                if k == "hotkey":
                    display = "not set  (you'll be prompted on next run)"
                elif k == "prompts_dir":
                    display = f"not set  (default: {cfg_module.prompts_dir_path(config_path)})"
                else:
                    display = "not set"
            print(f"  {k} = {display}")
        return

    if args.init_config:
        path = cfg_module.get_path(config_path)
        prompts_path = cfg_module.prompts_dir_path(config_path)
        config_created = False
        prompts_created = False

        if not path.exists():
            cfg_module.save(cfg_module.DEFAULT_CONFIG, custom=config_path)
            config_created = True

        if not prompts_path.exists():
            registry = PromptRegistry(prompts_path)
            registry.ensure_defaults()
            prompts_created = True

        if config_created:
            print(f"Default config written to: {path}")
        else:
            print(f"Config already exists at: {path}")

        if prompts_created:
            print(f"Default prompts created in: {prompts_path}")
        elif not config_created:
            print(f"Prompts already exist at: {prompts_path}")
            print("Use --reset-default-prompt to recreate the default prompt.")

        if not config_created and not prompts_created:
            print("Use --reset-config-to-default to overwrite config.json.")
        return

    if args.reset_config_to_default:
        path = cfg_module.get_path(config_path)
        cfg_module.save(cfg_module.DEFAULT_CONFIG, custom=config_path)
        print(f"Config reset to defaults: {path}")
        print("Prompts were not modified.")
        return

    if args.reset_default_prompt:
        p = cfg_module.prompts_dir_path(config_path)
        registry = PromptRegistry(p)
        registry.recreate_default()
        print(f"Default prompt '{DEFAULT_CLEANUP_SLUG}' recreated (other prompts untouched).")
        print(f"Location: {p / DEFAULT_CLEANUP_SLUG}")
        return

    def _parse_keyval(args_list, name):
        """Accept --name key=value or --name key value."""
        if len(args_list) == 1 and "=" in args_list[0]:
            k, v = args_list[0].split("=", 1)
            return k, v
        if len(args_list) == 2:
            return args_list[0], args_list[1]
        parser.error(f"--{name} requires KEY=VALUE or KEY VALUE")

    if args.set:
        key, value = _parse_keyval(args.set, "set")
        try:
            cfg = cfg_module.set_key(key, value, custom=config_path)
        except ValueError as e:
            print(e)
            sys.exit(1)
        path = cfg_module._resolve_config_path(config_path)
        stored = cfg.get(key)
        display = "not set" if stored is None else stored
        print(f"Set {key} = {display} in {path}")
        # For trigger template, show how many patterns were parsed.
        if key == "wayland_globalshortcuts_trigger_template" and stored:
            import json as _json
            try:
                _parsed = _json.loads(stored)
                if isinstance(_parsed, list):
                    print(f"  → {len(_parsed)} template pattern(s):")
                    for i, _t in enumerate(_parsed, 1):
                        print(f"    {i}. {_t}")
                else:
                    print(f"  → 1 template pattern")
            except (_json.JSONDecodeError, TypeError):
                print(f"  → 1 template pattern")
        return

    if args.set_env:
        key, value = _parse_keyval(args.set_env, "set-env")
        try:
            cfg_module.set_env(key, value, custom=config_path)
        except ValueError as e:
            print(e)
            sys.exit(1)
        ep = cfg_module.env_path(config_path)
        print(f"Set {key} in {ep}")
        return

    if args.set_hotkey:
        cfg = cfg_module.load(custom=config_path)
        raw_backend = cfg["hotkey_backend"]
        settle_sec = cfg["hotkey_settle_sec"]
        detection_timeout = cfg.get("hotkey_detection_timeout_s", 30)
        portal_editor_timeout = cfg.get("wayland_portal_v2_editor_timeout_s", 120)
        extra_bindings = _build_extra_bindings(cfg)
        detected = _detect_hotkey(
            settle_sec=settle_sec,
            backend=raw_backend or None,
            use_portal_editor=cfg.get("wayland_globalshortcuts_v2_use_portal_editor", False),
            timeout=detection_timeout,
            portal_editor_timeout=portal_editor_timeout,
            extra_bindings=extra_bindings,
        )
        if detected is None:
            sys.exit(1)
        # Tag the hotkey string with the backend used during detection
        bk = raw_backend if raw_backend != "auto" else _detect_hk_backend()
        tagged = f"{detected} [{bk}]"
        cfg_module.set_key("hotkey", tagged, custom=config_path)
        path = cfg_module._resolve_config_path(config_path)
        print(f"Hotkey set to {tagged} in {path}")
        return

    if args.prompts_dir:
        p = cfg_module.prompts_dir_path(config_path)
        print(f"Prompts directory: {p}")
        if p.exists():
            registry = PromptRegistry(p)
            prompts = registry.list()
            if prompts:
                print()
                for pr in prompts:
                    print(f"  {pr.slug}/  ({pr.name})")
            else:
                print("  (no valid prompts found)")
        return

    if args.open_history:
        cfg = cfg_module.load(custom=config_path)
        base = cfg.get("history_dir", "") or cfg_module.get_path(config_path).parent
        _open_folder(Path(base).expanduser().resolve() / "history")
        return

    if args.open_prompts:
        _open_folder(cfg_module.prompts_dir_path(config_path))
        return

    if args.install_portaudio:
        _install_portaudio.install(config_path=config_path)
        return

    if args.inspect_system:
        _inspect_system.run(config_path=config_path)
        return

    if args.list_llm_prompts:
        p = cfg_module.prompts_dir_path(config_path)
        registry = PromptRegistry(p)
        prompts = registry.list()
        if not prompts:
            print("No prompts found.")
        else:
            active_slug = cfg_module.load(custom=config_path).get("active_prompt", "")
            for pr in prompts:
                marker = " (active)" if pr.slug == active_slug else ""
                print(f"  {pr.name}{marker}")
                print(f"       slug:       {pr.slug}")
                if pr.description:
                    print(f"       desc:       {pr.description}")
                print(f"       model:      {pr.model or '(default)'}")
                print(f"       temp:       {pr.temperature}")
                print(f"       max_tokens: {pr.max_tokens}")
                print()
        return

    if args.delete_llm_prompt:
        p = cfg_module.prompts_dir_path(config_path)
        registry = PromptRegistry(p)
        if registry.delete(args.delete_llm_prompt):
            print(f"Deleted prompt '{args.delete_llm_prompt}'")
        else:
            print(f"Prompt '{args.delete_llm_prompt}' not found")
            sys.exit(1)
        return

    if args.create_llm_prompt:
        p = cfg_module.prompts_dir_path(config_path)
        registry = PromptRegistry(p)
        p.mkdir(parents=True, exist_ok=True)
        name = input("Display name (e.g. My French Prompt): ").strip()
        if not name:
            print("Name required.")
            sys.exit(1)
        description = input("Description (optional): ").strip()

        def _line_edit(label: str) -> str:
            header = f"--- {label} ---"
            cmds = "!q = finish  !l = list  !print = show clean  !e N = edit  !d N = delete  !i N = insert  !clear = restart"
            print(header)
            print(f"Commands: {cmds}")
            lines: list[str] = []
            while True:
                try:
                    text = input("> ")
                except KeyboardInterrupt:
                    print("\nCancelled.")
                    return None
                stripped = text.strip()

                if stripped == "!q":
                    try:
                        confirm = input("Finish? (Y/n): ").strip().lower()
                    except KeyboardInterrupt:
                        print()
                        continue
                    if confirm in ("", "y", "yes"):
                        break
                    print(header)
                    for i, l in enumerate(lines, 1):
                        print(f"  {i:3d}: {l}")
                    continue

                if stripped == "!print":
                    if not lines:
                        print("  (empty)")
                    else:
                        print("  --- content ---")
                        print()
                        for l in lines:
                            print(f"  {l}")
                        print("  --- end ---")
                    continue

                if stripped == "!clear":
                    lines.clear()
                    print("  (empty — add new lines below)")
                    continue

                if stripped.startswith("!l"):
                    if not lines:
                        print("  (empty)")
                    else:
                        for i, l in enumerate(lines, 1):
                            print(f"  {i:3d}: {l}")
                    continue

                if stripped.startswith("!e "):
                    try:
                        n = int(stripped.split(maxsplit=1)[1]) - 1
                        if 0 <= n < len(lines):
                            new_val = input(f"  Line {n+1}: {lines[n]}\n  >>> ")
                            lines[n] = new_val
                        else:
                            print(f"  No line {n+1}")
                    except (ValueError, IndexError):
                        print("  Usage: !e <line_number>")
                    continue

                if stripped.startswith("!d "):
                    try:
                        n = int(stripped.split(maxsplit=1)[1]) - 1
                        if 0 <= n < len(lines):
                            removed = lines.pop(n)
                            print(f"  Removed line {n+1}: {removed}")
                        else:
                            print(f"  No line {n+1}")
                    except (ValueError, IndexError):
                        print("  Usage: !d <line_number>")
                    continue

                if stripped.startswith("!i "):
                    try:
                        rest = stripped.split(maxsplit=2)
                        n = int(rest[1]) - 1
                        text = rest[2] if len(rest) > 2 else ""
                        if 0 <= n <= len(lines):
                            lines.insert(n, text)
                        else:
                            print(f"  No line {n+1}")
                    except (ValueError, IndexError):
                        print("  Usage: !i <line_number> <text>")
                    continue

                if stripped.startswith("!"):
                    print(f"  Unknown command: {stripped}")
                    continue

                lines.append(text)
            return "\n".join(lines).strip()

        print()
        system_prompt = _line_edit("System prompt")
        if system_prompt is None:
            return
        if not system_prompt:
            confirm = input("No system prompt entered. Cancel? (Y/n): ").strip().lower()
            if confirm in ("", "y", "yes"):
                print("Cancelled.")
                return
        print()
        user_template = _line_edit("User template (use {text} for transcription)")
        if user_template is None:
            return
        if not user_template:
            user_template = "{text}"
        try:
            cfg = registry.create(name, system_prompt, user_template, description=description)
        except ValueError as e:
            print(e)
            sys.exit(1)
        print(f"Created prompt '{cfg.name}' ({cfg.slug}).")
        return

    if args.microphone:
        if args.microphone == "clear":
            cfg_module.set_key("device_name", "", custom=config_path)
            cfg_module.set_key("device_index", "", custom=config_path)
            print("  Microphone config cleared. Next start will prompt for selection.")
            return
        if args.microphone == "select":
            raw_index = cfg["device_index"]
            device_index = _resolve_device(cfg.get("device_name", ""), None if raw_index == "" else raw_index)
            if device_index is None:
                result = _select_device_interactive()
                if result is None:
                    return
                sel_name, device_index = result
                cfg_module.set_key("device_name", sel_name, custom=config_path)
                cfg_module.set_key("device_index", "", custom=config_path)
                print(f"  Selected: {sel_name}")
            else:
                print(f"  Already configured: {cfg.get('device_name', '')} (index {device_index})")
            return
        if args.microphone == "info":
            name = cfg.get("device_name", "")
            idx = cfg.get("device_index", "")
            if not name and not idx:
                print("  No microphone configured.")
                return
            if name and name == FAKE_MIC_NAME:
                print(f"  Name:       {FAKE_MIC_NAME}")
                print(f"  Type:       test (no real hardware)")
                print(f"  Index:      {FAKE_MIC_INDEX}")
                return
            try:
                import sounddevice as _sd
                resolved = _resolve_device(cfg.get("device_name", ""), None if cfg.get("device_index", "") == "" else int(cfg["device_index"]))
                if resolved is not None and resolved != FAKE_MIC_INDEX:
                    info = _sd.query_devices(resolved)
                    ha = _sd.query_hostapis()[info["hostapi"]]
                    print(f"  Name:       {info['name']}")
                    print(f"  Index:      {resolved}")
                    print(f"  Host API:   {ha['name']}")
                    print(f"  Channels:   {info['max_input_channels']}")
                    print(f"  Samplerate: {info['default_samplerate']:.0f} Hz")
                else:
                    print("  Configured device not found.")
            except Exception as exc:
                print(f"  Error: {exc}")
            return
        if args.microphone == "list":
            import sounddevice as _sd
            devices = _sd.query_devices()
            hostapis = _sd.query_hostapis()
            for i, info in enumerate(devices):
                if info["max_input_channels"] > 0:
                    ha = hostapis[info["hostapi"]]["name"]
                    print(f"  {i}: {info['name']}  [{ha}]  {info['default_samplerate']:.0f} Hz")
            print(f"  {FAKE_MIC_INDEX}: {FAKE_MIC_NAME}  [test]  16000 Hz")
            return
        if args.microphone == "test":
            idx = _resolve_device(cfg.get("device_name", ""), None if cfg.get("device_index", "") == "" else int(cfg["device_index"]))
            r = AudioRecorder(device_index=idx) if idx is not None else AudioRecorder()
            print(f"  Recording 3 seconds from device {idx or 'default'} ...")
            r.start()
            time.sleep(3)
            data = r.stop()
            r.close()
            out = Path("test_recording.wav")
            out.write_bytes(data)
            print(f"  Saved to {out.resolve()} ({len(data)} bytes)")
            return

    if args.list_devices:
        sd = __import__("sounddevice")
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
        for i, info in enumerate(devices):
            if info["max_input_channels"] > 0:
                ha = hostapis[info["hostapi"]]["name"]
                print(f"  {i}: {info['name']}  [{ha}]  {info['default_samplerate']:.0f} Hz")
        print(f"  {FAKE_MIC_INDEX}: {FAKE_MIC_NAME}  [test]  16000 Hz")
        return

    if args.device_info is not None:
        if args.device_info == FAKE_MIC_INDEX:
            print(f"Index:       {FAKE_MIC_INDEX}")
            print(f"Name:        {FAKE_MIC_NAME}")
            print(f"Host API:    test")
            print(f"Max in ch:   1")
            print(f"Max out ch:  0")
            print(f"Sample rate: 16000 Hz")
            return
        sd = __import__("sounddevice")
        info = sd.query_devices(args.device_info)
        ha = sd.query_hostapis()[info["hostapi"]]
        print(f"Index:       {args.device_info}")
        print(f"Name:        {info['name']}")
        print(f"Host API:    {ha['name']}")
        print(f"Max in ch:   {info['max_input_channels']}")
        print(f"Max out ch:  {info['max_output_channels']}")
        print(f"Sample rate: {info['default_samplerate']:.0f} Hz")
        print(f"Default SR:  {info['default_samplerate']:.0f}")
        return

    if args.test_mic is not None:
        idx = args.test_mic if args.test_mic >= 0 else None
        r = AudioRecorder()
        print(f"Recording 3 seconds from device {idx or 'default'} ...")
        r.start(device_index=idx)
        time.sleep(3)
        data = r.stop()
        r.close()
        out = Path("test_recording.wav")
        out.write_bytes(data)
        print(f"Saved to {out.resolve()} ({len(data)} bytes)")
        return

    if args.test_stt is not None:
        idx = args.test_stt if args.test_stt >= 0 else None
        cfg = cfg_module.load(custom=config_path)
        _apply_ip_stack(cfg.get("preferred_ip_stack", ""))
        r = AudioRecorder()
        print(f"Recording 3 seconds from device {idx or 'default'} ...")
        r.start(device_index=idx)
        time.sleep(3)
        data = r.stop()
        r.close()
        fmt = _resolve_stt_response_format(cfg)
        d = Dispatcher(
            stt_url=cfg["stt_url"],
            stt_response_format=fmt,
            stt_field_name=cfg["stt_field_name"],
            stt_file_name=cfg["stt_file_name"],
            stt_mime_type=cfg["stt_mime_type"],
            stt_timeout=cfg["stt_timeout"],
            stt_max_retries=cfg["stt_max_retries"],
            stt_api_key=cfg.get("stt_api_key", ""),
        )
        print("Transcribing ...")
        text = d.transcribe(data)
        print(f"Result: {text}")
        return

    if args.help_config:
        config_help = """
STT:

  stt_response_format
    Dot-separated path to the transcription text field in the STT
    server's JSON response. Supports array indices with brackets,
    e.g. "text", "result.text", "results[0].alternatives[0].text".
    Default: "text"

  stt_response_format_file
    Path to a file whose contents are used as stt_response_format.
    Takes precedence over stt_response_format when both are set.

  stt_field_name
    Multipart form field name for the audio upload.
    Default: "audio"

  stt_file_name
    Filename sent in the multipart envelope.
    Default: "audio.wav"

  stt_mime_type
    MIME type of the uploaded audio.
    Default: "audio/wav"

  stt_timeout
    HTTP request timeout in seconds for the STT endpoint.
    Default: 300

  llm_timeout
    HTTP request timeout in seconds for the LLM endpoint.
    Default: 60

  stt_max_retries
    Number of additional attempts if the STT request fails. Each
    retry doubles the timeout.
    Default: 0 (no retry)

  stt_api_key
    API key sent as Bearer token in the ``Authorization`` header of
    STT requests.  Set via ``STT_API_KEY`` in ``.env`` (not config.json).
    Default: "" (no auth)

  env_file_path
    Path to a custom ``.env`` file that overrides the default location
    (next to config.json).  Useful for sharing config across machines
    without duplicating keys.  Default: "" (next to config.json)

  history_enabled
    Enable session history logging. When true, each transcription
    saves a timestamped folder with the configured artifacts.
    Default: false

  history_dir
    Directory for history logs. Leave empty to use a "history"
    subfolder next to config.json.

  history_include
    Comma-separated list of artifacts to save per session.
    Options: audio, transcript, llm, metadata.
    Default: ["transcript"]

  min_audio_bytes
    Minimum audio payload size in bytes. Recordings shorter than
    this are discarded as silence.
    Default: 4096

  post_pad_sec
    Silence (in seconds) appended to every recording after the
    hotkey is released. Prevents clipping the final bit of speech.
    Default: 0.25

  wav_sample_width
    Sample width in bytes for the WAV file sent to the STT server.
    2 = 16-bit PCM (default), 4 = 32-bit float.
    Note: the C speedup path only supports width 2.
    Default: 2

  paste_enabled
    When true, paste transcription at the cursor after processing.
    Set to false to capture text without pasting (history still works).
    Default: true

  clipboard_delay_sec
    Pause in seconds after clipboard operations (copy/paste).
    Increase if pasting feels unreliable on a slow system.
    Default: 0.05

  transcript_display_length
    Number of characters of the transcription shown in the log.
    Set to 0 to suppress, or -1 to show the full text.
    Default: 80

  preferred_ip_stack
    Force DNS resolution to a specific IP protocol.
    "ipv4" — resolve all hostnames to IPv4 addresses only.
    "ipv6" — resolve all hostnames to IPv6 addresses only.
    "" (empty) — use system default (no override).
    Set to "ipv4" if the STT/LLM connection hangs for many seconds
    before connecting. This typically happens when IPv6 is the
    system default but isn't actually configured (common with WSL2,
    Docker, or some VPNs — the OS tries IPv6 first, waits for a
    timeout, then falls back to IPv4).

Audio:

  sample_rate
    Sample rate in Hz of the WAV audio sent to the STT server.
    The microphone's native rate is queried automatically and
    resampled to this value.

  channels
    Number of audio channels (1 = mono).

  chunk_duration
    Audio block size in seconds. The mic stream is delivered in blocks;
    the callback fires once per block. Smaller = lower latency, more CPU.
    Does not affect quality or recording length.

  device_index
    Microphone device index (use --list-devices). Exclusive with
    device_name — only set one.

  device_name
    Microphone name substring match. Exclusive with device_index —
    only set one.

  pre_roll_ms
    Continuous ring buffer (ms). Audio is passively captured in RAM at
    all times. When the hotkey is pressed, this pre-roll is prepended to
    avoid clipping the start of speech. Set to 0 to disable pre-roll.

  audio_resampling_prealloc_c_buffer_sec
    Pre-allocated C buffer for resample/encode, in seconds of audio.
    Only used with compiled speedups; buffer grows automatically if
    exceeded — not a recording limit.

  audio_prealloc_idle_timeout_sec
    After this many seconds of inactivity, free the pre-allocated C
    buffer to reclaim memory.

  portaudio_lib_path
    Path to a custom PortAudio library (e.g. ``libportaudio.so.2``).
    Useful on systems where PortAudio is not installed system-wide.
    Default: "" (use system library)

Hotkey:

  hotkey
    Hotkey combination (e.g. <ctrl>+<shift>+space).
    If not set, you'll be prompted to press one on first run.

  pause_key
    Key or combo to pause/resume an in-progress recording
    (e.g. f5, p, <ctrl>+p).

  hotkey_backend
    Force a specific backend: auto, windows, macos, x11, wayland, pynput.

  toggle_mode
    Press hotkey once to start recording, again to stop.

  hotkey_settle_sec
    Debounce window in seconds when interactively detecting the
    hotkey (--set-hotkey). Only relevant during setup.
    Default: 0.15

  x11_release_timeout_ms
    X11-only: how long (in milliseconds) the backend waits for a
    follow-up keypress before treating a key-up as a genuine release.
    Only used when XKB DetectableAutoRepeat is unavailable.
    Default: 10

  x11_physmod_poll_ms
    X11-only: how often (in milliseconds) the backend polls the
    keyboard state via QueryKeymap while a side-specific modifier
    hotkey is active in push-to-talk mode.  Lower values respond
    faster to modifier release at the cost of more CPU.  Has no
    effect for ordinary (non-side-specific) hotkeys.
    Default: 20

  wayland_chord_window_ms
    Wayland-only (compositor fallback): timing window in milliseconds
    for detecting near-simultaneous F8+F9 presses to trigger
    prompt reload.  Only used when wayland_prompt_reload_key is
    not set.  Default: 150

  wayland_prompt_reload_key
    Wayland-only (compositor fallback): if set to a key name
    (e.g. "f11"), registers a dedicated Wayfire binding for
    prompt reload and disables the F8+F9 chord timer.  F8 and
    F9 then cycle prompts immediately without waiting for a
    companion press.  Default: "" (disabled)

  wayland_wayfire_command_xml
    Wayland-only (Wayfire capability detection): custom path to
    Wayfire's ``command.xml`` metadata file.  This XML describes
    which plugin binding types are available (regular, repeatable,
    always, release).  STT-Flow parses it at startup to determine
    whether push-to-talk (via repeatable bindings) is supported.
    Set this if auto-detection fails (e.g. non-standard install
    location).  Default: "" (auto)

  wayland_wayfire_repeat_delay_ms
    Wayfire-only: initial delay before key repeat starts, in
    milliseconds.  Used as the PTT heartbeat timer's initial
    wait for the first repeat event.  Auto-detected from
    ``wayfire.ini`` ``[input]`` ``kb_repeat_delay`` if present.
    Default: 600

  wayland_wayfire_repeat_interval_ms
    Wayfire-only: repeat interval in milliseconds (the time
    between successive repeats).  Auto-detected from
    ``wayfire.ini`` ``[input]`` ``kb_repeat_rate`` if present.
    Default: 40

  wayland_wayfire_overwrite_repeat
    Wayfire-only: if ``true``, overwrite ``kb_repeat_delay``
    and ``kb_repeat_rate`` in ``wayfire.ini`` with the values
    from ``wayland_wayfire_repeat_delay_ms`` and
    ``wayland_wayfire_repeat_interval_ms``.
    Default: false

  wayland_labwc_repeat_debounce_ms
    Labwc-only: minimum interval in milliseconds between successive
    shortcut activations.  Labwc repeats commands at ~25 Hz while a
    key is held; this debounce prevents rapid toggling in toggle
    mode.  -1 = auto-calculate from the detected repeatRate in
    rc.xml (default).  Set to a specific value to override.

  wayland_labwc_repeat_rate
    Labwc-only: global keyboard repeat rate in events per second.
    -1 = leave rc.xml unchanged (default).
    0   = disable key repeat entirely (affects all keys).
    25  = 25 events per second (Labwc default).
    Set to a value ≥ 0 and enable wayland_labwc_overwrite_repeat
    to write the change into the file.

  wayland_labwc_overwrite_repeat
    Labwc-only: if ``true`` and ``wayland_labwc_repeat_rate`` is
    set, overwrite any existing ``repeatRate`` in ``rc.xml``.
    If ``false`` and the attribute already exists, leave it alone.
    Default: false

  wayland_labwc_repeat_delay_ms
    Labwc-only: initial delay before key repeat starts, in
    milliseconds.  This is the ``repeatDelay`` property in
    ``rc.xml``.  -1 = auto-detect from the file (default).
    Set to a value ≥ 0 to override.

  wayland_labwc_overwrite_repeat_delay
    Labwc-only: if ``true`` and ``wayland_labwc_repeat_delay_ms``
    is set, overwrite any existing ``repeatDelay`` in ``rc.xml``.
    If ``false`` and the attribute already exists, leave it alone.
    Default: false

  use_globalshortcuts_when_available
    When ``true`` (default), the GlobalShortcuts portal is used
    when available.  Set to ``false`` to skip the portal and use
    a native backend (GNOME GSettings, Labwc/Wayfire config, etc.).
    Default: true

  wayland_backend
    Force a specific Wayland sub-backend: ``portal``, ``gnome``,
    ``labwc``, ``wayfire``, ``dbus_only``, or ``""`` (auto-detect).
    ``dbus_only`` starts the D-Bus control service without automatic
    shortcut registration — user must register shortcuts manually.
    Only takes effect when ``hotkey_backend`` is ``wayland``.
    Default: "" (auto)

  wayland_portal_v2_editor_timeout_s
    Timeout in seconds for the portal v2 shortcut editor dialog.
    Default: 120

  dbus_only_caps
    Comma-separated capabilities for the ``dbus_only`` backend:
    ``press``, ``release``, ``repeatable``.
    Default: "press,repeatable"

  dbus_only_repeat_delay_ms
    Initial repeat delay in ms for the ``dbus_only`` backend.
    Only used when ``repeatable`` is in ``dbus_only_caps``.
    Default: 500

  dbus_only_repeat_interval_ms
    Time between repeats in ms for the ``dbus_only`` backend.
    Only used when ``repeatable`` is in ``dbus_only_caps``.
    Default: 30

  wayland_gnome_repeat_delay_ms
    GNOME-only: initial keyboard repeat delay in milliseconds.
    Overrides auto-detected value from GNOME settings.
    -1 = auto-detect from ``org.gnome.desktop.peripherals.keyboard delay``.
    Default: -1

  wayland_gnome_repeat_interval_ms
    GNOME-only: time between keyboard repeats in milliseconds.
    Overrides auto-detected value from GNOME settings.
    -1 = auto-detect from ``org.gnome.desktop.peripherals.keyboard repeat-interval``.
    Default: -1

  wayland_gnome_repeat_tolerance_ms
    GNOME-only: tolerance in milliseconds for the toggle-mode
    repeat debounce.  Events arriving within this window of the
    expected repeat interval are treated as auto-repeats and
    ignored.  -1 = auto-calculate (max of 20ms or 20% of interval).
    Default: -1

  registered_shortcuts
    List of extra shortcut action IDs to register.  Empty list
    or unset (default) registers all standard shortcuts.  Set to
    ``["__none__"]`` or ``["none"]`` to register no extras (main
    dictation hotkey only).  When set to a list of IDs, only
    the listed shortcuts are registered.
    Valid IDs:
      stt_flow_pause              F6  — toggle hotkey listener
      stt_flow_toggle_mode         F7  — switch push-to-talk/toggle
      stt_flow_llm_prompt_switch_left   F8  — cycle prompt left
      stt_flow_llm_prompt_switch_right  F9  — cycle prompt right
      stt_flow_toggle_llm         F10  — toggle LLM
      stt_flow_pause_recording     F5  — pause recording (toggle mode only)
      stt_flow_reload_llm_prompts  F11 — reload prompts (if configured)
    Example: ["stt_flow_toggle_llm", "stt_flow_pause_recording"]
    Default: []

Paste:

  paste_method
    How to paste transcribed text (--help-paste for details).

  clipboard_free
    When true (default), paste by injecting keystrokes directly into
    the input event stream — no clipboard involved. How it works per
    platform:
      Windows:  SendInput with KEYEVENTF_UNICODE
      macOS:    Quartz CGEvent (kCGHIDEventTap)
      Linux:    wtype (Wayland), xdotool type (X11), ydotool (uinput)
    Set to false to fall back to clipboard + simulated Ctrl+V when
    direct typing isn't available.

  preserve_clipboard
    Save and restore clipboard contents during paste.

  linux_type_backend
    Force a specific Linux typing backend: wtype, xdotool, ydotool,
    remote_desktop_portal_protocol, or custom.
    Default: "" (auto)

  custom_typer_command
    Command template for the ``custom`` typing backend.
    Use ``{text}`` as placeholder for the transcript.
    Example: ``dotyper --input {text}``
    Default: "" (disabled)

  type_text_batch_size
    Max characters per event when typing directly (Windows SendInput,
    macOS CGEvent).  Larger values are faster but may drop characters
    under load.  Default: 1024

  type_text_batch_delay
    Pause in seconds between batches for ``type_text_batch_size``.
    Only used when > 0.  Default: 0.0

LLM:

  llm_enabled
    Enable LLM post-processing of transcriptions.

  llm_provider
    LLM provider: openai_compatible or anthropic.

  llm_base_url
    Base URL for the LLM API endpoint.

  llm_api_key
    API key for the LLM provider.  Set via ``LLM_API_KEY`` in ``.env``.
    Default: ""

  llm_model
    Model name (e.g. llama3.2, gpt-4, claude-sonnet-4).

  llm_endpoint_path
    Override the API endpoint path for the LLM provider.
    E.g. "/v1/chat/completions". Leave empty to use the
    provider default (/chat/completions for OpenAI,
    /messages for Anthropic).

  llm_auth_header
    Override the authentication header name.
    E.g. "Authorization", "X-API-Key".
    Leave empty to use the provider default.

  llm_auth_value_template
    Template for the auth header value. Use ``{}`` as a
    placeholder for the API key, e.g. ``Bearer {}`` or
    ``token={}``. Ignored if llm_auth_header is not set.

  llm_max_retries
    Number of additional attempts if the LLM request fails.
    Default: 0 (no retry)

  llm_fallback_paste
    If true, paste the raw transcription when the LLM cleanup
    fails. If false, raise an error instead.
    Default: true

  prompts_dir
    Custom directory for prompt profiles. Defaults to a prompts/
    subdirectory next to config.json.

  active_prompt
    Slug of the currently active prompt profile.

Actions:

  --show-config        Print current config path, keys, and values.
  --set KEY VALUE      Change a config value.
  --init-config        Create default config and prompts (if missing).
  --reset-config-to-default
                       Overwrite config.json with defaults.
  --reset-default-prompt
                       Recreate the built-in default prompt.
  --microphone clear   Reset microphone config (re-prompt on next start).
  --microphone select  Interactively pick a microphone from the list.
  --microphone test    Record 3 seconds to test_recording.wav.
  --microphone info    Show details about the configured microphone.
  --microphone list    List available audio input devices.
  --list-devices       Show available microphones.
  --list-llm-prompts   Show available prompt profiles.
  --create-llm-prompt  Create a new prompt profile interactively.
  --install-portaudio  Download and configure PortAudio library (no sudo).
  --inspect-system     Print system information for debugging.
  --delete-llm-prompt NAME
                       Delete a prompt profile.
"""
        print(config_help.strip())
        return

    if args.help_hotkey:
        hotkey_help = """
Hotkey backends — set via "hotkey_backend" in config.json:

  auto (default)    Auto-detect: windows / macos / x11 / wayland / pynput

Native backends (windows / macos / x11 / wayland):
  Built directly on the platform's input APIs. Support event suppression
  (key presses consumed by stt-flow don't reach other apps). Handle
  left/right modifier-key pairs correctly via per-keycode tracking.
  macOS uses a Quartz event tap; Windows uses a low-level keyboard hook
  (WH_KEYBOARD_LL); X11 uses XGrabKey; Wayland uses the portal
  GlobalShortcuts protocol.

  Known macOS limitation: if the event tap is disabled (timeout, secure
  input, double-Esc) and a modifier is released during the blackout,
  the higher-level state is reconciled on re-enable. In practice this
  is rare and self-healing.

  All backends: some keyboard OEM software (Logitech Options, G Hub,
  Razer Synapse, etc.) intercepts certain keys at the driver level.
  For example, the Insert key on many Logitech keyboards is remapped
  to a screenshot function and never reaches the OS — neither a native
  backend nor pynput can see it. If a key doesn't produce any debug
  output (run with --verbose), OEM software is the likely cause.
  Try Fn+the key, remap the key in the OEM utility, or use a different
  key that the keyboard passes through (e.g. Delete, Home, End).

pynput fallback:
  Pure delegation — stt-flow does no custom event processing. The
  pynput library handles all detection and threading internally.

  Known issues:
    • macOS modifier release detection is unreliable: holding both
      left and right variants of the same modifier (e.g. both Shift
      keys) causes pynput to report releases as presses. This is the
      same Quartz API limitation our native macOS backend avoids.
    • Windows callbacks must not block for >1s or the hook can lose
      key state. stt-flow's _start_recording and _process_audio run
      in separate threads for this reason, but the dispatch itself
      is still synchronous in the hook callback.
    • Event suppression (returning True from on_press) is silently
      ignored — pynput does not expose a way to consume events.
      F6/F7 and the hotkey key will still reach the active app.

Default key actions:

  hotkey         Start recording (push-to-talk) or toggle (toggle mode).
  pause_key      Pause/resume an in-progress recording (default: F5).
  F6             Pause/resume hotkey listener.
  F7             Toggle between push-to-talk and toggle mode.
  F8             Cycle to previous LLM prompt.
  F9             Cycle to next LLM prompt.
  F8+F9          Refresh the prompt list from disk.
  F10            Toggle LLM post-processing on/off.
"""
        print(hotkey_help.strip())
        return

    if args.help_paste:
        paste_help = """
Paste methods — set in config.json via "paste_method":

  auto         
        Default. 
        Always tries clipboard-free first:
        Windows:  type_text (SendInput Unicode)
        Linux:    wtype (Wayland) / xdotool type (X11) / ydotool
        MacOS:    macos_type. Quartz CGEvent (pyobjc-framework-Quartz),
                  no clipboard. 
                  If clipboard_free=false, falls back to osascript
                  clipboard paste.
        On failure, clipboard_free flag decides: raise error
        (true) vs fall back to clipboard paste (false).

  clipboard    
        Copies the transcript to the clipboard first
        (overrides clipboard_free setting), then
        tries clipboard-free typing. If typing fails, falls
        back to pasting (Ctrl+V). With preserve_clipboard off,
        the transcript stays on the clipboard so you can paste
        it multiple times. With preserve_clipboard on, it
        restores the original clipboard afterward — making it
        effectively identical to typing alone, just with extra
        overhead.

  pyautogui    
        Clipboard + pyautogui.hotkey(Ctrl+V). Cross-platform
        fallback when other methods are unavailable.

  clipboard    
        Clipboard + simulated Ctrl+V paste. Explicitly uses the
        clipboard-based approach (copy, then paste shortcut).
        Equivalent to clipboard_free: false with auto method.

  clip         
        Clipboard only (no simulated paste). User presses Ctrl+V
        manually.

-- Windows --

    type_text    
        Windows only. Injects Unicode via SendInput with
        KEYEVENTF_UNICODE. No clipboard. Supports full Unicode
        including emoji via UTF-16 surrogate pairs.

    sendinput    
        Alias for type_text — both call SendInput internally.

    sendinputv2  
        Windows only. Sends Ctrl+V via SendInput (single batch).
        Clipboard-dependent.

    keybd        
        Windows only. Sends Ctrl+V via keybd_event().
        Clipboard-dependent.

  -- Linux --

    Most modern Linux distributions default to Wayland, the newer display
    system. X11 is the older one. The method names below indicate which
    display system they work with. ydotool bypasses both and talks
    directly to the kernel, but often needs extra permissions.

    wtype       
        Linux only (Wayland). Types text via wtype using the
        virtual-keyboard protocol. Most Wayland compositors
        support this. If it doesn't work, your compositor may
        not support the protocol — try ydotool instead.

    xdotool_type 
        Linux only. Types text via xdotool type (X11). No clipboard.

    xdotool     
        Linux only. Clipboard + xdotool key ctrl+v.
        
    ydotool     
            Linux only. Types text via ydotool type (/dev/uinput).
            Works on both X11 and Wayland. No clipboard.

  -- MacOS --

    macos_type  
        macOS only. Types text via Quartz CGEvent with
        CGEventKeyboardSetUnicodeString. No clipboard.
        Requires: pip install pyobjc-framework-Quartz

Config flags:

  clipboard_free (true/false, default true)
        When true, requires clipboard-free typing. Raises an
        error if no method is available. When false, tries
        clipboard-free first, then falls back to clipboard
        paste (copy + simulated Ctrl/V).

  preserve_clipboard (true/false)
        Saves the current clipboard before pasting and restores
        it afterward. Prevents overwriting what the user had
        copied. Works with any paste_method.

Config file locations (lookup order):

   1. --config-path PATH or DIR (explicit)
   2. Platform default:
       Windows:  %%APPDATA%%\\stt-flow\\config.json
       macOS:    ~/Library/Application Support/stt-flow/config.json
       Linux:    ~/.config/stt-flow/config.json

  The first config file found is used. If none exist, one is
  created at the platform default location on first run.

  Command-line tools:
    stt-flow --show-config          View current config
    stt-flow --set KEY VALUE        Change a setting
    stt-flow --init-config          Reset to defaults
"""
        print(paste_help.strip())
        return

    global _verbosity
    _verbosity = args.verbose
    if _verbosity == 0:
        _log_level = logging.INFO
    elif _verbosity == 1:
        _log_level = logging.DEBUG
    else:
        _log_level = logging.DEBUG  # -vv and -vvv same DEBUG level, counter differs
    logging.basicConfig(
        level=_log_level,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    global _cfg, _recorder, _toggle_mode, _min_audio_bytes, _clipboard_delay, _history_logger, _device_name, _paste_enabled
    global _wayland_chord_window, _wayland_cycle_left, _wayland_cycle_right
    global _wayland_repeat_initial_ms, _wayland_repeat_rate_hz, _wayland_repeat_margin_ms
    global _wayland_pause_key, _wayland_labwc_margin_ms, _wayland_portal_timeout
    global _wayland_debounce_ms, _wayland_repeat_delay_ms

    cfg = cfg_module.ensure(custom=config_path)
    _cfg = cfg

    if args.hotkey_backend:
        cfg["hotkey_backend"] = args.hotkey_backend

    _apply_ip_stack(cfg.get("preferred_ip_stack", ""))

    if cfg["history_enabled"]:
        base = cfg["history_dir"] or cfg_module.get_path(config_path).parent
        _history_logger = HistoryLogger(
            Path(base).expanduser().resolve(),
            include=cfg["history_include"],
        )
    else:
        _history_logger = None

    _min_audio_bytes = cfg["min_audio_bytes"]
    _clipboard_delay = cfg["clipboard_delay_sec"]
    global _registered_action_ids
    _reg = cfg.get("registered_shortcuts", [])
    if isinstance(_reg, str):
        logger.warning("registered_shortcuts should be a list, got string — wrapping: %r", _reg)
        _reg = [_reg]
    # "none" / "__none__" sentinel — explicit opt-out of all extras.
    if _reg and any(str(v).lower().strip("_") == "none" for v in _reg):
        _registered_action_ids = set()  # empty set = no extras
    elif _reg:
        _registered_action_ids = set(_reg)
    else:
        _registered_action_ids = None  # None = all extras
    logger.debug("Registered shortcuts: %s", _registered_action_ids)
    global _paste_fn, _paste_method, _clipboard_free, _linux_type_backend
    _paste_enabled = cfg["paste_enabled"]
    _paste_method = cfg["paste_method"]
    _linux_type_backend = cfg.get("linux_type_backend", "") or None
    _uses_clipboard = (
        _paste_method == "auto"
        or _paste_method
        in frozenset({"pyautogui", "xdotool", "sendinputv2", "keybd", "clip", "clipboard"})
    )
    if cfg["preserve_clipboard"] and _uses_clipboard:
        _paste_fn = paste_at_cursor_with_preserve
    else:
        _paste_fn = paste_at_cursor
    _clipboard_free = cfg["clipboard_free"]

    if cfg.get("type_text_batch_size", 1024) != 1024 or cfg.get("type_text_batch_delay", 0.0) != 0.0:
        if platform.system() == "Windows":
            from .paste._windows import _make_type_text as _make_tt
            from .paste import _windows as _win_mod
            _win_mod.type_text = _make_tt(
                cfg.get("type_text_batch_size", 1024),
                cfg.get("type_text_batch_delay", 0.0),
            )
        elif platform.system() == "Darwin":
            from .paste._macos import _make_type_text as _make_tt
            from .paste import _macos as _mac_mod
            _mac_mod.type_text = _make_tt(
                batch_size=cfg.get("type_text_batch_size", 1024),
                delay=cfg.get("type_text_batch_delay", 0.0),
            )
    _toggle_mode = cfg["toggle_mode"]
    _wayland_last_event = time.monotonic()
    _wayland_pause_key = cfg.get("pause_key", "")
    _wayland_chord_window = cfg.get("wayland_chord_window_ms", 150) / 1000.0
    _wayland_repeat_initial_ms = cfg.get("wayland_wayfire_repeat_delay_ms", 400)
    _wayland_repeat_rate_hz = cfg.get("wayland_repeat_rate_hz", 25)
    _wayland_repeat_margin_ms = cfg.get("wayland_wayfire_repeat_margin_ms", 60)
    _wayland_debounce_tolerance_ms = cfg.get("wayland_gnome_repeat_tolerance_ms", -1)
    _wayland_debounce_ms = cfg.get("wayland_labwc_repeat_debounce_ms", -1)
    _wayland_repeat_delay_ms = cfg.get("wayland_labwc_repeat_delay_ms", -1)
    _wayland_labwc_margin_ms = cfg.get("wayland_labwc_initial_delay_margin_ms", 50)
    _wayland_portal_timeout = cfg.get("wayland_portal_timeout_ms", 2000) / 1000.0
    # Labwc: override from its own config or file detection.
    if _wayland_repeat_delay_ms >= 0:
        _wayland_repeat_initial_ms = _wayland_repeat_delay_ms + _wayland_labwc_margin_ms
    elif _detect_hk_backend() == "wayland":
        try:
            from .hotkey.wayland.labwc import detect_compositor
            comp = detect_compositor()
            if comp == "labwc":
                from .hotkey.wayland.labwc import _labwc_config_path, _labwc_detect_repeat_delay, _labwc_detect_repeat_rate
                p = _labwc_config_path()
                if p.exists():
                    ld = _labwc_detect_repeat_delay(p)
                    lr = _labwc_detect_repeat_rate(p)
                    if ld > 0:
                        _wayland_repeat_initial_ms = ld + _wayland_labwc_margin_ms
                    if _wayland_debounce_ms < 0 and lr > 0:
                        _wayland_debounce_ms = max(50, int((1000 / lr) * 2.5))
            elif comp == "wayfire":
                from .hotkey.wayland.labwc import _wayfire_detect_repeat_delay, _wayfire_detect_repeat_interval
                wf_cfg = Path.home() / ".config" / "wayfire.ini"
                if wf_cfg.exists():
                    wd = _wayfire_detect_repeat_delay(wf_cfg)
                    wi = _wayfire_detect_repeat_interval(wf_cfg)
                    if wd > 0:
                        _wayland_repeat_initial_ms = wd + 50
                    if wi > 0:
                        _wayland_repeat_rate_hz = wi
                    logger.debug("Wayfire %s: delay=%dms interval=%dms  initial=%dms",
                                 wf_cfg, wd, wi, _wayland_repeat_initial_ms)
        except Exception:
            pass
    reload_key = cfg.get("wayland_prompt_reload_key", "")
    if reload_key:
        _wayland_cycle_left = lambda: _cycle_prompt(-1)
        _wayland_cycle_right = lambda: _cycle_prompt(1)
    else:
        _wayland_cycle_left = _cycle_left_chord
        _wayland_cycle_right = _cycle_right_chord
    # If no hotkey is configured, prompt the user to press one interactively.
    if not cfg["hotkey"]:
        print("  No hotkey configured.")
        backend = cfg["hotkey_backend"]
        settle_sec = cfg["hotkey_settle_sec"]
        detection_timeout = cfg.get("hotkey_detection_timeout_s", 30)
        portal_editor_timeout = cfg.get("wayland_portal_v2_editor_timeout_s", 120)
        extra_bindings = _build_extra_bindings(cfg)
        detected = _detect_hotkey(
            settle_sec=settle_sec,
            backend=backend if backend != "auto" else None,
            use_portal_editor=cfg.get("wayland_globalshortcuts_v2_use_portal_editor", False),
            timeout=detection_timeout,
            portal_editor_timeout=portal_editor_timeout,
            extra_bindings=extra_bindings,
        )
        if detected is not None:
            bk = backend if backend != "auto" else _detect_hk_backend()
            tagged = f"{detected} [{bk}]"
            # Offer to auto-configure before persisting — if user Ctrl+C's
            # out of the prompt, the hotkey is not saved.
            do_save = True
            if bk == "wayland":
                try:
                    from .hotkey.wayland.labwc import detect_compositor, auto_configure
                    comp = detect_compositor()
                    if comp in ("wayfire", "labwc"):
                        answer = input(f"  Auto-configure {comp} binding? [y/N] ").strip().lower()
                        if answer in ("y", "yes"):
                            ok, msg = auto_configure(detected)
                            if ok:
                                print(f"  Added to ~/.config/{comp}/ config.")
                                _print_restart_instructions(comp)
                            else:
                                print(f"  {msg}")
                                if "already exists" in msg:
                                    _print_restart_instructions(comp)
                except (KeyboardInterrupt, EOFError):
                    print("\nExiting.")
                    sys.exit(0)
            if do_save:
                cfg_module.set_key("hotkey", tagged, custom=config_path)
                cfg["hotkey"] = tagged
                print(f"  Hotkey saved: {tagged}")
        else:
            print("  No hotkey detected. Use --set-hotkey to configure one later.")
            print()

    _setup_hotkey(cfg)
    _setup_pause_key(cfg)

    raw_index = cfg["device_index"]
    device_index = _resolve_device(cfg["device_name"], None if raw_index == "" else raw_index)

    # No device configured → interactive selection
    if device_index is None:
        result = _select_device_interactive()
        if result is None:
            sys.exit(0)
        sel_name, device_index = result
        cfg_module.set_key("device_name", sel_name, custom=config_path)
        cfg["device_name"] = sel_name
        cfg["device_index"] = ""

    # Try to create AudioRecorder, with interactive recovery if the
    # configured device doesn't exist on this system.
    for attempt in range(2):
        if device_index is not None and device_index != FAKE_MIC_INDEX:
            import sounddevice as sd
            dev = sd.query_devices(device_index)
            ha = sd.query_hostapis()[dev["hostapi"]]
            _device_name = f'{dev["name"]}  [{ha["name"]}]  {dev["default_samplerate"]:.0f} Hz'
        elif device_index == FAKE_MIC_INDEX:
            _device_name = FAKE_MIC_NAME
        try:
            _recorder = AudioRecorder(
                rate=cfg["sample_rate"],
                channels=cfg["channels"],
                chunk_sec=cfg["chunk_duration"],
                pre_roll_ms=cfg["pre_roll_ms"],
                device_index=device_index,
                prealloc_sec=cfg["audio_resampling_prealloc_c_buffer_sec"],
                idle_timeout_sec=cfg["audio_prealloc_idle_timeout_sec"],
                post_pad_sec=cfg["post_pad_sec"],
                wav_sample_width=cfg["wav_sample_width"],
            )
            break
        except Exception as e:
            # Fake mic should never fail — re-raise for real devices only.
            if device_index == FAKE_MIC_INDEX:
                logger.error("Fake microphone failed unexpectedly: %s", e)
                sys.exit(1)
            # Check if the configured device actually exists and supports input
            import sounddevice as sd
            all_devs = sd.query_devices()
            dev_exists = False
            dev_name = str(device_index) if device_index is not None else "None"
            if device_index is not None:
                for d in all_devs:
                    if d["index"] == device_index and d["max_input_channels"] > 0:
                        dev_exists = True
                        dev_name = d["name"]
                        # Device exists but channels may be wrong
                        if cfg["channels"] > d["max_input_channels"]:
                            logger.error(
                                "Device '%s' supports %d channel(s), but config requests %d.\n"
                                "  Fix with:  --set channels %d",
                                d["name"], d["max_input_channels"],
                                cfg["channels"], d["max_input_channels"],
                            )
                            sys.exit(1)
                        break
            if not dev_exists and attempt == 0:
                logger.error(
                    "Configured device %s not found or not an input device.\n"
                    "  Available input devices:",
                    dev_name,
                )
                for d in all_devs:
                    if d["max_input_channels"] > 0:
                        ha = sd.query_hostapis()[d["hostapi"]]["name"]
                        logger.error("    %d: %s  [%s]", d["index"], d["name"], ha)
                logger.error("  Select one with:  --set device_index <number>")
                logger.error("  Or clear device_index and use device_name instead:")
                logger.error("    --set device_index \"\"")
                result = _select_device_interactive()
                if result is None:
                    sys.exit(1)
                sel_name, device_index = result
                cfg_module.set_key("device_name", sel_name, custom=config_path)
                cfg["device_name"] = sel_name
                cfg["device_index"] = ""
            else:
                logger.error("Failed to open audio device: %s", e)
                sys.exit(1)

    global _prompt_registry, _active_prompt_name, _prompt_names, _llm_active

    prompts_path = cfg_module.prompts_dir_path(config_path)
    _prompt_registry = PromptRegistry(prompts_path)
    if cfg["llm_enabled"]:
        _prompt_registry.ensure_defaults()
    _prompt_names = [p.slug for p in _prompt_registry.list()]
    _active_prompt_name = cfg["active_prompt"]
    if _active_prompt_name not in _prompt_names:
        _active_prompt_name = _prompt_names[0] if _prompt_names else DEFAULT_CLEANUP_SLUG
    _llm_active = cfg["llm_enabled"]

    llm_client = create_llm_client(cfg) if cfg["llm_enabled"] else None
    stt_fmt = _resolve_stt_response_format(cfg)
    _dispatcher = Dispatcher(
        stt_url=cfg["stt_url"],
        stt_response_format=stt_fmt,
        stt_field_name=cfg["stt_field_name"],
        stt_file_name=cfg["stt_file_name"],
        stt_mime_type=cfg["stt_mime_type"],
        stt_timeout=cfg["stt_timeout"],
        stt_max_retries=cfg["stt_max_retries"],
        stt_api_key=cfg.get("stt_api_key", ""),
        llm_enabled=cfg["llm_enabled"],
        llm_max_retries=cfg["llm_max_retries"],
        llm_fallback_paste=cfg["llm_fallback_paste"],
        llm_client=llm_client,
    )

    _log_startup_info(cfg, config_path)

    def _mods_from_state(state):
        """Convert X11 event.state modifier bits to STT-Flow modifier names."""
        mods = set()
        if state & 1:
            mods.add("shift")
        if state & 4:
            mods.add("ctrl")
        if state & 8:
            mods.add("alt")
        if state & 64:
            mods.add("cmd")
        return mods

    def on_key(key, is_press, state, keycode):
        """X11 runtime callback with full event info.

        Reads modifiers from event.state instead of relying on
        separate modifier keypress events.
        """
        global _held_mods
        if is_press:
            _held_mods = _mods_from_state(state)
        if is_press:
            on_press(key)
        else:
            on_release(key)

    backend = cfg["hotkey_backend"]
    if backend == "auto":
        backend = None
    is_x11 = (backend == "x11" or _detect_hk_backend() == "x11")
    is_wayland = (backend == "wayland" or _detect_hk_backend() == "wayland")
    builtin_keys = ["f6", "f7", "f8", "f9", "f10"]
    # Add the pause key's trigger (strip modifiers if any)
    if cfg.get("pause_key"):
        pk_raw = cfg["pause_key"].lower().replace(" ", "")
        pk_parts = pk_raw.split("+")
        pk_trigger = pk_parts[-1].strip("<>")
        if pk_trigger not in builtin_keys:
            builtin_keys.append(pk_trigger)
    if is_x11:
        listener = create_listener(on_key=on_key, backend=backend, hotkey=cfg["hotkey"], extra_keys=builtin_keys, release_timeout_ms=cfg.get("x11_release_timeout_ms", 10), physmod_poll_ms=cfg.get("x11_physmod_poll_ms", 20))
    elif is_wayland:
        # Build extra bindings for Wayfire from built-in and configured keys.
        _compiled_bindings = {}
        if "f6" in builtin_keys:
            _compiled_bindings["stt_flow_pause"] = "f6"
        # Only register pause-recording binding in toggle mode.
        if _toggle_mode and cfg.get("pause_key"):
            _compiled_bindings["stt_flow_pause_recording"] = cfg["pause_key"]
        if "f7" in builtin_keys:
            _compiled_bindings["stt_flow_toggle_mode"] = "f7"
        if "f8" in builtin_keys:
            _compiled_bindings["stt_flow_llm_prompt_switch_left"] = "f8"
        if "f9" in builtin_keys:
            _compiled_bindings["stt_flow_llm_prompt_switch_right"] = "f9"
        if "f10" in builtin_keys:
            _compiled_bindings["stt_flow_toggle_llm"] = "f10"
        # Only register a dedicated reload binding if a key is configured.
        if reload_key:
            _compiled_bindings["stt_flow_reload_llm_prompts"] = reload_key
        listener = create_listener(
            on_press=on_press, on_release=on_release,
            on_wayland_shortcut=on_wayland_shortcut,
            on_action=on_wayland_action,
            extra_bindings=_compiled_bindings,
            backend=backend, hotkey=cfg["hotkey"],
            extra_keys=builtin_keys,
            release_timeout_ms=cfg.get("x11_release_timeout_ms", 10),
            physmod_poll_ms=cfg.get("x11_physmod_poll_ms", 20),
            toggle_mode=_toggle_mode,
            command_xml_path=cfg.get("wayland_wayfire_command_xml", ""),
            portal_timeout=_wayland_portal_timeout,
            labwc_repeat_rate=cfg.get("wayland_labwc_repeat_rate", 0),
            labwc_overwrite_repeat=cfg.get("wayland_labwc_overwrite_repeat", False),
            labwc_repeat_delay=cfg.get("wayland_labwc_repeat_delay_ms", -1),
            labwc_overwrite_repeat_delay=cfg.get("wayland_labwc_overwrite_repeat_delay", False),
            wayland_globalshortcuts_startup_reconciliation_enabled=cfg.get("wayland_globalshortcuts_startup_reconciliation_enabled", True),
            wayland_globalshortcuts_startup_auto_reconfigure=cfg.get("wayland_globalshortcuts_startup_auto_reconfigure", True),
            wayland_create_desktop_entry_file=cfg.get("wayland_create_desktop_entry_file", True),
            wayland_portal_app_id=cfg.get("wayland_portal_app_id", "org.sttflow.STTFlow"),
            wayland_globalshortcuts_exit_on_sync_failure=cfg.get("wayland_globalshortcuts_exit_on_sync_failure", False),
            wayland_globalshortcuts_trigger_template=cfg.get("wayland_globalshortcuts_trigger_template", ""),
            wayland_globalshortcuts_trigger_placeholder=cfg.get("wayland_globalshortcuts_trigger_placeholder", "{key}"),
            wayland_globalshortcuts_strict_trigger_matching=cfg.get("wayland_globalshortcuts_strict_trigger_matching", False),
            wayland_globalshortcuts_reconfigure_delay_ms=cfg.get("wayland_globalshortcuts_reconfigure_delay_ms", 500),
            use_globalshortcuts_when_available=cfg.get("use_globalshortcuts_when_available", True),
            wayland_backend=cfg.get("wayland_backend", ""),
        )
    else:
        listener = create_listener(on_press=on_press, on_release=on_release, backend=backend, hotkey=cfg["hotkey"], extra_keys=builtin_keys, release_timeout_ms=cfg.get("x11_release_timeout_ms", 10), physmod_poll_ms=cfg.get("x11_physmod_poll_ms", 20))
    global _wayland_listener, _wayland_caps
    if is_wayland:
        _wayland_listener = listener
    listener.start()
    if is_wayland:
        try:
            while True:
                caps = getattr(listener, 'capabilities', None) or {}
                if caps:
                    _wayland_caps = caps
                    logger.debug("Backend caps: %s", caps)
                    repeatable = caps.get("repeatable", False)
                    has_release = caps.get("release", False)

                    # Apply GNOME repeat settings from caps (config overrides take priority).
                    if "gnome_repeat_interval" in caps:
                        gnome_interval = caps["gnome_repeat_interval"]
                        gnome_delay = caps.get("gnome_repeat_delay", 500)
                        gnome_cfg_delay = cfg.get("wayland_gnome_repeat_delay_ms", -1)
                        gnome_cfg_interval = cfg.get("wayland_gnome_repeat_interval_ms", -1)
                        if gnome_cfg_delay >= 0:
                            _wayland_repeat_initial_ms = gnome_cfg_delay
                        elif gnome_delay > 0:
                            _wayland_repeat_initial_ms = gnome_delay + 50  # margin
                        if gnome_cfg_interval >= 0:
                            _wayland_repeat_rate_hz = 1000 // gnome_cfg_interval
                        elif gnome_interval > 0:
                            _wayland_repeat_rate_hz = 1000 // gnome_interval
                        logger.info(
                            "GNOME repeat: delay=%dms interval=%dms → initial=%dms rate=%dHz",
                            gnome_delay, gnome_interval,
                            _wayland_repeat_initial_ms, _wayland_repeat_rate_hz,
                        )

                    # Auto-calculate debounce and initial delay from Labwc-specfic caps.
                    if "labwc_repeat_rate" in caps:
                        labwc_rate = caps["labwc_repeat_rate"]
                        labwc_delay = caps.get("labwc_repeat_delay", 600)
                        if _wayland_debounce_ms < 0 and labwc_rate > 0:
                            _wayland_debounce_ms = max(50, int((1000 / labwc_rate) * 2.5))
                            logger.debug("Auto-calculated debounce=%dms from repeatRate=%d",
                                         _wayland_debounce_ms, labwc_rate)
                        if _wayland_repeat_delay_ms < 0 and labwc_delay > 0:
                            _wayland_repeat_initial_ms = labwc_delay + _wayland_labwc_margin_ms
                            logger.debug("Auto-calculated initial_ms=%dms from repeatDelay=%d",
                                         _wayland_repeat_initial_ms, labwc_delay)

                    if not repeatable and not has_release:
                        _compiled_bindings.pop("stt_flow_toggle_mode", None)
                        if not _toggle_mode:
                            _toggle_mode = True
                        print("  Push-to-talk not available — only toggle mode supported.")
                        try:
                            from .hotkey.wayland.labwc import sync_wayfire_bindings
                            sync_wayfire_bindings(_compiled_bindings)
                        except Exception:
                            pass
                    break
                if not listener.is_alive:
                    logger.debug("Wayland listener died before caps arrived")
                    break
                time.sleep(0.05)
        except KeyboardInterrupt:
            print("\nExiting.")
            sys.exit(0)
        if not _wayland_caps:
            caps_at_end = getattr(listener, 'capabilities', None)
            alive = getattr(listener, 'is_alive', False)
            logger.debug("Wayland caps never arrived — caps=%s alive=%s", caps_at_end, alive)

    elapsed = time.time() - _start_time
    logger.info("Startup complete  (%.2fs)", elapsed)

    if _configured_hk_backend:
        active_bk = cfg["hotkey_backend"]
        if active_bk == "auto":
            active_bk = _detect_hk_backend()
        if _configured_hk_backend != active_bk:
            logger.warning(
                "Hotkey was configured with '%s' backend but '%s' "
                "is active — the hotkey may not work.",
                _configured_hk_backend, active_bk,
            )

    if hasattr(listener, '_tap_ready'):
        listener._tap_ready.wait(timeout=5.0)
    elif not listener.is_alive:
        # Thread died immediately — give it a moment to set _failed.
        time.sleep(0.05)
    if getattr(listener, '_failed', False):
        logger.error("Hotkey listener failed to start — see log above for details.")
        sys.exit(1)

    def stop(signum, frame):
        global _shutdown
        if _shutdown:
            print("\n  Force exiting.", file=sys.stderr)
            os._exit(1)
        _shutdown = True
        logger.info("Shutting down ...")
        try:
            listener.stop()
        except Exception:
            pass
        if _recorder:
            try:
                _recorder.close()
            except Exception:
                pass
        if _dispatcher:
            try:
                _dispatcher.close()
            except Exception:
                pass
        if is_wayland:
            try:
                from .hotkey.wayland.labwc import cleanup_wayfire_bindings, cleanup_labwc_bindings
                cleanup_wayfire_bindings()
                cleanup_labwc_bindings()
            except Exception:
                pass
            try:
                from .paste._linux import close_remote_desktop_portal_protocol
                close_remote_desktop_portal_protocol()
            except Exception:
                pass
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    while listener.is_alive and not _shutdown:
        listener.join(timeout=0.5)
    if _shutdown:
        # Wait for the listener thread to finish its cleanup (e.g. GSettings writes).
        if listener.is_alive:
            listener.join(timeout=5.0)
        logger.info("Exiting.")
    elif getattr(listener, '_running', False):
        logger.error("Hotkey listener thread died unexpectedly — exiting")


def _log_startup_info(cfg: dict, config_path: str | None = None):
    available = _check_linux_tools()

    logger.info("=" * 50)
    logger.info("STT-Flow started  (PID %d)", os.getpid())
    logger.info("  Config:       %s", cfg_module.get_path(config_path))

    hk_backend_active = cfg["hotkey_backend"]
    if hk_backend_active == "auto":
        hk_backend_active = _detect_hk_backend()

    if not has_c():
        logger.info("  C speedups:   NO — run: ./scripts/compile.sh --c-speedups-only")
    elif C_PROFILE == "safe":
        logger.info("  C speedups:   safe (portable) — for a faster native build for this machine: ./scripts/compile.sh --c-speedups-only")
    else:
        logger.info("  C speedups:   native (optimized) — a portable 'safe' build is also available")
    logger.info("  Mic:          %s", _device_name or "default")
    logger.info("  Mode:         %s", "toggle" if cfg["toggle_mode"] else "push-to-talk")
    logger.info("  STT URL:      %s", cfg["stt_url"])
    logger.info("  LLM:          %s", cfg["llm_enabled"])
    if _dispatcher.llm_enabled:
        prompt_cfg = _prompt_registry.get(_active_prompt_name) if _prompt_registry else None
        display = f"{prompt_cfg.name} ({_active_prompt_name})" if prompt_cfg else _active_prompt_name
        logger.info("  LLM prompt:   %s", display)
    logger.info("  Paste method: %s", cfg["paste_method"])
    logger.info("  Clipboard-free: %s", cfg["clipboard_free"])
    if cfg["history_enabled"]:
        hist_dir = cfg["history_dir"] or cfg_module.get_path(config_path).parent / "history"
        logger.info("  History:      ON")
        logger.info("  History artifacts: %s", cfg["history_include"])
        logger.info("  History location: %s", hist_dir)
        valid = {"audio", "transcript", "llm", "metadata"}
        unknown = [k for k in cfg["history_include"] if k not in valid]
        if unknown:
            logger.warning(
                "  Unknown history artifacts: %s. Valid: %s",
                unknown, sorted(valid),
            )
    else:
        logger.info("  History:      OFF")
    if available is not None:
        if "remote_desktop_portal_protocol" in available:
            logger.info("  Linux tools:  %s", available)
        elif not available:
            logger.info(
                "  Linux tools:  none — install one:\n"
                "    xdotool  X11 only\n"
                "    wtype    Wayland only\n"
                "    ydotool  works on both (daemon optional, improves latency)\n"
                "  Install:  sudo apt install wtype\n"
                "  No sudo? Download the binary from the project's releases page\n"
                "  and place it in ~/.local/bin/ (must be in your PATH)."
            )
        else:
            logger.info("  Linux tools:  %s", available)
    raw_hk = cfg['hotkey']
    # Strip display tags but keep backend tags: "` [display:`] [windows]" → "` [windows]"
    display_hk = raw_hk
    import re as _re
    display_hk = _re.sub(r'\s*\[display:[^\]]*\]', '', display_hk)
    _legend = [f"  ──────────────────────", "", f"  Hotkey:        {display_hk}"]
    _action_legend = [
        ("stt_flow_pause", f"                 F6           toggle hotkey listener"),
        ("stt_flow_toggle_mode", f"                 F7           switch push-to-talk/toggle"),
        ("stt_flow_pause_recording", f"                 {cfg['pause_key'].upper():<12} pause recording"),
        ("stt_flow_llm_prompt_switch_left", f"                 F8/F9        cycle prompts"),
        ("stt_flow_reload_llm_prompts", f"                 F8+F9        reload prompts"),
        ("stt_flow_toggle_llm", f"                 F10          LLM on/off"),
    ]
    _legend.extend(line for aid, line in _action_legend if _is_action_registered(aid))
    _legend.extend(["", f"  ──────────────────────"])
    print("\n".join(_legend))
    logger.info("=" * 50)


def _check_linux_tools() -> str | None:
    if platform.system() != "Linux":
        return None
    found = []
    for tool in ("xdotool", "wtype", "ydotool"):
        try:
            subprocess.run(["which", tool], check=True, capture_output=True)
            found.append(tool)
        except Exception:
            pass
    # Also probe the RemoteDesktop portal.
    rdp = False
    try:
        from .paste._remote_desktop import RemoteDesktopInjector
        rdp = RemoteDesktopInjector.check_available()
    except Exception:
        pass
    if rdp:
        found.append("remote_desktop_portal_protocol")
    return ", ".join(found) if found else ""


def _flush_stdin():
    """Discard any pending input in stdin."""
    import os as _os
    if _os.name == "nt":
        import msvcrt as _m
        while _m.kbhit():
            _m.getch()
    else:
        import select as _sel
        import sys as _sys
        while _sel.select([_sys.stdin], [], [], 0)[0]:
            _sys.stdin.read(1)


if __name__ == "__main__":
    main()

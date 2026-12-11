import logging
import select
import threading
import time
from Xlib import X, XK, display, Xutil, error as XError
from Xlib.protocol import rq

from .keys import Key, KeyCode

logger = logging.getLogger("stt-flow.hotkey.x11")

_SHIFT_MASK = X.ShiftMask
_CONTROL_MASK = X.ControlMask
_MOD1_MASK = X.Mod1Mask
_MOD4_MASK = X.Mod4Mask

# XKB constants
_XKB_OPCODE = None
_XKB_USE_EXTENSION = 0
_XKB_PER_CLIENT_FLAGS = 21
_XKB_USE_CORE_KBD = 0x0100
_XKB_DETECTABLE_AUTO_REPEAT = 1 << 0

# Lock-key modifier variants to register for each shortcut
_LOCK_VARIANTS = [0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask]

# Physical (left/right-specific) modifier names → (X11 keysym name, X11 mask)
_PHYSICAL_MODIFIERS = {
    "shift_l": ("Shift_L", X.ShiftMask),
    "shift_r": ("Shift_R", X.ShiftMask),
    "ctrl_l": ("Control_L", X.ControlMask),
    "ctrl_r": ("Control_R", X.ControlMask),
    "alt_l": ("Alt_L", X.Mod1Mask),
    "alt_r": ("Alt_R", X.Mod1Mask),
    "cmd_l": ("Super_L", X.Mod4Mask),
    "cmd_r": ("Super_R", X.Mod4Mask),
}

# Alternative keysym names to try when the primary keysym doesn't resolve
# to a keycode.  Keyboards and layouts vary — Right Alt is especially
# prone to being mapped as ISO_Level3_Shift (AltGr) instead of Alt_R.
_ALT_KEYSYM_NAMES = {
    "alt_r": "ISO_Level3_Shift",
    "alt_l": "ISO_Level3_Shift",
}

# Map STT-Flow key names to X11 keysym names
_KEY_NAME_TO_X11 = {
    "space": "space",
    "enter": "Return",
    "tab": "Tab",
    "esc": "Escape",
    "backspace": "BackSpace",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "page_up": "Page_Up",
    "page_down": "Page_Down",
    "left": "Left",
    "right": "Right",
    "up": "Up",
    "down": "Down",
    "menu": "Menu",
    "pause": "Pause",
    "print_screen": "Print",
    "scroll_lock": "Scroll_Lock",
    "caps_lock": "Caps_Lock",
    "num_lock": "Num_Lock",
    "`": "grave",
    "~": "asciitilde",
    "-": "minus",
    "=": "equal",
    "[": "bracketleft",
    "]": "bracketright",
    "\\": "backslash",
    ";": "semicolon",
    "'": "apostrophe",
    ",": "comma",
    ".": "period",
    "/": "slash",
    "f1": "F1", "f2": "F2", "f3": "F3", "f4": "F4",
    "f5": "F5", "f6": "F6", "f7": "F7", "f8": "F8",
    "f9": "F9", "f10": "F10", "f11": "F11", "f12": "F12",
}

# Map STT-Flow modifier names to X11 masks
_MOD_NAME_TO_MASK = {
        "ctrl": X.ControlMask, "ctrl_l": X.ControlMask, "ctrl_r": X.ControlMask,
        "shift": X.ShiftMask, "shift_l": X.ShiftMask, "shift_r": X.ShiftMask,
        "alt": X.Mod1Mask, "alt_l": X.Mod1Mask, "alt_r": X.Mod1Mask,
        "cmd": X.Mod4Mask, "cmd_l": X.Mod4Mask, "cmd_r": X.Mod4Mask,
    }



def _build_key_map():
    XK.load_keysym_group("xkb")
    m = {}
    pairs = [
        ("Escape", Key.esc),
        ("Tab", Key.tab),
        ("Return", Key.enter),
        ("space", Key.space),
        ("Delete", Key.delete),
        ("BackSpace", Key.backspace),
        ("Home", Key.home),
        ("End", Key.end),
        ("Page_Up", Key.page_up),
        ("Page_Down", Key.page_down),
        ("Insert", Key.insert),
        ("Menu", Key.menu),
        ("Pause", Key.pause),
        ("Print", Key.print_screen),
        ("Scroll_Lock", Key.scroll_lock),
        ("Caps_Lock", Key.caps_lock),
        ("Num_Lock", Key.num_lock),
        ("Shift_L", Key.shift_l),
        ("Shift_R", Key.shift_r),
        ("Control_L", Key.ctrl_l),
        ("Control_R", Key.ctrl_r),
        ("Alt_L", Key.alt_l),
        ("Alt_R", Key.alt_r),
        ("ISO_Level3_Shift", Key.alt_gr),
        ("Super_L", Key.cmd_l),
        ("Super_R", Key.cmd_r),
        ("F1", Key.f1),
        ("F2", Key.f2),
        ("F3", Key.f3),
        ("F4", Key.f4),
        ("F5", Key.f5),
        ("F6", Key.f6),
        ("F7", Key.f7),
        ("F8", Key.f8),
        ("F9", Key.f9),
        ("F10", Key.f10),
        ("F11", Key.f11),
        ("F12", Key.f12),
        ("Left", Key.left),
        ("Right", Key.right),
        ("Up", Key.up),
        ("Down", Key.down),
    ]
    for name, key in pairs:
        ks = XK.string_to_keysym(name)
        if ks:
            m[ks] = key
    return m


_KEY_MAP = _build_key_map()


def _parse_hotkey(hotkey_str):
    """Parse a hotkey string like '<ctrl>+<shift>+space' into (key_name, modifier_mask, physical_modifiers).

    Strips metadata tags like [display:...] [backend] before parsing.
    Returns (key_name_lowercase, modifier_mask, physical_modifiers_set)
    where modifier_mask is the OR'd X11 mask for XGrabKey registration,
    and physical_modifiers is a set of side-specific modifier names
    (e.g. {"shift_r"}) or empty set for generic modifiers.
    """
    raw = hotkey_str
    # Strip trailing metadata tags: "d [display:d][x11]" → "d"
    while " [" in raw and raw.endswith("]"):
        raw, _, _ = raw.rpartition(" [")
        raw = raw.rstrip()
    parts = raw.lower().replace(" ", "").split("+")
    mods = []
    physical_mods = set()
    key_name = None
    for p in parts:
        stripped = p.strip("<>")
        mask = _MOD_NAME_TO_MASK.get(stripped)
        if mask is not None:
            mods.append(mask)
            if stripped in _PHYSICAL_MODIFIERS:
                physical_mods.add(stripped)
        else:
            key_name = stripped
    modifier_mask = 0
    for m in mods:
        modifier_mask |= m
    return key_name, modifier_mask, physical_mods


def _register_shortcut(disp, root, key_name, modifier_mask, lock_variants):
    """Register a single shortcut via XGrabKey with lock-key variants.

    Uses owner_events=True so the grabbed key event still reaches
    the focused application (detection, not suppression). Returns
    True if at least one variant was registered.
    """
    x11_name = _KEY_NAME_TO_X11.get(key_name, key_name)
    keysym = XK.string_to_keysym(x11_name)
    if not keysym:
        logger.warning("X11 keysym not found for '%s' (x11 name: '%s')", key_name, x11_name)
        return False
    keycode = disp.keysym_to_keycode(keysym)
    if not keycode:
        logger.warning("X11 keycode not found for '%s' (keysym: %s)", key_name, keysym)
        return False

    registered = False
    for lock in lock_variants:
        try:
            root.grab_key(keycode, modifier_mask | lock, True, X.GrabModeAsync, X.GrabModeAsync)
            registered = True
        except XError.BadAccess:
            pass
        except XError.XError:
            pass
    if registered:
        logger.info("X11 registered: %s (mods=0x%04x, keycode=%d)", key_name, modifier_mask, keycode)
    return registered


def _register_builtins(disp, root, extra_keys=None):
    """Register F5-F10 as built-in shortcuts."""
    for name in (extra_keys or ["f6", "f7", "f8", "f9", "f10"]):
        registered = _register_shortcut(disp, root, name, 0, _LOCK_VARIANTS)
        if not registered:
            logger.warning("Could not register %s — may conflict with desktop", name.upper())


class _XkbUseExtension(rq.ReplyRequest):
    _request = rq.Struct(
        rq.Card8("opcode"),
        rq.Opcode(_XKB_USE_EXTENSION),
        rq.RequestLength(),
        rq.Card16("wanted_major"),
        rq.Card16("wanted_minor"),
    )
    _reply = rq.Struct(
        rq.ReplyCode(),
        rq.Bool("supported"),
        rq.Card16("sequence_number"),
        rq.ReplyLength(),
        rq.Card16("server_major"),
        rq.Card16("server_minor"),
        rq.Pad(20),
    )


class _XkbPerClientFlags(rq.ReplyRequest):
    _request = rq.Struct(
        rq.Card8("opcode"),
        rq.Opcode(_XKB_PER_CLIENT_FLAGS),
        rq.RequestLength(),
        rq.Card16("device_spec"),
        rq.Pad(2),
        rq.Card32("change"),
        rq.Card32("value"),
        rq.Card32("ctrls_to_change"),
        rq.Card32("auto_ctrls"),
        rq.Card32("auto_ctrl_values"),
    )
    _reply = rq.Struct(
        rq.ReplyCode(),
        rq.Card8("device_id"),
        rq.Card16("sequence_number"),
        rq.ReplyLength(),
        rq.Card32("supported"),
        rq.Card32("value"),
        rq.Card32("auto_ctrls"),
        rq.Card32("auto_ctrl_values"),
        rq.Pad(8),
    )


def _enable_xkb_detectable_autorepeat(disp):
    """Enable XKB DetectableAutoRepeat on the display connection."""
    global _XKB_OPCODE
    if _XKB_OPCODE is None:
        ext = disp.query_extension("XKEYBOARD")
        if not ext:
            logger.warning("XKB extension not available — auto-repeat handling may be unreliable")
            return False
        _XKB_OPCODE = ext.major_opcode

    try:
        use_ext = _XkbUseExtension(
            display=disp.display, opcode=_XKB_OPCODE,
            wanted_major=1, wanted_minor=0,
        )
        if not use_ext.supported:
            logger.warning("XKB UseExtension not supported — auto-repeat handling may be unreliable")
            return False

        result = _XkbPerClientFlags(
            display=disp.display, opcode=_XKB_OPCODE,
            device_spec=_XKB_USE_CORE_KBD,
            change=_XKB_DETECTABLE_AUTO_REPEAT,
            value=_XKB_DETECTABLE_AUTO_REPEAT,
            ctrls_to_change=0,
            auto_ctrls=0,
            auto_ctrl_values=0,
        )
        enabled = bool(
            (result.supported & _XKB_DETECTABLE_AUTO_REPEAT)
            and (result.value & _XKB_DETECTABLE_AUTO_REPEAT)
        )
        logger.info("XKB DetectableAutoRepeat: %s", "enabled" if enabled else "failed")
        return enabled
    except Exception as e:
        logger.warning("XKB DetectableAutoRepeat failed: %s — auto-repeat handling may be unreliable", e)
        return False


def create_listener(on_press=None, on_release=None, hotkey=None, extra_keys=None, release_timeout_ms=None, setup_mode=False, on_key=None, physmod_poll_ms=None, **kwargs):
    return _X11Listener(on_press, on_release, hotkey, extra_keys, release_timeout_ms, setup_mode, on_key, physmod_poll_ms)


class _X11Listener:
    def __init__(self, on_press=None, on_release=None, hotkey=None, extra_keys=None, release_timeout_ms=None, setup_mode=False, on_key=None, physmod_poll_ms=None):
        self._on_press = on_press
        self._on_release = on_release
        self._on_key = on_key
        self._hotkey = hotkey
        self._extra_keys = extra_keys
        self._setup_mode = setup_mode
        ms = release_timeout_ms if (release_timeout_ms or 0) > 0 else 10
        self._release_timeout = ms / 1000.0
        phys_poll = physmod_poll_ms if (physmod_poll_ms or 0) > 0 else 20
        self._physmod_poll_interval = phys_poll / 1000.0
        self._stop_event = threading.Event()
        self._stopped_event = threading.Event()
        self._thread = None
        self._disp = None
        self._pressed_keys: set[int] = set()
        # Physical modifier detection state (lazy-initialized in _register_hotkey)
        self._needs_physical_modifiers = False
        self._physical_modifiers: set[str] = set()
        self._physical_modifier_keycodes: dict[str, int] = {}
        self._trigger_keycode: int | None = None

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._stopped_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()

    def wait_stopped(self, timeout=None):
        return self._stopped_event.wait(timeout=timeout)

    @property
    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def _register_hotkey(self, root):
        """Parse and register the configured hotkey + built-in function keys."""
        _register_builtins(self._disp, root, self._extra_keys)
        if not self._hotkey:
            return
        key_name, modifier_mask, physical_mods = _parse_hotkey(self._hotkey)
        if not key_name:
            logger.warning("Could not parse hotkey: %s", self._hotkey)
            return
        _register_shortcut(self._disp, root, key_name, modifier_mask, _LOCK_VARIANTS)

        # Resolve physical modifier keycodes and trigger keycode if needed.
        self._needs_physical_modifiers = bool(physical_mods)
        if self._needs_physical_modifiers:
            self._physical_modifiers = physical_mods
            # Resolve trigger keycode.
            x11_name = _KEY_NAME_TO_X11.get(key_name, key_name)
            trigger_ks = XK.string_to_keysym(x11_name)
            if trigger_ks:
                self._trigger_keycode = self._disp.keysym_to_keycode(trigger_ks)
                if not self._trigger_keycode:
                    # Fallback: search all keycodes for the trigger keysym.
                    self._trigger_keycode = self._find_keycode_for_keysym(trigger_ks)
                    if not self._trigger_keycode:
                        logger.warning("Could not resolve keycode for trigger '%s'", key_name)
            else:
                logger.warning("Could not resolve keysym for trigger '%s'", key_name)
            # Resolve each required physical modifier keycode.
            found_any = False
            for phys_name in physical_mods:
                entry = _PHYSICAL_MODIFIERS.get(phys_name)
                if not entry:
                    logger.warning("Unknown physical modifier '%s'", phys_name)
                    continue
                phys_ks = XK.string_to_keysym(entry[0])
                if not phys_ks:
                    logger.warning("Could not resolve keysym for physical modifier '%s'", phys_name)
                    continue
                kc = self._disp.keysym_to_keycode(phys_ks)
                if not kc:
                    # Fallback: search all keycodes for this keysym.
                    kc = self._find_keycode_for_keysym(phys_ks)
                if kc:
                    self._physical_modifier_keycodes[phys_name] = kc
                    found_any = True
                    logger.info("Physical modifier '%s' → keycode %d", phys_name, kc)
                else:
                    # Also try common alternative keysym names.
                    alt_name = _ALT_KEYSYM_NAMES.get(phys_name)
                    if alt_name:
                        alt_ks = XK.string_to_keysym(alt_name)
                        if alt_ks:
                            kc = self._disp.keysym_to_keycode(alt_ks)
                            if not kc:
                                kc = self._find_keycode_for_keysym(alt_ks)
                            if kc:
                                self._physical_modifier_keycodes[phys_name] = kc
                                found_any = True
                                logger.info("Physical modifier '%s' → keycode %d (via %s)", phys_name, kc, alt_name)
                    if not kc:
                        logger.warning("Could not resolve keycode for physical modifier '%s' — discrimination disabled for this modifier", phys_name)
            # Only enable physical modifier checks if at least one keycode was resolved.
            self._needs_physical_modifiers = found_any

    def _grab_all_keys(self, root):
        """Grab all keys for hotkey setup/detection mode."""
        keycodes = set()
        for key in range(8, 256):
            kc = self._disp.keysym_to_keycode(key)
            if kc:
                keycodes.add(kc)

        special_names = [
            "Shift_L", "Shift_R",
            "Control_L", "Control_R",
            "Alt_L", "Alt_R",
            "Super_L", "Super_R",
            "F1", "F2", "F3", "F4", "F5", "F6", "F7",
            "F8", "F9", "F10", "F11", "F12",
            "Insert", "Delete", "Home", "End",
            "Page_Up", "Page_Down",
            "Left", "Right", "Up", "Down",
            "Menu", "Pause", "Print",
            "Scroll_Lock", "Caps_Lock", "Num_Lock",
        ]

        for name in special_names:
            ks = XK.string_to_keysym(name)
            kc = self._disp.keysym_to_keycode(ks)
            if kc:
                keycodes.add(kc)

        combos = [
            0, X.ShiftMask, X.ControlMask, X.Mod1Mask, X.Mod4Mask,
            X.LockMask, X.Mod2Mask, X.Mod3Mask, X.Mod5Mask,
            X.ShiftMask | X.LockMask, X.ControlMask | X.LockMask,
            X.Mod1Mask | X.LockMask, X.Mod4Mask | X.LockMask,
        ]

        for kc in keycodes:
            for modifiers in combos:
                try:
                    root.grab_key(kc, modifiers, True, X.GrabModeAsync, X.GrabModeAsync)
                except XError.BadAccess as e:
                    logger.debug("grab_key BadAccess: keycode=%d mods=0x%04x", kc, modifiers)
                except XError.XError as e:
                    logger.debug("grab_key error: keycode=%d mods=0x%04x %s", kc, modifiers, e)

    def _run(self):
        try:
            self._disp = display.Display()
            self._disp.display.set_error_handler(lambda *args: None)
            self._disp.display.error_classes[1] = XError.BadRequest
            self._disp.display.error_classes[2] = XError.BadValue

            detectable = _enable_xkb_detectable_autorepeat(self._disp)
            logger.info("XKB DetectableAutoRepeat: %s", "enabled" if detectable else "unsupported")

            root = self._disp.screen().root
            self._disp.sync()

            if self._hotkey:
                self._register_hotkey(root)
            elif self._setup_mode:
                self._grab_all_keys(root)
            else:
                _register_builtins(self._disp, root, self._extra_keys)

            if detectable:
                self._run_xkb_loop()
            else:
                self._run_fallback_loop()

        except Exception as e:
            logger.error("X11 listener failed: %s", e)
        finally:
            if self._disp:
                try:
                    root = self._disp.screen().root
                    root.ungrab_key(0, 0x8000)  # AnyKey, AnyModifier
                    self._disp.ungrab_keyboard(0)  # CurrentTime
                    self._disp.sync()
                    logger.debug("X11: passive grabs released")
                except Exception as e:
                    logger.exception("X11: cleanup error")
                try:
                    self._disp.close()
                    logger.debug("X11: display closed")
                except Exception as e:
                    logger.exception("X11: close error")
                self._disp = None
            self._stopped_event.set()

    def _run_xkb_loop(self):
        """Event loop for when XKB DetectableAutoRepeat is enabled.

        Uses select() on the X11 socket so keyboard events wake the
        listener immediately while still responding to the stop signal.
        Periodically checks physical modifier state for PTT mode.
        """
        fd = None
        try:
            fd = self._disp.display.fileno()
        except Exception:
            pass
        last_phys_check = 0.0
        while not self._stop_event.is_set():
            # Physical modifier PTT monitoring: if the trigger is pressed,
            # periodically verify the required physical modifiers are still held.
            if self._needs_physical_modifiers and self._trigger_keycode in self._pressed_keys:
                now = time.monotonic()
                if now - last_phys_check >= self._physmod_poll_interval:
                    last_phys_check = now
                    keymap = self._query_keymap()
                    if not self._physical_modifiers_match(keymap):
                        logger.debug("X11 PTT: required physical modifier released — synthesizing KeyRelease")
                        self._pressed_keys.discard(self._trigger_keycode)
                        self._dispatch_key(self._trigger_keycode, False, 0)

            # Check for already-buffered events first (no syscall).
            try:
                if self._disp.display.pending_events() > 0:
                    event = self._disp.next_event()
                    self._process_xkb_event(event)
                    continue
            except Exception:
                pass

            if fd is not None:
                r, _, _ = select.select([fd], [], [], 0.05)
                if not r:
                    continue
            else:
                self._stop_event.wait(timeout=0.05)
                continue

            # Drain all available events.
            while not self._stop_event.is_set():
                try:
                    if self._disp.display.pending_events() == 0:
                        break
                    event = self._disp.next_event()
                    self._process_xkb_event(event)
                except Exception:
                    break

    def _find_keycode_for_keysym(self, target_ks):
        """Search all keycodes (8-255) for one that produces target_ks.

        This is a robust fallback for when the forward lookup
        (keysym_to_keycode) fails — e.g. when a key's keysym doesn't
        match the expected name (Right Alt often generates
        ISO_Level3_Shift instead of Alt_R).
        """
        for kc in range(8, 256):
            try:
                if self._disp.keycode_to_keysym(kc, 0) == target_ks:
                    return kc
            except Exception:
                continue
        return 0

    def _query_keymap(self):
        """Return the current X11 keymap as a list of 32 integers (one bit per keycode).

        Each list item N contains the bits for keys 8N to 8N+7, with the
        least significant bit representing key 8N.
        """
        return self._disp.query_keymap()

    def _physical_modifiers_match(self, keymap):
        """Check all required physical modifier keycodes are pressed in the given keymap."""
        for kc in self._physical_modifier_keycodes.values():
            if not (keymap[kc // 8] & (1 << (kc % 8))):
                return False
        return True

    def _dispatch_key(self, keycode, is_press, state):
        """Route a key event through the appropriate callback.

        When _on_key is provided (setup mode), it receives the full event
        (key, is_press, modifier_state, keycode). Otherwise, the legacy
        on_press/on_release callbacks are used with just the key object.

        For physical-modifier hotkeys, validates that the required physical
        modifier keys are pressed before dispatching. Rejects the event and
        removes it from _pressed_keys on mismatch.
        """
        # Physical modifier validation for trigger key presses.
        if self._needs_physical_modifiers and is_press and keycode == self._trigger_keycode:
            keymap = self._query_keymap()
            if not self._physical_modifiers_match(keymap):
                logger.debug("X11: physical modifier mismatch for keycode %d — rejected", keycode)
                self._pressed_keys.discard(keycode)
                return

        key = _convert_keysym(self._disp.keycode_to_keysym(keycode, 0))
        if key is None:
            return

        if self._on_key is not None:
            try:
                self._on_key(key, is_press, state, keycode)
            except Exception:
                logger.exception("X11 on_key callback failed")
            return

        callback = self._on_press if is_press else self._on_release
        if callback is not None:
            try:
                callback(key)
            except Exception:
                logger.exception("X11 legacy callback failed")

    def _process_xkb_event(self, event):
        """Process a single X11 event in XKB mode."""
        try:
            ev_type = event.type
        except AttributeError:
            return
        if ev_type == X.KeyPress:
            keycode = event.detail
            if keycode in self._pressed_keys:
                return
            self._pressed_keys.add(keycode)
            self._dispatch_key(keycode, True, event.state)

        elif event.type == X.KeyRelease:
            keycode = event.detail
            self._pressed_keys.discard(keycode)
            self._dispatch_key(keycode, False, event.state)

    def _run_fallback_loop(self):
        """Event loop for when XKB DetectableAutoRepeat is unavailable.

        Single state machine: buffer a KeyRelease, then compare every
        subsequent event against it before processing.
        Periodically checks physical modifier state for PTT mode.
        """
        pending = None  # (keycode, ev_time, state)
        pending_wall = 0.0
        last_phys_check = 0.0

        def _fire_release(kc, st):
            self._pressed_keys.discard(kc)
            self._dispatch_key(kc, False, st)

        while not self._stop_event.is_set():
            # Physical modifier PTT monitoring: if the trigger is pressed,
            # periodically verify the required physical modifiers are still held.
            if self._needs_physical_modifiers and self._trigger_keycode in self._pressed_keys:
                now = time.monotonic()
                if now - last_phys_check >= self._physmod_poll_interval:
                    last_phys_check = now
                    keymap = self._query_keymap()
                    if not self._physical_modifiers_match(keymap):
                        logger.debug("X11 PTT: required physical modifier released — synthesizing KeyRelease")
                        self._pressed_keys.discard(self._trigger_keycode)
                        self._dispatch_key(self._trigger_keycode, False, 0)

            # Poll for events (non-blocking). Check BEFORE timeout so an
            # already-queued repeat KeyPress isn't beaten by the deadline.
            try:
                has_event = self._disp.display.pending_events() > 0
            except Exception:
                has_event = False

            # Timeout: only expire if no event is waiting.
            if pending is not None and not has_event and time.monotonic() - pending_wall > self._release_timeout:
                _fire_release(pending[0], pending[2])
                pending = None

            if has_event:
                try:
                    event = self._disp.next_event()
                except (XError.BadAccess, XError.BadDrawable, XError.BadMatch):
                    continue
                except AttributeError:
                    continue
                except Exception:
                    continue

                # ---- Before processing, resolve any pending release ----
                if pending is not None:
                    if (event.type == X.KeyPress
                            and event.detail == pending[0]
                            and event.time == pending[1]):
                        # Matching auto-repeat pair — discard both.
                        pending = None
                        continue
                    # Anything else: the pending release was real.
                    _fire_release(pending[0], pending[2])
                    pending = None

                # ---- Now process the current event ----
                try:
                    ev_type = event.type
                except AttributeError:
                    continue

                if ev_type == X.KeyPress:
                    kc = event.detail
                    if kc in self._pressed_keys:
                        continue
                    self._pressed_keys.add(kc)
                    self._dispatch_key(kc, True, event.state)

                elif ev_type == X.KeyRelease:
                    kc = event.detail
                    # Buffer this release; the next event will resolve it.
                    pending = (kc, event.time, event.state)
                    pending_wall = time.monotonic()

                # Non-key events: nothing to do (pending was already resolved)

            else:
                # No event available — sleep to avoid busy-spin.
                time.sleep(0.003 if pending is None else 0.001)


def _convert_keysym(keysym):
    if keysym is None or keysym == 0:
        return None

    if keysym in _KEY_MAP:
        return _KEY_MAP[keysym]

    if 0x61 <= keysym <= 0x7A:
        return KeyCode(chr(keysym))
    if 0x30 <= keysym <= 0x39:
        return KeyCode(chr(keysym))

    char = chr(keysym) if 0x20 <= keysym <= 0x7E else None
    if char:
        return KeyCode(char)

    return Key(f"keysym_{keysym}")

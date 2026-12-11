import logging
import threading

from Quartz import (
    CGEventTapCreate,
    CGEventTapEnable,
    CGEventGetFlags,
    kCGEventKeyDown,
    kCGEventKeyUp,
    kCGEventFlagsChanged,
    kCGHIDEventTap,
    kCGHeadInsertEventTap,
    CGEventGetIntegerValueField,
    kCGKeyboardEventKeycode,
    kCGEventFlagMaskShift,
    kCGEventFlagMaskControl,
    kCGEventFlagMaskAlternate,
    kCGEventFlagMaskCommand,
    kCGEventTapDisabledByTimeout,
    kCGEventTapDisabledByUserInput,
)
import CoreFoundation

from .keys import Key, KeyCode

_log = logging.getLogger("stt-flow.hotkey")

_KEY_MAP = {
    0x24: Key.enter,
    0x30: Key.tab,
    0x31: Key.space,
    0x33: Key.backspace,
    0x35: Key.esc,
    0x39: Key.caps_lock,
    0x41: Key("kp_."),
    0x43: Key("kp_*"),
    0x45: Key("kp_+"),
    0x47: Key("kp_clear"),
    0x4B: Key("kp_/"),
    0x4C: Key("kp_enter"),
    0x4E: Key("kp_-"),
    0x51: Key("kp_="),
    0x52: Key("kp_0"),
    0x53: Key("kp_1"),
    0x54: Key("kp_2"),
    0x55: Key("kp_3"),
    0x56: Key("kp_4"),
    0x57: Key("kp_5"),
    0x58: Key("kp_6"),
    0x59: Key("kp_7"),
    0x5B: Key("kp_8"),
    0x5C: Key("kp_9"),
    0x75: Key.delete,
    0x73: Key.home,
    0x77: Key.end,
    0x74: Key.page_up,
    0x79: Key.page_down,
    0x72: Key.insert,  # Insert on PC keyboards; Help on older Apple keyboards
    0x7A: Key.f1,
    0x78: Key.f2,
    0x63: Key.f3,
    0x76: Key.f4,
    0x60: Key.f5,
    0x61: Key.f6,
    0x62: Key.f7,
    0x64: Key.f8,
    0x65: Key.f9,
    0x6D: Key.f10,
    0x67: Key.f11,
    0x6F: Key.f12,
    0x7B: Key.left,
    0x7C: Key.right,
    0x7E: Key.up,
    0x7D: Key.down,
}

_KEY_CODE_CHARS = {
    # letters
    0x00: "a", 0x0B: "b", 0x08: "c", 0x02: "d", 0x0E: "e",
    0x03: "f", 0x05: "g", 0x04: "h", 0x22: "i", 0x26: "j",
    0x28: "k", 0x25: "l", 0x2E: "m", 0x2D: "n", 0x1F: "o",
    0x23: "p", 0x0C: "q", 0x0F: "r", 0x01: "s", 0x11: "t",
    0x20: "u", 0x09: "v", 0x0D: "w", 0x07: "x", 0x10: "y",
    0x06: "z",
    # digits
    0x1D: "0", 0x12: "1", 0x13: "2", 0x14: "3", 0x15: "4",
    0x17: "5", 0x16: "6", 0x1A: "7", 0x1C: "8", 0x19: "9",
    # symbols
    0x32: "`", 0x1B: "-", 0x18: "=",
    0x21: "[", 0x1E: "]", 0x2A: "\\",
    0x29: ";", 0x27: "'",
    0x2B: ",", 0x2F: ".", 0x2C: "/",
}

_MODIFIER_CODES = {
    0x37: Key.cmd,
    0x38: Key.shift,
    0x3A: Key.alt,
    0x3B: Key.ctrl,
    0x36: Key.cmd_r,
    0x3C: Key.shift_r,
    0x3D: Key.alt_r,
    0x3E: Key.ctrl_r,
}


def create_listener(on_press=None, on_release=None, hotkey=None, **kwargs):
    return _MacOSListener(on_press, on_release)


class _MacOSListener:
    def __init__(self, on_press=None, on_release=None):
        self._on_press = on_press
        self._on_release = on_release
        self._running = False
        self._thread = None
        self._tap = None
        self._loop = None
        self._tap_source = None
        self._loop_ready = threading.Event()
        self._tap_ready = threading.Event()
        self._failed = False

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            if self._running:
                return
            raise RuntimeError("Previous listener still stopping; call join() first")
        self._running = True
        self._failed = False
        self._loop = None
        self._tap = None
        self._tap_source = None
        self._loop_ready = threading.Event()
        self._tap_ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _stop_loop(self):
        if self._tap is not None:
            CGEventTapEnable(self._tap, False)
        if self._tap_source is not None and self._loop is not None:
            CoreFoundation.CFRunLoopRemoveSource(self._loop, self._tap_source, CoreFoundation.kCFRunLoopDefaultMode)
            self._tap_source = None
        CoreFoundation.CFRunLoopStop(self._loop)

    def stop(self):
        self._running = False
        if self._failed:
            return
        if not self._loop_ready.wait(timeout=2.0):
            return
        CoreFoundation.CFRunLoopPerformBlock(self._loop, CoreFoundation.kCFRunLoopDefaultMode, self._stop_loop)
        CoreFoundation.CFRunLoopWakeUp(self._loop)

    def wait_stopped(self, timeout=None):
        self.join(timeout=timeout)
        return not self.is_alive

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self):
        _mod_flag_from_kc = {
            0x37: kCGEventFlagMaskCommand,
            0x38: kCGEventFlagMaskShift,
            0x3A: kCGEventFlagMaskAlternate,
            0x3B: kCGEventFlagMaskControl,
            0x36: kCGEventFlagMaskCommand,
            0x3C: kCGEventFlagMaskShift,
            0x3D: kCGEventFlagMaskAlternate,
            0x3E: kCGEventFlagMaskControl,
        }

        _mods_down: set[int] = set()
        consumed_down: set[int] = set()

        def callback(proxy, event_type, event, refcon):
            if event_type in (kCGEventTapDisabledByTimeout, kCGEventTapDisabledByUserInput):
                if event_type == kCGEventTapDisabledByUserInput:
                    _log.warning("Event tap disabled by user (double-Esc) — re-enabling")
                # Keys may have been released while the tap was disabled.
                # Notify the higher-level handler so recording doesn't get stuck.
                _mods_down.clear()
                for kc in list(consumed_down):
                    key = _convert_keycode(kc)
                    if self._on_release:
                        self._on_release(key)
                consumed_down.clear()
                CGEventTapEnable(self._tap, True)
                return event

            if self._on_press is None and self._on_release is None:
                return event

            if event is None:
                return event

            keycode = CGEventGetIntegerValueField(event, kCGKeyboardEventKeycode)

            if event_type == kCGEventFlagsChanged:
                if keycode in _MODIFIER_CODES:
                    key = _MODIFIER_CODES[keycode]
                    try:
                        if keycode in _mods_down:
                            _mods_down.discard(keycode)
                            if self._on_release and self._on_release(key):
                                return None
                        elif CGEventGetFlags(event) & _mod_flag_from_kc[keycode]:
                            _mods_down.add(keycode)
                            if self._on_press and self._on_press(key):
                                return None

                        # Self-heal: if no variant of this modifier type is
                        # pressed, clear any stale keycodes we still track.
                        if not (CGEventGetFlags(event) & _mod_flag_from_kc[keycode]):
                            stale = {kc for kc in _mods_down
                                     if _mod_flag_from_kc.get(kc) == _mod_flag_from_kc[keycode]}
                            _mods_down.difference_update(stale)
                    except Exception:
                        _log.exception("Modifier callback error")
                return event

            is_down = event_type == kCGEventKeyDown
            if not is_down and event_type != kCGEventKeyUp:
                return event

            # Suppress auto-repeat of a previously consumed key.
            if is_down and keycode in consumed_down:
                return None

            try:
                key = _convert_keycode(keycode)
                if is_down and self._on_press:
                    consumed = self._on_press(key)
                    if consumed:
                        consumed_down.add(keycode)
                        return None
                elif not is_down and self._on_release:
                    consumed = self._on_release(key)
                    if consumed:
                        consumed_down.discard(keycode)
                        return None
            except Exception:
                _log.exception("Key callback error")

            if not is_down and keycode in consumed_down:
                consumed_down.discard(keycode)
                return None

            return event

        callback_c = self._callback_c = callback

        try:
            self._tap = CGEventTapCreate(
                kCGHIDEventTap,
                kCGHeadInsertEventTap,
                0,
                (1 << kCGEventKeyDown) | (1 << kCGEventKeyUp) | (1 << kCGEventFlagsChanged),
                callback_c,
                None,
            )

            if not self._tap:
                self._failed = True
                self._tap_ready.set()
                _log.warning(
                    "Event tap creation failed — grant Accessibility permission "
                    "in System Settings > Privacy & Security > Accessibility:\n"
                    "  • Running from terminal → add Terminal.app (or iTerm2)\n"
                    "  • Running compiled app  → add Terminal.app (the launcher\n"
                    "    opens the binary via Terminal)\n"
                    "\n"
                    "Note: granting Terminal.app is a temporary workaround.  Once a\n"
                    "proper GUI is available, grant stt-flow.app directly instead\n"
                    "for better security (Terminal has access to all apps' events).\n"
                    "Then restart."
                )
                return

            self._loop = CoreFoundation.CFRunLoopGetCurrent()
            self._tap_source = CoreFoundation.CFMachPortCreateRunLoopSource(None, self._tap, 0)
            CoreFoundation.CFRunLoopAddSource(self._loop, self._tap_source, CoreFoundation.kCFRunLoopDefaultMode)
            CGEventTapEnable(self._tap, True)
            self._tap_ready.set()
            if not self._running:
                CGEventTapEnable(self._tap, False)
                return
            self._loop_ready.set()
            CoreFoundation.CFRunLoopRun()
        except Exception:
            _log.exception("Listener setup failed unexpectedly")
            self._failed = True
        finally:
            self._running = False
            if self._tap is not None:
                CGEventTapEnable(self._tap, False)
            if self._tap_source is not None and self._loop is not None:
                CoreFoundation.CFRunLoopRemoveSource(
                    self._loop, self._tap_source, CoreFoundation.kCFRunLoopDefaultMode,
                )
            self._tap_ready.set()
            self._loop_ready.set()

    @property
    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()


def _convert_keycode(code):
    if code in _KEY_MAP:
        return _KEY_MAP[code]
    if code in _KEY_CODE_CHARS:
        return KeyCode(_KEY_CODE_CHARS[code])
    return Key(f"kc_{code}")

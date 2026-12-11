import logging

from pynput import keyboard as _pynput

from .keys import Key, KeyCode

_log = logging.getLogger("stt-flow.hotkey")


def create_listener(on_press=None, on_release=None, hotkey=None, **kwargs):
    return _PynputListener(on_press, on_release)


class _PynputListener:
    def __init__(self, on_press=None, on_release=None):
        self._on_press = on_press
        self._on_release = on_release
        self._inner = _pynput.Listener(on_press=self._wrap(on_press), on_release=self._wrap(on_release))

    @staticmethod
    def _wrap(fn):
        if fn is None:
            return None
        def wrapper(pynput_key):
            key = _convert(pynput_key)
            _log.debug("pynput event: %s → %s", pynput_key, key)
            if key is not None:
                fn(key)
        return wrapper

    def start(self):
        self._inner.start()

    def stop(self):
        self._inner.stop()

    @property
    def is_alive(self):
        return self._inner.is_alive

    def join(self, timeout=None):
        self._inner.join(timeout)

    def wait_stopped(self, timeout=None):
        """Wait up to *timeout* seconds for the listener to fully stop.
        Returns True if stopped, False if the timeout was reached."""
        self.join(timeout)
        return not self.is_alive


def _build_convert():
    m = {}
    for name in (
        "f6", "f7", "space", "tab", "enter", "esc", "backspace",
        "delete", "home", "end", "page_up", "page_down", "insert",
        "menu", "pause", "print_screen", "scroll_lock", "caps_lock",
        "num_lock",
        "shift", "shift_l", "shift_r", "ctrl", "ctrl_l", "ctrl_r",
        "alt", "alt_l", "alt_r", "alt_gr",
        "cmd", "cmd_l", "cmd_r",
    ):
        pk = getattr(_pynput.Key, name, None)
        if pk is not None:
            m[pk] = getattr(Key, name)
    return m


_CONVERT = _build_convert()


# VK codes for common special keys (Windows).  pynput reports these as
# KeyCode objects, not Key enum values, so we need explicit VK mappings.
_VK_MAP = {
    0x24: Key.home,
    0x23: Key.end,
    0x21: Key.page_up,
    0x22: Key.page_down,
    0x2D: Key.insert,
    0x2E: Key.delete,
    0x25: Key.left,
    0x27: Key.right,
    0x26: Key.up,
    0x28: Key.down,
}


def _convert(pynput_key):
    if pynput_key in _CONVERT:
        result = _CONVERT[pynput_key]
        _log.debug("_convert: %s → mapped %s", pynput_key, result)
        return result

    char = getattr(pynput_key, "char", None)
    vk = getattr(pynput_key, "vk", None)

    # If the character is a printable string and not a control character,
    # prefer it — this works correctly on all platforms.
    if char is not None and (not isinstance(char, str) or len(char) != 1 or ord(char) >= 0x20):
        result = KeyCode(char)
        _log.debug("_convert: %s char=%r → %s", pynput_key, char, result)
        return result

    # Otherwise fall back to the virtual key code.  On Windows this gives
    # us the physical key regardless of modifiers (e.g. Ctrl+Z → 'z', not
    # SUB).  On macOS the char is always set correctly so we rarely reach
    # this path; the VK values there are HID keycodes, not Windows VKs.
    if vk is not None:
        if vk in _VK_MAP:
            result = _VK_MAP[vk]
            _log.debug("_convert: %s vk=0x%02x → mapped %s", pynput_key, vk, result)
            return result
        if 0x41 <= vk <= 0x5A:   # A-Z → a-z
            result = KeyCode(chr(vk + 32))
            _log.debug("_convert: %s vk=0x%02x → %s", pynput_key, vk, result)
            return result
        if 0x30 <= vk <= 0x39:   # 0-9
            result = KeyCode(chr(vk))
            _log.debug("_convert: %s vk=0x%02x → %s", pynput_key, vk, result)
            return result

    result = Key(str(pynput_key).replace("Key.", ""))
    _log.debug("_convert: %s → fallback %s", pynput_key, result)
    return result

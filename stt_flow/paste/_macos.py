import time

from Quartz import (
    CGEventCreateKeyboardEvent,
    CGEventKeyboardSetUnicodeString,
    CGEventPost,
    CGEventSetFlags,
    kCGHIDEventTap,
    kCGEventFlagMaskCommand,
    kCGEventFlagMaskShift,
    kCGEventFlagMaskAlternate,
    kCGEventFlagMaskControl,
)

_MODIFIER_KEYS = {
    "cmd": (0x37, kCGEventFlagMaskCommand),
    "command": (0x37, kCGEventFlagMaskCommand),
    "shift": (0x38, kCGEventFlagMaskShift),
    "alt": (0x3A, kCGEventFlagMaskAlternate),
    "option": (0x3A, kCGEventFlagMaskAlternate),
    "opt": (0x3A, kCGEventFlagMaskAlternate),
    "ctrl": (0x3B, kCGEventFlagMaskControl),
    "control": (0x3B, kCGEventFlagMaskControl),
}

_KEY_CODES = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04,
    "g": 0x05, "z": 0x06, "x": 0x07, "c": 0x08, "v": 0x09,
    "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E, "r": 0x0F,
    "y": 0x10, "t": 0x11, "1": 0x12, "2": 0x13, "3": 0x14,
    "4": 0x15, "6": 0x16, "5": 0x17, "7": 0x1A, "8": 0x1C,
    "9": 0x19, "0": 0x1D,
    "o": 0x1F, "u": 0x20, "i": 0x22, "p": 0x23,
    "return": 0x24,
    "l": 0x25, "j": 0x26, "k": 0x28,
    "tab": 0x30, "space": 0x31,
    "backspace": 0x33,
    "escape": 0x35,
    "keypad_enter": 0x4C,
    "delete": 0x75,
    "home": 0x73, "end": 0x77,
    "pageup": 0x74, "pagedown": 0x79,
    "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
    "m": 0x2E, "n": 0x2D,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76,
    "f5": 0x60, "f6": 0x61, "f7": 0x62, "f8": 0x64,
    "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F,
}

_KEY_NAME_MAP = {
    "enter": "return",
    "esc": "escape",
}


def _key_code(key: str) -> int:
    lower = key.lower()
    mapped = _KEY_NAME_MAP.get(lower, lower)
    try:
        return _KEY_CODES[mapped]
    except KeyError:
        raise ValueError(f"unknown macOS key: {key!r}") from None


def _make_type_text(batch_size: int = 1024, delay: float = 0.0):
    if delay > 0:
        def _type(text: str):
            for ch in text:
                ev_down = CGEventCreateKeyboardEvent(None, 0, True)
                CGEventKeyboardSetUnicodeString(ev_down, len(ch), ch)
                CGEventPost(kCGHIDEventTap, ev_down)
                ev_up = CGEventCreateKeyboardEvent(None, 0, False)
                CGEventKeyboardSetUnicodeString(ev_up, len(ch), ch)
                CGEventPost(kCGHIDEventTap, ev_up)
                time.sleep(delay)
        return _type
    def _type(text: str):
        for i in range(0, len(text), batch_size):
            chunk = text[i:i + batch_size]
            ev_down = CGEventCreateKeyboardEvent(None, 0, True)
            CGEventKeyboardSetUnicodeString(ev_down, len(chunk), chunk)
            CGEventPost(kCGHIDEventTap, ev_down)
            ev_up = CGEventCreateKeyboardEvent(None, 0, False)
            CGEventKeyboardSetUnicodeString(ev_up, len(chunk), chunk)
            CGEventPost(kCGHIDEventTap, ev_up)
    return _type

type_text = _make_type_text(batch_size=1024, delay=0.0)


def press_key(key: str):
    code = _key_code(key)
    ev_down = CGEventCreateKeyboardEvent(None, code, True)
    CGEventPost(kCGHIDEventTap, ev_down)
    ev_up = CGEventCreateKeyboardEvent(None, code, False)
    CGEventPost(kCGHIDEventTap, ev_up)


def hotkey(*keys: str):
    if not keys:
        return

    main = keys[-1]
    modifiers = keys[:-1]

    modifier_info = []
    for m in modifiers:
        try:
            modifier_info.append(_MODIFIER_KEYS[m.lower()])
        except KeyError:
            raise ValueError(f"unknown macOS modifier: {m!r}") from None

    flags = 0
    for code, flag in modifier_info:
        flags |= flag
        ev = CGEventCreateKeyboardEvent(None, code, True)
        CGEventSetFlags(ev, flags)
        CGEventPost(kCGHIDEventTap, ev)

    code = _key_code(main)
    ev = CGEventCreateKeyboardEvent(None, code, True)
    CGEventSetFlags(ev, flags)
    CGEventPost(kCGHIDEventTap, ev)

    ev = CGEventCreateKeyboardEvent(None, code, False)
    CGEventSetFlags(ev, flags)
    CGEventPost(kCGHIDEventTap, ev)

    for code, flag in reversed(modifier_info):
        flags &= ~flag
        ev = CGEventCreateKeyboardEvent(None, code, False)
        CGEventSetFlags(ev, flags)
        CGEventPost(kCGHIDEventTap, ev)

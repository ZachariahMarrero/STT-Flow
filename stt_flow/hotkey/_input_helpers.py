"""Shared hotkey input helpers — single-key read, manual entry, parsing.

These functions are used by both the Wayland terminal capture fallback
and the non-Wayland hotkey detection (macOS, Windows, X11).
"""

import os
import sys


def read_single_key() -> str:
    """Read one keypress without requiring Enter."""
    if os.name == "nt":
        import msvcrt
        ch = msvcrt.getch()
        if ch in (b"\r", b"\n"):
            return "\n"
        try:
            return ch.decode().lower()
        except UnicodeDecodeError:
            return ""
    import termios, tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        ch = sys.stdin.read(1)
        return ch.lower()
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, old)


def parse_typed_hotkey(raw: str) -> str | None:
    """Parse a user-typed string like 'Ctrl+Shift+Space' into STT-Flow format.

    Validates that modifiers come first, followed by exactly one key.
    Prints errors for invalid combinations like 'insert+a'.
    Returns None on invalid input.
    """
    _MOD_ALIASES = {
        "ctrl": "ctrl", "control": "ctrl",
        "shift": "shift",
        "alt": "alt", "option": "alt", "opt": "alt",
        "super": "cmd", "cmd": "cmd", "command": "cmd",
        "win": "cmd", "windows": "cmd", "meta": "cmd",
    }
    _KEY_ALIASES = {
        "space": "space", "enter": "enter", "return": "enter",
        "tab": "tab", "esc": "esc", "escape": "esc",
        "backspace": "backspace", "delete": "delete",
        "home": "home", "end": "end", "insert": "insert",
        "pageup": "page_up", "page up": "page_up", "page_up": "page_up",
        "pagedown": "page_down", "page down": "page_down", "page_down": "page_down",
        "up": "up", "down": "down", "left": "left", "right": "right",
        "`": "`", "grave": "`",
        "caps_lock": "caps_lock", "print_screen": "print_screen",
        "scroll_lock": "scroll_lock", "pause": "pause",
        ";": ";", "semicolon": "semicolon",
        "'": "'", "apostrophe": "apostrophe",
        ",": ",", "comma": "comma",
        ".": ".", "period": "period",
        "/": "/", "slash": "slash",
        "backslash": "backslash", "\\": "backslash",
        "-": "-", "minus": "minus",
        "=": "=", "equal": "equal",
        "[": "[", "bracketleft": "bracketleft",
        "]": "]", "bracketright": "bracketright",
        "*": "*", "asterisk": "asterisk",
        "kp_multiply": "kp_multiply", "kp_*": "kp_multiply",
        "kp_add": "kp_add", "kp_+": "kp_add",
        "kp_subtract": "kp_subtract", "kp_-": "kp_subtract",
        "kp_divide": "kp_divide", "kp_/": "kp_divide",
        "kp_enter": "kp_enter",
        "kp_decimal": "kp_decimal", "kp_.": "kp_decimal",
        "kp_0": "kp_0", "kp_1": "kp_1", "kp_2": "kp_2",
        "kp_3": "kp_3", "kp_4": "kp_4", "kp_5": "kp_5",
        "kp_6": "kp_6", "kp_7": "kp_7", "kp_8": "kp_8", "kp_9": "kp_9",
    }
    parts = raw.lower().replace(" ", "").split("+")
    mods = []
    key = None
    for p in parts:
        p = p.strip()
        canon_mod = _MOD_ALIASES.get(p)
        if canon_mod:
            mods.append(canon_mod)
        else:
            if key is not None:
                print(f"  Multiple action keys: '{key}' and '{p}'.")
                print("  Use modifiers (ctrl/shift/alt/super) with one action key.")
                print("  Example: Ctrl+Shift+Space  (not Insert+A).")
                return None
            # Validate the key name.
            canon = _KEY_ALIASES.get(p)
            if canon:
                key = canon
            elif len(p) == 1 and p.isalnum():
                key = p
            elif len(p) == 1 and p.isprintable():
                key = p
            elif p.startswith("f") and len(p) <= 3 and p[1:].isdigit():
                key = p
            else:
                print(f"  Unknown key: '{p}'.")
                print(f"  Use a modifier (ctrl/shift/alt/super) + one action key.")
                print(f"  Known action keys: space, enter, tab, esc, backspace,")
                print(f"  delete, home, end, insert, page_up, page_down,")
                print(f"  up, down, left, right, caps_lock, f1-f24,")
                print(f"  or any single letter/number.")
                return None
    if not key:
        print("  No action key detected. Use modifiers + one action key.")
        print("  Example: Ctrl+Shift+Space")
        return None
    result = [f"<{m}>" for m in mods]
    result.append(key)
    return "+".join(result)


def fallback_typed(timeout: float = 999999) -> str | None:
    """Ask the user to type their shortcut as text.

    Waits indefinitely for the user to press Enter (submit) or
    Ctrl+C (exit client).  The *timeout* parameter is ignored —
    the prompt stays live until dismissed.
    """
    print()
    print("Enter your hotkey combination manually, then press Enter.")
    print("Ctrl+C at this prompt will exit the client.")
    print()
    print("Modifiers (press together):  ctrl, shift, alt, super (or cmd/win)")
    print("Action keys (pick one):       space, enter, tab, esc,")
    print("                              backspace, delete, home, end,")
    print("                              insert, page_up, page_down,")
    print("                              up, down, left, right, caps_lock,")
    print("                              f1-f24, or any single letter/number")
    print()
    print("Combine modifiers + one action key with +, e.g.:")
    print("  Ctrl+Shift+Space")
    print("  Shift+A")
    print("  Alt+Tab")
    print("  Super+Home")
    print()
    while True:
        sys.stdout.write("Hotkey: ")
        sys.stdout.flush()
        try:
            raw = sys.stdin.readline()
        except KeyboardInterrupt:
            print("\nExiting.")
            sys.exit(0)
        raw = raw.strip()
        if not raw:
            print("  Enter a hotkey or Ctrl+C to exit.")
            continue
        parsed = parse_typed_hotkey(raw)
        if parsed:
            return parsed

import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_CONTROL = 0x11
VK_V = 0x56

ULONG_PTR = wintypes.WPARAM


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


user32.SendInput.argtypes = [
    wintypes.UINT,
    ctypes.POINTER(INPUT),
    wintypes.INT,
]
user32.SendInput.restype = wintypes.UINT


def _send(inputs: list[INPUT]):
    if not inputs:
        return
    InputArray = INPUT * len(inputs)
    array = InputArray(*inputs)
    ctypes.set_last_error(0)
    sent = user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        err = ctypes.get_last_error()
        if err:
            raise ctypes.WinError(err)
        raise RuntimeError(
            f"SendInput injected {sent} of {len(inputs)} events "
            "(input may have been blocked, e.g. by UIPI/integrity level)"
        )


def _make_type_text(batch_size: int = 1024, batch_delay: float = 0.0):
    if batch_size < 2:
        raise ValueError("batch_size must be >= 2")
    if batch_delay < 0:
        raise ValueError("batch_delay must be >= 0")

    if batch_delay > 0:
        def _type(text: str):
            encoded = text.encode("utf-16-le")
            code_units = [
                int.from_bytes(encoded[i : i + 2], "little")
                for i in range(0, len(encoded), 2)
            ]
            inputs = []
            i = 0
            while i < len(code_units):
                unit = code_units[i]
                if (0xD800 <= unit <= 0xDBFF and i + 1 < len(code_units)
                        and 0xDC00 <= code_units[i + 1] <= 0xDFFF):
                    high = unit
                    low = code_units[i + 1]
                    inputs.extend([
                        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, high, KEYEVENTF_UNICODE, 0, 0)),
                        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, low, KEYEVENTF_UNICODE, 0, 0)),
                        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, low, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)),
                        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, high, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)),
                    ])
                    i += 2
                else:
                    inputs.extend([
                        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0)),
                        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)),
                    ])
                    i += 1
                if len(inputs) >= batch_size:
                    _send(inputs)
                    inputs.clear()
                    if i < len(code_units):
                        time.sleep(batch_delay)
            _send(inputs)
        return _type

    def _type(text: str):
        encoded = text.encode("utf-16-le")
        code_units = [
            int.from_bytes(encoded[i : i + 2], "little")
            for i in range(0, len(encoded), 2)
        ]
        inputs = []
        i = 0
        while i < len(code_units):
            unit = code_units[i]
            if (0xD800 <= unit <= 0xDBFF and i + 1 < len(code_units)
                    and 0xDC00 <= code_units[i + 1] <= 0xDFFF):
                high = unit
                low = code_units[i + 1]
                inputs.extend([
                    INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, high, KEYEVENTF_UNICODE, 0, 0)),
                    INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, low, KEYEVENTF_UNICODE, 0, 0)),
                    INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, low, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)),
                    INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, high, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)),
                ])
                i += 2
            else:
                inputs.extend([
                    INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0)),
                    INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)),
                ])
                i += 1
            if len(inputs) >= batch_size:
                _send(inputs)
                inputs.clear()
        _send(inputs)
    return _type

type_text = _make_type_text()


def hotkey(*keys: int):
    inputs = []
    for v in keys:
        inputs.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(v, 0, 0, 0, 0)))
    for v in reversed(keys):
        inputs.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(v, 0, KEYEVENTF_KEYUP, 0, 0)))
    _send(inputs)


def press_key(vk: int, extended: bool = False):
    flags = KEYEVENTF_EXTENDEDKEY if extended else 0
    _send([
        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, 0, flags, 0, 0)),
        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, 0, flags | KEYEVENTF_KEYUP, 0, 0)),
    ])


def paste_keybd():
    from ctypes import windll
    windll.user32.keybd_event(VK_CONTROL, 0, 0, 0)
    windll.user32.keybd_event(VK_V, 0, 0, 0)
    windll.user32.keybd_event(VK_V, 0, KEYEVENTF_KEYUP, 0)
    windll.user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)


def paste_sendinput_v2():
    hotkey(VK_CONTROL, VK_V)

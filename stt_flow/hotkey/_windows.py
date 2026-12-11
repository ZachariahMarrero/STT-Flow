import ctypes
import ctypes.wintypes
import logging
import threading

from .keys import Key, KeyCode

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

_log = logging.getLogger("stt-flow.hotkey")

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

HC_ACTION = 0

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

# ctypes function prototypes for correct argument handling
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
user32.SetWindowsHookExW.restype = ctypes.c_void_p

user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.UnhookWindowsHookEx.restype = ctypes.c_int

user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_long

user32.GetMessageW.argtypes = [ctypes.POINTER(ctypes.wintypes.MSG), ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
user32.GetMessageW.restype = ctypes.c_int

user32.PostThreadMessageW.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM]
user32.PostThreadMessageW.restype = ctypes.c_int

user32.TranslateMessage.argtypes = [ctypes.POINTER(ctypes.wintypes.MSG)]
user32.TranslateMessage.restype = ctypes.c_int

user32.DispatchMessageW.argtypes = [ctypes.POINTER(ctypes.wintypes.MSG)]
user32.DispatchMessageW.restype = ctypes.c_long

kernel32.GetModuleHandleW.argtypes = [ctypes.c_void_p]
kernel32.GetModuleHandleW.restype = ctypes.c_void_p

_VK_MAP = {
    0x08: Key.backspace,
    0x09: Key.tab,
    0x0D: Key.enter,
    0x1B: Key.esc,
    0x20: Key.space,
    0x2E: Key.delete,
    0x24: Key.home,
    0x23: Key.end,
    0x21: Key.page_up,
    0x22: Key.page_down,
    0x2D: Key.insert,
    0x25: Key.left,
    0x27: Key.right,
    0x26: Key.up,
    0x28: Key.down,
    0x5D: Key.menu,
    0x13: Key.pause,
    0x2A: Key.print_screen,
    0x91: Key.scroll_lock,
    0x14: Key.caps_lock,
    0x90: Key.num_lock,
    0x70: Key.f1,  0x71: Key.f2,  0x72: Key.f3,  0x73: Key.f4,
    0x74: Key.f5,  0x75: Key.f6,  0x76: Key.f7,  0x77: Key.f8,
    0x78: Key.f9,  0x79: Key.f10, 0x7A: Key.f11, 0x7B: Key.f12,
    0xA0: Key.shift,
    0xA1: Key.shift_r,
    0xA2: Key.ctrl,
    0xA3: Key.ctrl_r,
    0xA4: Key.alt,
    0xA5: Key.alt_r,
     0x5B: Key.cmd,
     0x5C: Key.cmd_r,
     0xBA: KeyCode(";"),
     0xBB: KeyCode("="),
     0xBC: KeyCode(","),
     0xBD: KeyCode("-"),
     0xBE: KeyCode("."),
     0xBF: KeyCode("/"),
     0xC0: Key("`"),
     0xDB: KeyCode("["),
     0xDC: KeyCode("\\"),
     0xDD: KeyCode("]"),
     0xDE: KeyCode("'"),
     0xE2: KeyCode("\\"),
}

KBDLLHOOKSTRUCT = ctypes.Structure
# forward-declare so HOOKPROC can use it


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.wintypes.DWORD),
        ("scanCode", ctypes.wintypes.DWORD),
        ("flags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


KBDLLHOOKSTRUCT = _KBDLLHOOKSTRUCT

HOOKPROC = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM)

_user_handler = None
_hook = None
_thread = None


def create_listener(on_press=None, on_release=None, hotkey=None, **kwargs):
    return _WindowsListener(on_press, on_release)


class _WindowsListener:
    def __init__(self, on_press=None, on_release=None):
        self._on_press = on_press
        self._on_release = on_release
        self._running = False
        self._thread = None
        self._hook_id = None
        self._failed = False

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._hook_id is not None and self._thread is not None:
            tid = self._thread.ident
            if tid is not None:
                user32.PostThreadMessageW(tid, 0x0012, 0, 0)

    @property
    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    def wait_stopped(self, timeout=None):
        self.join(timeout=timeout)
        return not self.is_alive

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self):
        global _hook, _user_handler
        _user_handler = self._handle

        callback = HOOKPROC(self._hook_proc)
        _hook = callback

        self._hook_id = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL,
            callback,
            kernel32.GetModuleHandleW(None),
            0,
        )

        if not self._hook_id:
            self._failed = True
            err = ctypes.get_last_error()
            _log.warning(
                "SetWindowsHookExW failed (error %d) — try running as Administrator, "
                "or check that another app hasn't already installed a hook.", err
            )
            return

        msg = ctypes.wintypes.MSG()
        while self._running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        user32.UnhookWindowsHookEx(self._hook_id)
        self._hook_id = None
        _user_handler = None

    @staticmethod
    def _hook_proc(nCode, wParam, lParam):
        if nCode == HC_ACTION:
            kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            is_down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
            is_up = wParam in (WM_KEYUP, WM_SYSKEYUP)

            key = _convert_vk(kb.vkCode)
            if key is not None:
                if is_down and _user_handler:
                    if _user_handler(key, is_down=True):
                        return 1
                elif is_up and _user_handler:
                    if _user_handler(key, is_down=False):
                        return 1

        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    def _handle(self, key, is_down: bool):
        try:
            if is_down and self._on_press:
                return self._on_press(key)
            elif not is_down and self._on_release:
                return self._on_release(key)
        except Exception:
            pass
        return None


def _convert_vk(vk: int):
    vk = vk & 0xFF
    if vk in _VK_MAP:
        return _VK_MAP[vk]
    if 0x41 <= vk <= 0x5A:
        return KeyCode(chr(vk + 32))
    if 0x30 <= vk <= 0x39:
        return KeyCode(chr(vk))
    return Key(f"vk_{vk}")

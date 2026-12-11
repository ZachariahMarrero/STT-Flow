import platform
import time


def copy_to_clipboard(text: str):
    import pyperclip
    pyperclip.copy(text)


def get_clipboard() -> str:
    import pyperclip
    return pyperclip.paste()


def set_clipboard(text: str):
    import pyperclip
    pyperclip.copy(text)


def paste_pyautogui():
    import pyautogui
    mod = "command" if platform.system() == "Darwin" else "ctrl"
    pyautogui.hotkey(mod, "v")


def type_pyautogui(text: str):
    import pyautogui
    pyautogui.typewrite(text)

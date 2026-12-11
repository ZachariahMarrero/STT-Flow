class Key:
    _instances = {}

    def __new__(cls, name: str):
        if name not in cls._instances:
            inst = super().__new__(cls)
            inst.name = name
            cls._instances[name] = inst
        return cls._instances[name]

    def __repr__(self):
        return f"Key.{self.name}"

    def __eq__(self, other):
        return isinstance(other, Key) and self.name == other.name

    def __hash__(self):
        return hash(("Key", self.name))


for __n in range(1, 13):
    setattr(Key, f"f{__n}", Key(f"f{__n}"))
Key.space = Key("space")
Key.tab = Key("tab")
Key.enter = Key("enter")
Key.esc = Key("esc")
Key.backspace = Key("backspace")
Key.delete = Key("delete")
Key.home = Key("home")
Key.end = Key("end")
Key.page_up = Key("page_up")
Key.page_down = Key("page_down")
Key.insert = Key("insert")
Key.menu = Key("menu")
Key.help = Key("help")
Key.pause = Key("pause")
Key.print_screen = Key("print_screen")
Key.scroll_lock = Key("scroll_lock")
Key.caps_lock = Key("caps_lock")
Key.num_lock = Key("num_lock")
Key.left = Key("left")
Key.right = Key("right")
Key.up = Key("up")
Key.down = Key("down")
Key.shift = Key("shift")
Key.shift_l = Key("shift_l")
Key.shift_r = Key("shift_r")
Key.ctrl = Key("ctrl")
Key.ctrl_l = Key("ctrl_l")
Key.ctrl_r = Key("ctrl_r")
Key.alt = Key("alt")
Key.alt_l = Key("alt_l")
Key.alt_r = Key("alt_r")
Key.alt_gr = Key("alt_gr")
Key.cmd = Key("cmd")
Key.cmd_l = Key("cmd_l")
Key.cmd_r = Key("cmd_r")


class KeyCode:
    def __init__(self, char: str):
        self.char = char

    def __repr__(self):
        return f"KeyCode('{self.char}')"

    def __eq__(self, other):
        return isinstance(other, KeyCode) and self.char == other.char

    def __hash__(self):
        return hash(("KeyCode", self.char))

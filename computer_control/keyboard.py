"""
Real keyboard control for JARVIS.

Only key names from a fixed allowlist can be pressed. A shortcut made of
several keys is allowed only when every key is in that list. A few shortcuts
can lose work, so they need a spoken confirmation before they run.

No shell command, PowerShell command or generated code is ever typed or run
by this module.
"""

from computer_control.control_errors import ControlError, ControlUnavailable
from config.settings import Settings


# Every key JARVIS may press or use in a shortcut.
KEYS = {
    "enter": "enter",
    "return": "enter",
    "tab": "tab",
    "escape": "esc",
    "esc": "esc",
    "space": "space",
    "backspace": "backspace",
    "delete": "delete",
    "del": "delete",
    "insert": "insert",
    "home": "home",
    "end": "end",
    "page up": "pageup",
    "pageup": "pageup",
    "page down": "pagedown",
    "pagedown": "pagedown",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "arrow up": "up",
    "arrow down": "down",
    "arrow left": "left",
    "arrow right": "right",
    "caps lock": "capslock",
    "capslock": "capslock",
    "print screen": "printscreen",
    "printscreen": "printscreen",
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
    "win": "win",
    "windows": "win",
    "super": "win",
    "menu": "apps",
    "apps": "apps",
}

for _number in range(1, 13):
    KEYS[f"f{_number}"] = f"f{_number}"

for _letter in "abcdefghijklmnopqrstuvwxyz":
    KEYS[_letter] = _letter

for _digit in "0123456789":
    KEYS[_digit] = _digit


# Shortcuts that can close a window, lock the computer or open a system
# dialog. They run only after the user says "confirm".
DANGEROUS_SHORTCUTS = frozenset({
    ("alt", "f4"),
    ("ctrl", "alt", "delete"),
    ("win", "l"),
    ("win", "x"),
    ("ctrl", "shift", "escape"),
    ("ctrl", "alt", "escape"),
})


KEY_MESSAGE = (
    "I do not know that key. I can press Enter, Tab, Escape, Space, "
    "Backspace, Delete, the arrow keys, Home, End, Page Up, Page Down, "
    "F1 to F12, letters, numbers and the Windows, Control, Alt and Shift "
    "keys."
)

TEXT_TOO_LONG = "That text is too long to type. Please give fewer characters."


def normalize_key(value):
    """'Ctrl' / 'control' -> 'ctrl', or ControlError."""

    name = " ".join(str(value or "").strip().lower().split())

    if name in KEYS:
        return KEYS[name]

    raise ControlError(KEY_MESSAGE)


def normalize_keys(value):
    """A shortcut as a tuple of key names, or ControlError."""

    if isinstance(value, str):
        raw = value
    elif isinstance(value, (list, tuple)):
        raw = [str(item) for item in value]
    else:
        raise ControlError(KEY_MESSAGE)

    parts = []

    if isinstance(raw, str):
        cleaned = raw.lower()
        separators = ("+", ",", " and ")

        if "+" in cleaned or "," in cleaned:
            parts = [part for part in cleaned.replace(",", "+").split("+") if part.strip()]
        else:
            parts = cleaned.split(" and ") if " and " in cleaned else [cleaned]

        if len(cleaned.split()) > 1 and len(parts) == 1:
            # "ctrl shift t" style
            words = cleaned.split()

            if all(word in KEYS for word in words):
                parts = words
    else:
        for item in raw:
            parts.extend(
                part for part in str(item).lower().split("+") if part.strip()
            )

    keys = tuple(normalize_key(part) for part in parts)

    if not keys:
        raise ControlError(KEY_MESSAGE)

    if len(keys) > 4:
        raise ControlError("A shortcut can have up to four keys.")

    if len(keys) > 1 and not any(
        key in {"ctrl", "alt", "shift", "win"} for key in keys
    ):
        raise ControlError(
            "A shortcut needs Control, Alt, Shift or the Windows key."
        )

    return keys


class PyAutoGuiBackend:
    """The real Windows keyboard, through PyAutoGUI."""

    def __init__(self):
        try:
            import pyautogui
        except Exception as error:  # pragma: no cover - needs a real desktop
            raise ControlUnavailable(
                "Keyboard control needs the PyAutoGUI library. Install it "
                "with 'pip install pyautogui'."
            ) from error

        pyautogui.FAILSAFE = False
        pyautogui.PAUSE = 0.05

        self._gui = pyautogui

    def type_text(self, text):
        self._gui.write(text, interval=Settings.CONTROL_TYPING_INTERVAL)

    def press(self, key):
        self._gui.press(key)

    def hotkey(self, keys):
        self._gui.hotkey(*keys)


class KeyboardControl:
    """Validated keyboard actions on top of a backend."""

    def __init__(self, backend=None):

        self._backend = backend

    @property
    def backend(self):
        if self._backend is None:
            self._backend = PyAutoGuiBackend()

        return self._backend

    def check_text(self, text):
        """Text that is safe to type, or ControlError."""

        value = str(text if text is not None else "")

        # New lines and tabs become normal key presses, not control codes
        # typed into a window.
        value = value.replace("\r\n", "\n").replace("\r", "\n")

        if not value.strip():
            raise ControlError("Please say what text I should type.")

        limit = Settings.CONTROL_MAX_TYPED_CHARS

        if len(value) > limit:
            raise ControlError(TEXT_TOO_LONG)

        return value

    def type_text(self, text):
        value = self.check_text(text)

        lines = value.split("\n")

        for index, line in enumerate(lines):
            if line:
                self.backend.type_text(line)

            if index < len(lines) - 1:
                self.backend.press("enter")

        return value

    def press(self, key):
        name = normalize_key(key)
        self.backend.press(name)

        return name

    def hotkey(self, keys):
        names = normalize_keys(keys)
        self.backend.hotkey(names)

        return names

    def needs_confirmation(self, keys):
        """True when the shortcut can lose work or lock the computer."""

        if not Settings.CONTROL_CONFIRM_DESTRUCTIVE:
            return False

        return normalize_keys(keys) in DANGEROUS_SHORTCUTS

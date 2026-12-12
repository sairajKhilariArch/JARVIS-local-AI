"""
Windows global hotkey for the HUD (RegisterHotKey / UnregisterHotKey).

One registration per process. The main window hosts the native handle,
so the hotkey works while any other app has focus and while JARVIS is
minimized. On non-Windows, or if registration fails, callers fall back
to the existing app-level QShortcut and show the real error.

Qt delivers WM_HOTKEY through nativeEvent on the host widget
(message type "windows_generic_MSG", wParam = hotkey id).
"""

import ctypes
import sys

# Hotkey id. Must be unique per window; 0xHUD is avoided on purpose.
HOTKEY_ID = 0x4A48  # "JH"

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312

_ERROR_IN_USE = "That shortcut is already used by another app or by JARVIS. "
_ERROR_INVALID = "That key combination cannot be used as a global shortcut. "


def parse_sequence(text):
    """
    Parse a QKeySequence string (e.g. "Ctrl+Shift+H") to
    (modifiers, virtual_key). Returns None if it cannot be registered.

    Requires at least one modifier (Ctrl/Alt/Shift/Win). A bare key
    would swallow keystrokes system-wide, so it is refused.
    """
    if not text or not str(text).strip():
        return None

    parts = [p.strip() for p in str(text).split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key_name = None
    for part in parts[:-1]:
        low = part.lower()
        if low in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif low == "shift":
            mods |= MOD_SHIFT
        elif low in ("alt",):
            mods |= MOD_ALT
        elif low in ("win", "meta", "super"):
            mods |= MOD_WIN
        else:
            return None
    key_name = parts[-1]

    if mods == 0:
        return None

    vk = _virtual_key(key_name)
    if vk is None:
        return None

    return mods | MOD_NOREPEAT, vk


def _virtual_key(name):
    """Map a QKeySequence key name to a Windows virtual-key code."""
    up = str(name).strip().upper()

    if len(up) == 1 and ("A" <= up <= "Z" or "0" <= up <= "9"):
        return ord(up)

    named = {
        "SPACE": 0x20,
        "TAB": 0x09,
        "ESCAPE": 0x1B,
        "ESC": 0x1B,
        "ENTER": 0x0D,
        "RETURN": 0x0D,
        "BACKSPACE": 0x08,
        "DELETE": 0x2E,
        "DEL": 0x2E,
        "INSERT": 0x2D,
        "HOME": 0x24,
        "END": 0x23,
        "PAGEUP": 0x21,
        "PAGEDOWN": 0x22,
        "LEFT": 0x25,
        "UP": 0x26,
        "RIGHT": 0x27,
        "DOWN": 0x28,
    }
    if up in named:
        return named[up]

    if up.startswith("F") and up[1:].isdigit():
        number = int(up[1:])
        if 1 <= number <= 24:
            return 0x70 + number - 1

    return None


class HotkeyError(Exception):
    """Registration failed. Message is user-facing and honest."""


class WindowsHotkey:
    """
    Owns the single global hotkey registration for one host window.

    hwnd is the native window handle (int()) from winId().
    register() returns True on success, None to mean "not Windows,
    use fallback", and raises HotkeyError on a real failure.
    """

    def __init__(self):
        self._user32 = ctypes.windll.user32 if sys.platform == "win32" else None
        if self._user32 is not None:
            try:
                from ctypes import wintypes

                self._user32.RegisterHotKey.argtypes = [
                    wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT,
                ]
                self._user32.RegisterHotKey.restype = wintypes.BOOL
                self._user32.UnregisterHotKey.argtypes = [
                    wintypes.HWND, ctypes.c_int,
                ]
                self._user32.UnregisterHotKey.restype = wintypes.BOOL
            except Exception:
                pass
        self._hwnd = None
        self._registered = False
        self._sequence = None

    @property
    def is_windows(self):
        return sys.platform == "win32" and self._user32 is not None

    @property
    def registered(self):
        return self._registered

    @property
    def sequence(self):
        return self._sequence

    def register(self, hwnd, text):
        """Register text (e.g. Ctrl+Shift+H) on hwnd. Idempotent."""
        if not self.is_windows:
            return None

        parsed = parse_sequence(text)
        if parsed is None:
            raise HotkeyError(_ERROR_INVALID + f"(' {text} ')")
        mods, vk = parsed

        if self._registered and self._sequence == str(text):
            return True

        # Replace: always unregister first so there is never a duplicate.
        self.unregister()

        ctypes.windll.kernel32.SetLastError(0)
        ok = self._user32.RegisterHotKey(
            ctypes.c_void_p(int(hwnd)), HOTKEY_ID, mods, vk
        )
        if not ok:
            code = ctypes.get_last_error()
            if code == 0:
                # RegisterHotKey can fail with last-error 0 when the
                # keys are already registered (commonly by another
                # JARVIS instance or another app). Treat it as in-use:
                # honest, and never a silent success.
                code = 1409
            raise HotkeyError(self._describe(code, str(text)))

        self._hwnd = int(hwnd)
        self._registered = True
        self._sequence = str(text)
        return True

    def unregister(self):
        """Release the hotkey. Safe to call many times."""
        if not self.is_windows or not self._registered:
            self._registered = False
            self._sequence = None
            return
        try:
            self._user32.UnregisterHotKey(
                ctypes.c_void_p(int(self._hwnd)), HOTKEY_ID
            )
        except Exception:
            pass
        self._registered = False
        self._hwnd = None
        self._sequence = None

    @staticmethod
    def _describe(code, text):
        # 1409 = ERROR_HOTKEY_ALREADY_REGISTERED
        if code == 1409:
            return _ERROR_IN_USE + f"({text} is already registered.)"
        if code in (87, 123, 1004):
            return _ERROR_INVALID + f"(' {text} ', Windows error {code}.)"
        return (
            "Windows would not register that shortcut "
            f"(' {text} ', Windows error {code}). "
            "Pick a different shortcut."
        )


class _Msg(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", ctypes.c_ulong),
        ("pt_x", ctypes.c_long),
        ("pt_y", ctypes.c_long),
    ]


def is_hotkey_message(event_type, message):
    """
    True if a Qt nativeEvent is our WM_HOTKEY.

    Qt passes message as a raw VoidPtr to an MSG struct, not as an
    object with attributes. Read message + wParam from memory.
    Also accept a struct-like object (tests, other Qt versions).
    """
    if not event_type or "windows" not in str(event_type).lower():
        return False

    # Struct-like object.
    try:
        return (
            int(message.message) == WM_HOTKEY
            and int(message.wParam) == HOTKEY_ID
        )
    except Exception:
        pass

    # Raw pointer: cast to MSG and read fields.
    try:
        addr = int(message)
        if addr:
            msg = ctypes.cast(addr, ctypes.POINTER(_Msg)).contents
            return msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID
    except Exception:
        pass

    return False

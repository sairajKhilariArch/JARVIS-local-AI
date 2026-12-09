"""
Text-only clipboard access for JARVIS.

The clipboard is treated as untrusted data: it is only ever read as text,
never executed as a command or code, and never sent to the language model.

All operating-system specific code lives in this module, so supporting
another platform later only means adding a new ClipboardBackend subclass
and returning it from create_backend().
"""

import sys

from config.settings import Settings


# The three things a clipboard can look like to JARVIS.
TEXT = "text"
EMPTY = "empty"
UNSUPPORTED = "unsupported"


class ClipboardError(Exception):
    """The clipboard could not be read, written or cleared."""


class ClipboardBackend:
    """The small interface every clipboard backend must provide."""

    def read(self):
        """Return (kind, text) where kind is TEXT, EMPTY or UNSUPPORTED."""

        raise NotImplementedError

    def write(self, text):
        """Replace the clipboard contents with `text`."""

        raise NotImplementedError

    def clear(self):
        """Remove the clipboard contents."""

        raise NotImplementedError


class WindowsClipboard(ClipboardBackend):
    """Windows text clipboard using pyperclip (ctypes, no extra modules)."""

    def __init__(self, module=None):
        # The module is imported lazily so importing this file never fails.
        self._module = module

    @property
    def module(self):

        if self._module is None:

            try:
                import pyperclip
            except ImportError as error:
                raise ClipboardError(
                    "Clipboard support needs the 'pyperclip' package. "
                    "Install it with: pip install pyperclip"
                ) from error

            self._module = pyperclip

        return self._module

    def read(self):

        try:
            text = self.module.paste()
        except Exception as error:
            raise ClipboardError(
                "I could not read the clipboard; another program may be "
                "using it right now."
            ) from error

        if isinstance(text, str) and text != "":
            return TEXT, text

        # pyperclip returns an empty string both for an empty clipboard and
        # for pictures or files. Ask Windows which one it is.
        if _windows_has_other_formats():
            return UNSUPPORTED, ""

        return EMPTY, ""

    def write(self, text):

        try:
            self.module.copy(str(text))
        except Exception as error:
            raise ClipboardError(
                "I could not write to the clipboard; another program may be "
                "using it right now."
            ) from error

    def clear(self):

        # pyperclip empties the clipboard when it is given an empty string.
        self.write("")


class UnsupportedClipboard(ClipboardBackend):
    """Placeholder backend: clipboard commands are Windows-only for now."""

    MESSAGE = "Clipboard commands are only available on Windows for now."

    def read(self):
        raise ClipboardError(self.MESSAGE)

    def write(self, text):
        raise ClipboardError(self.MESSAGE)

    def clear(self):
        raise ClipboardError(self.MESSAGE)


def _windows_has_other_formats():
    """True when the clipboard holds data that is not Unicode text."""

    try:
        import ctypes

        CF_UNICODETEXT = 13
        user32 = ctypes.windll.user32

        if not user32.OpenClipboard(None):
            return False

        try:
            if user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                return False

            return bool(user32.CountClipboardFormats())
        finally:
            user32.CloseClipboard()

    except Exception:
        # The probe is a nicety: if it fails, report the clipboard as empty.
        return False


def create_backend():
    """The clipboard backend for this operating system."""

    if sys.platform.startswith("win"):
        return WindowsClipboard()

    return UnsupportedClipboard()


class ClipboardManager:
    """Read, write and clear the clipboard, and shorten text for speaking."""

    def __init__(self, backend=None, max_chars=None):

        self.backend = (
            backend if backend is not None else create_backend()
        )

        self.max_chars = (
            max_chars
            if max_chars is not None
            else Settings.CLIPBOARD_MAX_CHARS
        )

    def read(self):
        """(kind, text) where kind is TEXT, EMPTY or UNSUPPORTED."""

        kind, text = self.backend.read()

        if kind == TEXT and isinstance(text, str) and text != "":
            return TEXT, text

        if kind == UNSUPPORTED:
            return UNSUPPORTED, ""

        return EMPTY, ""

    def write(self, text):
        """Put text on the clipboard and return how many characters."""

        self.backend.write(text)
        return len(text)

    def clear(self):

        self.backend.clear()

    def preview(self, text):
        """(text, was_shortened) so a huge clipboard is not read aloud."""

        if len(text) <= self.max_chars:
            return text, False

        return text[: self.max_chars].rstrip() + "...", True

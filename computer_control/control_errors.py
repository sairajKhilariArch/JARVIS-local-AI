"""
Errors for real computer control (mouse, keyboard, screen and OCR).

Every error message is safe to speak: it says what went wrong and what the
user can do, and it never includes a command, a path to a secret, or a
traceback.
"""


class ControlError(Exception):
    """A computer action cannot be done, or its arguments are not safe."""


class ControlUnavailable(Exception):
    """The Windows control library is not installed on this computer."""


class OcrUnavailable(ControlUnavailable):
    """The OCR program is not installed, so screen text cannot be read."""

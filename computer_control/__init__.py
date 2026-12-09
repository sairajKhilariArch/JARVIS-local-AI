"""Computer control for JARVIS: files, clipboard, windows and system."""

from computer_control.clipboard_commands import ClipboardController
from computer_control.file_commands import FileController
from computer_control.system_commands import SystemController
from computer_control.window_commands import WindowController

__all__ = [
    "ClipboardController",
    "FileController",
    "SystemController",
    "WindowController",
]

"""
Platform abstraction for opening files and folders.

Only the modules in this package know about an operating system, so Linux
and macOS support can be added later without touching the parser.
"""

import platform
from dataclasses import dataclass


UNSUPPORTED_MESSAGE = (
    "Opening files and folders is only supported on Windows for now."
)


@dataclass
class LaunchResult:
    success: bool
    message: str


class PlatformOpener:
    """Fallback opener for platforms that are not implemented yet."""

    name = "unsupported"

    def open_path(self, path):
        return LaunchResult(False, UNSUPPORTED_MESSAGE)


def create_opener():
    """The opener for the current operating system."""

    if platform.system() == "Windows":
        from computer_control.windows import WindowsOpener

        return WindowsOpener()

    return PlatformOpener()

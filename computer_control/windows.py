"""
Windows-specific file and folder opening.

This is the only place that knows how Windows starts a file with its
default application.
"""

import os

from computer_control.launcher import LaunchResult, PlatformOpener


class WindowsOpener(PlatformOpener):
    name = "windows"

    def open_path(self, path):
        """Open a file with its default app, or a folder in Explorer."""

        name = os.path.basename(str(path)) or str(path)

        try:
            if not hasattr(os, "startfile"):
                return LaunchResult(False, "I cannot open files here.")

            os.startfile(str(path))

            return LaunchResult(True, f"Opening {name}.")

        except OSError:
            return LaunchResult(False, f"I could not open {name}.")

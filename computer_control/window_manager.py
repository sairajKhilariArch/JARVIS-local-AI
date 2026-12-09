"""
Finding and acting on open windows, independent of the operating system.

Matching is deliberately strict: a window action needs exactly one clear
match, so JARVIS never minimises or closes the wrong application.
"""

from computer_control.window_backend import (
    WindowError,
    WindowInfo,
    create_backend,
)
from config.settings import Settings


def _without_exe(name):

    cleaned = str(name or "").strip().lower()

    if cleaned.endswith(".exe"):
        return cleaned[: -len(".exe")]

    return cleaned


class WindowManager:
    """A safe, front-end-neutral way to inspect and change windows."""

    def __init__(self, backend=None, max_items=None):

        self.backend = backend if backend is not None else create_backend()

        self.max_items = (
            max_items
            if max_items is not None
            else Settings.WINDOW_LIST_MAX_ITEMS
        )

    # ------------------------------------------------------------------

    def list_windows(self):
        """Every open application window."""

        return list(self.backend.list_windows())

    def foreground(self):
        """The window in front, or None when Windows does not report it."""

        getter = getattr(self.backend, "foreground", None)

        return getter() if getter is not None else None

    def focus(self, window):
        self.backend.focus(window)

    def minimize(self, window):
        self.backend.minimize(window)

    def maximize(self, window):
        self.backend.maximize(window)

    def restore(self, window):
        self.backend.restore(window)

    def close(self, window):
        self.backend.close(window)

    # ------------------------------------------------------------------

    def find(self, query):
        """The one window matching `query`, or WindowError.

        Order of preference: an exact window title, an exact application
        name, then a title or application name that contains the query.
        More than one match is an error, never a guess.
        """

        wanted = str(query or "").strip().strip(" .!?\"'").lower()

        if not wanted:
            raise WindowError("Which window do you mean?")

        windows = self.list_windows()

        if not windows:
            raise WindowError("I do not see any open windows.")

        exact_title = [
            window for window in windows if window.title.lower() == wanted
        ]

        if len(exact_title) == 1:
            return exact_title[0]

        exact_process = [
            window
            for window in windows
            if _without_exe(window.process_name) == wanted
            or window.process_name.lower() == wanted
        ]

        if len(exact_process) == 1:
            return exact_process[0]

        matches = []

        for window in windows:

            title = window.title.lower()
            process = _without_exe(window.process_name)

            if wanted in title or (process and wanted in process):
                matches.append(window)

        if len(matches) == 1:
            return matches[0]

        if not matches:
            raise WindowError(
                f"I could not find a window matching '{query}'."
            )

        return self._ambiguous(query, matches)

    @staticmethod
    def _ambiguous(query, matches):

        shown = ", ".join(
            f"'{window.title}'" for window in matches[:3]
        )

        if len(matches) > 3:
            shown += f" and {len(matches) - 3} more"

        raise WindowError(
            f"I found {len(matches)} windows matching '{query}': {shown}. "
            "Please say a more exact window title."
        )

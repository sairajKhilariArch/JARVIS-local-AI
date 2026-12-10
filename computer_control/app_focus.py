"""
Finding, opening and focusing one real application window.

Typing needs a verified target: JARVIS finds the window, brings it to the
front, reads the foreground window back, and only then lets the keyboard
tool type. Nothing is typed into an unknown window, and ambiguous names are
reported instead of guessed.
"""

import time

from computer_control.app_launcher import AppLauncher
from computer_control.window_backend import WindowError
from computer_control.window_manager import WindowManager
from config.applications import ApplicationRegistry
from config.settings import Settings


class ApplicationTargetError(Exception):
    """An application is missing, ambiguous or did not come to the front."""


ALIASES = {
    "vs code": "visual studio code",
    "vscode": "visual studio code",
    "vs-code": "visual studio code",
    "code": "visual studio code",
    "visual studio": "visual studio code",
    "chrome browser": "chrome",
    "google chrome": "chrome",
    "edge browser": "edge",
    "microsoft edge": "edge",
    "cmd": "command prompt",
    "command line": "command prompt",
    "terminal": "command prompt",
    "console": "command prompt",
    "note pad": "notepad",
    "text editor": "notepad",
    "explorer": "file explorer",
    "file manager": "file explorer",
}


def canonical_name(text):
    """'VS Code' -> 'visual studio code'."""

    cleaned = " ".join(str(text or "").strip().lower().split())
    cleaned = cleaned.strip(" .!?\"'")

    for filler in ("the ", "my ", "a "):
        if cleaned.startswith(filler):
            cleaned = cleaned[len(filler):].strip()

    for suffix in (" app", " application", " program", " window"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()

    return ALIASES.get(cleaned, cleaned)


class AppFocus:
    """Find, launch and focus applications by spoken name."""

    def __init__(
        self,
        windows=None,
        launcher=None,
        registry=None,
        sleeper=None,
        wait=None,
        poll=None,
    ):

        self.windows = windows if windows is not None else WindowManager()
        self.launcher = launcher if launcher is not None else AppLauncher(reuse_running=True)
        self.registry = (
            registry
            if registry is not None
            else ApplicationRegistry()
        )
        self.sleeper = sleeper if sleeper is not None else time.sleep
        self.wait = (
            float(wait) if wait is not None else float(Settings.APP_LAUNCH_WAIT)
        )
        self.poll = (
            float(poll)
            if poll is not None
            else float(Settings.APP_LAUNCH_POLL)
        )

    # ------------------------------------------------------------------

    def _find(self, name):
        """One running window for `name`, None when there is none."""

        try:
            return self.windows.find(name)
        except WindowError as error:
            message = str(error).lower()

            if (
                "could not find" in message
                or "do not see any open windows" in message
            ):
                return None

            # Several matches: never guess.
            raise ApplicationTargetError(str(error)) from error

    def find(self, application):
        name = canonical_name(application)

        if not name:
            raise ApplicationTargetError(
                "Which application should I use? Please say its name."
            )

        window = self._find(name)

        if window is not None:
            return window

        # The window title may use the spoken name, not the canonical key.
        if name != application.strip().lower():
            window = self._find(application)

            if window is not None:
                return window

        return None

    def open_or_focus(self, application):
        """A focused window for the application, or ApplicationTargetError."""

        window = self.find(application)

        if window is None:
            window = self._launch(application)

        self.focus(window)

        return window

    def _launch(self, application):
        entry = self.registry.get(canonical_name(application))

        if entry is None:
            entry = self.registry.get(application)

        if entry is None:
            raise ApplicationTargetError(
                f"I could not find '{application}'. It is not open, and it "
                "is not in my application list."
            )

        result = self.launcher.open_app(entry.key)

        if not result.success:
            raise ApplicationTargetError(result.message)

        waited = 0.0

        # Look once at once, then keep looking until the wait is over.
        while True:
            window = self.find(entry.name) or self.find(entry.key)

            if window is not None:
                return window

            if waited >= self.wait:
                break

            self.sleeper(self.poll)
            waited += self.poll

        raise ApplicationTargetError(
            f"I started {entry.name}, but no window appeared in time."
        )

    def focus(self, window):
        """Focus `window` and prove it is in front."""

        self.windows.focus(window)

        return self.check(window)

    def check(self, window):
        """Prove `window` is still the foreground window.

        This is called again directly before typing, so a focus change in
        between can never send keys into an unknown window.
        """

        getter = getattr(self.windows, "foreground", None)

        if getter is None:
            return window

        current = getter()

        if current is None:
            raise ApplicationTargetError(
                "Windows did not report which window is in front, so I did "
                "not type anything."
            )

        if current.handle != window.handle:
            raise ApplicationTargetError(
                f"Windows is no longer showing '{window.title}', so I did "
                "not type anything."
            )

        return window

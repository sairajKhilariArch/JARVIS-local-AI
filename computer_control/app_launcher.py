"""
Open applications and websites from a fixed, safe list.

A program can only start from the allowlist in config/applications.py, with
its own program file and no arguments, so no spoken text becomes a command.
Websites must be http or https addresses.
"""

import os
import subprocess
import webbrowser
from dataclasses import dataclass
from urllib.parse import urlparse

from computer_control.window_manager import WindowManager
from config.applications import (
    ApplicationRegistry,
    create_registry,
    resolve_executable,
)


BAD_ADDRESS = "Please give a normal web address, like youtube.com."


@dataclass
class LaunchResult:
    success: bool
    message: str
    application: str = ""


class AppLauncher:
    """Starts allowlisted applications. Never runs a shell command."""

    def __init__(self, registry=None, starter=None, uri_opener=None,
                 windows=None, reuse_running=False):

        self.registry = (
            registry if registry is not None else ApplicationRegistry()
        )
        self._starter = starter
        self._uri_opener = (
            uri_opener if uri_opener is not None else _start_uri
        )
        self._windows = windows if windows is not None else WindowManager()
        self.reuse_running = bool(reuse_running)

    # ------------------------------------------------------------------
    # running instances
    # ------------------------------------------------------------------

    def running_window(self, application):
        """The window of a running instance, or None when it is not open.

        The window title and the process name are both matched, so the
        usual app names work even when the title has extra text. URI
        entries (like the Windows Settings page) have no process of their
        own, so they are never reported as running here.
        """

        wanted = str(application or "").strip().lower()
        if not wanted:
            return None

        entry = self.registry.get(wanted)

        if entry is None or entry.kind != "executable":
            return None

        executable = str(entry.executable or "").lower()
        process = executable.rsplit("\\", 1)[-1].rsplit(".", 1)[0]

        try:
            windows = self._windows.list_windows()
        except Exception:
            return None

        candidates = []

        for window in windows:
            title = str(window.title or "").lower()
            proc = str(window.process_name or "").lower()
            proc_name = proc[:-4] if proc.endswith(".exe") else proc

            if process and (process in title or process == proc_name
                            or process in proc_name):
                candidates.append(window)

        if len(candidates) == 1:
            return candidates[0]

        if len(candidates) > 1:
            # Several windows of the same app: focus the first one instead
            # of guessing between them.
            return candidates[0]

        return None

    # ------------------------------------------------------------------

    def open_app(self, name):
        application = self.registry.get(name)

        if application is None:
            return LaunchResult(
                False,
                f"I do not have '{str(name).strip()}' in my application "
                f"list. I can open: {self.registry.list_text()}.",
            )

        # With reuse on, a running instance is focused instead of a second
        # window being opened, so repeated "open notepad" requests stay
        # predictable. Off by default so direct launcher calls always start
        # a fresh process, as the older behaviour expected.
        running = (
            self.running_window(application.key)
            if self.reuse_running
            else None
        )

        if running is not None:
            try:
                self._windows.focus(running)
            except Exception:
                pass

            return LaunchResult(
                True,
                f"Switched to '{running.title}' ({application.name}).",
                application.key,
            )

        if application.kind == "uri":
            return self._open_uri(application)

        path, reason = resolve_executable(application)

        if path is None:
            return LaunchResult(False, reason, application.key)

        try:
            self._start(str(path))
        except (OSError, subprocess.SubprocessError) as error:
            return LaunchResult(
                False,
                f"I could not start {application.name}: {error}",
                application.key,
            )

        return LaunchResult(
            True, f"Opened {application.name}.", application.key
        )

    # ------------------------------------------------------------------

    def _open_uri(self, application):

        try:
            self._uri_opener(application.executable)
        except Exception as error:
            return LaunchResult(
                False,
                f"I could not open {application.name}: {error}",
                application.key,
            )

        return LaunchResult(
            True, f"Opened {application.name}.", application.key
        )

    def _start(self, executable):

        if self._starter is not None:
            self._starter(executable)
            return

        subprocess.Popen(
            [executable],
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )


def _start_uri(uri):
    """Open a Windows settings page. The value is from the allowlist."""

    if hasattr(os, "startfile"):
        os.startfile(uri)  # type: ignore[attr-defined]
        return

    raise OSError("Opening this page is only supported on Windows.")


class WebsiteOpener:
    """Opens http and https addresses in the default browser."""

    def __init__(self, opener=None):
        self._opener = opener if opener is not None else webbrowser.open

    def open_website(self, target):
        address = normalise_address(target)

        if address is None:
            return LaunchResult(False, BAD_ADDRESS)

        try:
            opened = self._opener(address)
        except Exception:
            return LaunchResult(False, "I could not open that website.")

        if opened is False:
            return LaunchResult(False, "I could not open that website.")

        return LaunchResult(True, f"Opened {address} in your browser.")


def normalise_address(target):
    """'youtube.com' -> 'https://youtube.com', or None when it is not a URL."""

    cleaned = str(target or "").strip().strip(" .!?\"'")

    if not cleaned or " " in cleaned:
        return None

    if "://" not in cleaned:
        cleaned = "https://" + cleaned

    parsed = urlparse(cleaned)

    if parsed.scheme not in {"http", "https"}:
        return None

    host = parsed.netloc or ""

    if not host or any(character in host for character in (" ", "<", ">", "|")):
        return None

    if "." not in host and host != "localhost":
        return None

    return cleaned


# Backwards-compatible view of the allowlist: key -> program file.
APP_ALLOWLIST = {
    key: application.executable
    for key, application in create_registry().items()
}

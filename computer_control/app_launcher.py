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

    def __init__(self, registry=None, starter=None, uri_opener=None):

        self.registry = (
            registry if registry is not None else ApplicationRegistry()
        )
        self._starter = starter
        self._uri_opener = (
            uri_opener if uri_opener is not None else _start_uri
        )

    # ------------------------------------------------------------------

    def open_app(self, name):
        application = self.registry.get(name)

        if application is None:
            return LaunchResult(
                False,
                f"I do not have '{str(name).strip()}' in my application "
                f"list. I can open: {self.registry.list_text()}.",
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

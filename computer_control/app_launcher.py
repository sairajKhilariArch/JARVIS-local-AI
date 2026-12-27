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
from urllib.parse import quote_plus, urlparse

from computer_control.window_manager import WindowManager
from config.applications import (
    BROWSER_KEYS,
    ApplicationRegistry,
    create_registry,
    resolve_executable,
)


BAD_ADDRESS = "Please give a normal web address, like youtube.com."

# A small controlled website list. A spoken name never becomes a raw link.
WEBSITES = {
    "youtube": ("https://www.youtube.com/", ("youtube", "you tube")),
    "google": ("https://www.google.com/", ("google",)),
    "github": ("https://github.com/", ("github",)),
}

# Search pages for the same controlled websites.
SEARCH_URLS = {
    "youtube": "https://www.youtube.com/results?search_query={query}",
    "google": "https://www.google.com/search?q={query}",
    "github": "https://github.com/search?q={query}",
}


@dataclass
class LaunchResult:
    success: bool
    message: str
    application: str = ""
    url: str = ""


class AppLauncher:
    """Starts allowlisted applications. Never runs a shell command."""

    def __init__(self, registry=None, starter=None, uri_opener=None,
                 windows=None, reuse_running=False):

        if registry is None:
            from computer_control.app_directory import create_finder

            registry = create_finder()

        self.registry = registry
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
            # `name` can be an application key that only the installed
            # scan knows, so the registry dict is checked too.
            applications = getattr(self.registry, "applications", None)

            if applications is not None:
                application = applications.get(name)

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


def resolve_website(target, websites=None):
    """(site name, url) for a known website or a safe http(s) address."""

    cleaned = " ".join(
        str(target or "").strip().strip(" .!?\"'").lower().split()
    )
    table = websites if websites is not None else WEBSITES

    for name, (url, aliases) in table.items():
        if cleaned == name or cleaned in aliases:
            return name, url

    address = normalise_address(target)

    if address is not None:
        return "", address

    return None, None


def search_url(provider, query, templates=None):
    """A safe search URL for a known provider, or None."""

    name = str(provider or "").strip().lower()
    table = templates if templates is not None else SEARCH_URLS
    template = table.get(name)
    text = " ".join(str(query or "").split())

    if not template or not text:
        return None

    return template.format(query=quote_plus(text))


class WebsiteOpener:
    """Opens http and https addresses in the default browser."""

    def __init__(self, opener=None):
        self._opener = opener if opener is not None else webbrowser.open

    def open_website(self, target):
        _site, address = resolve_website(target)

        if address is None:
            return LaunchResult(False, BAD_ADDRESS)

        try:
            opened = self._opener(address)
        except Exception:
            return LaunchResult(False, "I could not open that website.", url=address)

        if opened is False:
            return LaunchResult(False, "I could not open that website.", url=address)

        return LaunchResult(
            True, f"Opened {address} in your browser.", url=address
        )


class BrowserLauncher:
    """Opens one checked web address in the default or a named browser.

    A named browser must be in the application allowlist and in BROWSER_KEYS.
    Its program file is started with the address as one separate argument. No
    shell is used, and the reply never says the page finished loading.
    """

    def __init__(self, registry=None, starter=None, website_opener=None,
                 resolver=None):
        self.registry = (
            registry if registry is not None else ApplicationRegistry()
        )
        self._starter = starter
        self.websites = (
            website_opener if website_opener is not None else WebsiteOpener()
        )
        self._resolver = resolver if resolver is not None else resolve_executable

    def browser_names_text(self):
        names = [
            self.registry.applications[key].name
            for key in sorted(BROWSER_KEYS)
            if key in self.registry.applications
        ]

        if len(names) <= 1:
            return "".join(names)

        return ", ".join(names[:-1]) + " and " + names[-1]

    def open(self, target, browser=None):
        """Open a website name or safe address, optionally in one browser."""

        _site, address = resolve_website(target)

        if address is None:
            return LaunchResult(False, BAD_ADDRESS)

        wanted = str(browser or "").strip()

        if not wanted:
            result = self.websites.open_website(address)

            if result.success:
                result.message = (
                    f"Opened {address} in your default browser."
                )

            return result

        entry = self.registry.get(wanted)

        if entry is None:
            return LaunchResult(
                False,
                f"I do not have '{wanted}' in my browser list. "
                f"I can use: {self.browser_names_text()}.",
                url=address,
            )

        if entry.key not in BROWSER_KEYS:
            return LaunchResult(
                False,
                f"{entry.name} is not a browser I can use. "
                f"I can use: {self.browser_names_text()}.",
                entry.key,
                address,
            )

        path, reason = self._resolver(entry)

        if path is None:
            return LaunchResult(False, reason, entry.key, address)

        try:
            self._start(str(path), address)
        except (OSError, subprocess.SubprocessError) as error:
            return LaunchResult(
                False,
                f"I could not start {entry.name}: {error}",
                entry.key,
                address,
            )

        return LaunchResult(
            True,
            f"Opened {address} in {entry.name}.",
            entry.key,
            address,
        )

    def search(self, provider, query, browser=None):
        """Open a search results page for one controlled provider."""

        url = search_url(provider, query)

        if url is None:
            return LaunchResult(
                False, "I can search YouTube, Google or GitHub."
            )

        return self.open(url, browser=browser)

    def _start(self, executable, address):
        if self._starter is not None:
            self._starter([executable, address])
            return

        subprocess.Popen(
            [executable, address],
            shell=False,
            creationflags=getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            ),
        )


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

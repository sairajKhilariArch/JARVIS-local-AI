"""
The application allowlist.

JARVIS can only start a program named here. Every entry is a fixed key with
fixed names, fixed paths and no arguments, so a spoken sentence can never
become a command line. Add a new program in Settings.APPLICATIONS_EXTRA.
"""

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from config.settings import Settings


ALLOWED_SUFFIXES = frozenset((".exe", ".com", ".cmd", ".bat"))

_APP_PATH_CACHE = {}

SYSTEM_ROOT = r"%SystemRoot%"
PROGRAM_FILES = r"%ProgramFiles%"
PROGRAM_FILES_X86 = r"%ProgramFiles(x86)%"
LOCAL_APPDATA = r"%LOCALAPPDATA%"

# Windows App Paths keys keep the full program path for installed browsers.
APP_PATHS_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"

# Keys that can receive a web address as one separate argument.
BROWSER_KEYS = frozenset(("brave", "chrome", "edge"))


@dataclass(frozen=True)
class Application:
    key: str
    name: str
    kind: str = "executable"
    executable: str = ""
    paths: tuple = ()
    aliases: tuple = field(default_factory=tuple)

    def names(self):
        return (self.key, self.name.lower()) + tuple(
            alias.lower() for alias in self.aliases
        )


APPLICATIONS = {
    "notepad": Application(
        "notepad", "Notepad", executable="notepad.exe",
        aliases=("text editor", "notes", "note pad"),
    ),
    "calculator": Application(
        "calculator", "Calculator", executable="calc.exe",
        aliases=("calc", "calculator app"),
    ),
    "file explorer": Application(
        "file explorer", "File Explorer", executable="explorer.exe",
        aliases=("explorer", "files", "file manager", "my files"),
    ),
    "settings": Application(
        "settings", "Settings", kind="uri", executable="ms-settings:",
        aliases=("windows settings", "system settings", "settings app"),
    ),
    "command prompt": Application(
        "command prompt", "Command Prompt",
        executable=SYSTEM_ROOT + r"\System32\cmd.exe",
        paths=(SYSTEM_ROOT + r"\System32\cmd.exe",),
        aliases=("cmd", "command line", "terminal", "console"),
    ),
    "powershell": Application(
        "powershell", "PowerShell",
        executable=SYSTEM_ROOT + r"\System32\WindowsPowerShell\v1.0\powershell.exe",
        paths=(
            SYSTEM_ROOT + r"\System32\WindowsPowerShell\v1.0\powershell.exe",
        ),
        aliases=("power shell", "pwsh", "windows powershell"),
    ),
    "visual studio code": Application(
        "visual studio code", "Visual Studio Code", executable="code.cmd",
        paths=(
            LOCAL_APPDATA + r"\Programs\Microsoft VS Code\Code.exe",
            PROGRAM_FILES + r"\Microsoft VS Code\Code.exe",
        ),
        aliases=("vs code", "vscode", "code", "vs-code", "visual studio"),
    ),
    "chrome": Application(
        "chrome", "Google Chrome", executable="chrome.exe",
        paths=(
            PROGRAM_FILES + r"\Google\Chrome\Application\chrome.exe",
            PROGRAM_FILES_X86 + r"\Google\Chrome\Application\chrome.exe",
            LOCAL_APPDATA + r"\Google\Chrome\Application\chrome.exe",
        ),
        aliases=("google chrome", "chrome browser", "browser"),
    ),
    "edge": Application(
        "edge", "Microsoft Edge", executable="msedge.exe",
        paths=(
            PROGRAM_FILES_X86 + r"\Microsoft\Edge\Application\msedge.exe",
            PROGRAM_FILES + r"\Microsoft\Edge\Application\msedge.exe",
        ),
        aliases=("microsoft edge", "edge browser"),
    ),
    "brave": Application(
        "brave", "Brave Browser", executable="brave.exe",
        paths=(
            PROGRAM_FILES + r"\BraveSoftware\Brave-Browser\Application\brave.exe",
            PROGRAM_FILES_X86 + r"\BraveSoftware\Brave-Browser\Application\brave.exe",
            LOCAL_APPDATA + r"\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
        aliases=("brave browser", "brave browser app"),
    ),
}


def expand_path(value):
    """A configured path with %VARIABLES% and ~ expanded."""

    return os.path.expandvars(os.path.expanduser(str(value)))


def is_allowed_suffix(path):
    return Path(str(path)).suffix.lower() in ALLOWED_SUFFIXES


def validate_executable(path):
    """
    (Path, "") for a usable program file, or (None, reason).

    Only an existing file with a program suffix is accepted. A script, a
    document or a folder is refused.
    """

    if not str(path or "").strip():
        return None, "no executable path"

    candidate = Path(expand_path(path))

    if not candidate.is_file():
        return None, f"file not found: {candidate}"

    if not is_allowed_suffix(candidate):
        return None, f"not a program file: {candidate.name}"

    return candidate, ""


def _read_app_path(executable_name):
    """The raw Windows App Paths value for one exe name, or "" on failure."""

    try:
        import winreg
    except Exception:
        return ""

    name = str(executable_name or "").strip()

    if not name:
        return ""

    locations = (
        (winreg.HKEY_CURRENT_USER, 0),
        (winreg.HKEY_LOCAL_MACHINE, 0),
        (winreg.HKEY_LOCAL_MACHINE, getattr(winreg, "KEY_WOW64_32KEY", 0)),
        (winreg.HKEY_LOCAL_MACHINE, getattr(winreg, "KEY_WOW64_64KEY", 0)),
    )

    for root, view in locations:
        try:
            with winreg.OpenKey(
                root, APP_PATHS_KEY + "\\" + name, 0, winreg.KEY_READ | view
            ) as key:
                value, _kind = winreg.QueryValueEx(key, "")
        except OSError:
            continue
        except Exception:
            return ""

        text = str(value or "").strip().strip('"')

        if text:
            return text

    return ""


def clear_app_path_cache():
    """Forget every cached App Paths result."""

    _APP_PATH_CACHE.clear()


def resolve_app_path(executable_name, reader=None):
    """(Path, "") for a valid App Paths entry, or (None, "").

    A cached path is checked again every time. A stale entry is dropped and
    the registry is read again, so a removed program is never reported.
    """

    name = str(executable_name or "").strip().lower()

    if not name:
        return None, ""

    cached = _APP_PATH_CACHE.get(name)

    if cached:
        found, _reason = validate_executable(cached)

        if found is not None:
            return found, ""

        _APP_PATH_CACHE.pop(name, None)

    lookup = reader if reader is not None else _read_app_path

    try:
        raw = lookup(executable_name)
    except Exception:
        raw = ""

    raw = str(raw or "").strip().strip('"')

    if not raw:
        return None, ""

    found, _reason = validate_executable(raw)

    if found is None:
        return None, ""

    _APP_PATH_CACHE[name] = str(found)

    return found, ""


def resolve_executable(application):
    """The program file for one application, or (None, reason)."""

    candidates = [application.executable] + list(application.paths)
    tried = []

    for raw in candidates:
        if not str(raw or "").strip():
            continue

        expanded = expand_path(raw)
        looks_like_path = (
            os.path.isabs(expanded)
            or "\\" in expanded
            or "/" in expanded
        )

        if looks_like_path:
            found, reason = validate_executable(expanded)

            if found is not None:
                return found, ""

            tried.append(reason)
            continue

        located = shutil.which(expanded)

        if located:
            return Path(located), ""

        if expanded.lower().endswith(".exe"):
            found, _reason = resolve_app_path(expanded)

            if found is not None:
                return found, ""

        tried.append(f"not on PATH: {expanded}")

    return None, (
        f"I could not find {application.name} on this computer."
    )


def _merge_extra(applications, extra):
    merged = dict(applications)

    for key, entry in (extra or {}).items():
        if not isinstance(entry, dict):
            continue

        cleaned = str(key).strip().lower()

        if not cleaned:
            continue

        base = merged.get(cleaned)

        merged[cleaned] = Application(
            key=cleaned,
            name=str(entry.get("name") or cleaned.title()),
            kind=str(entry.get("kind") or "executable"),
            executable=str(entry.get("executable") or ""),
            paths=tuple(entry.get("paths") or ()),
            aliases=tuple(entry.get("aliases") or (base.aliases if base else ())),
        )

    return merged


def _apply_overrides(applications, overrides):
    merged = dict(applications)

    for key, path in (overrides or {}).items():
        cleaned = str(key).strip().lower()
        entry = merged.get(cleaned)

        if entry is None or not path:
            continue

        merged[cleaned] = Application(
            key=entry.key,
            name=entry.name,
            kind=entry.kind,
            executable=str(path),
            paths=entry.paths,
            aliases=entry.aliases,
        )

    return merged


class ApplicationRegistry:
    """Finds an application by name or alias."""

    def __init__(self, applications=None):

        self.applications = dict(
            applications if applications is not None else create_registry()
        )

        self._by_name = {}

        for key, application in self.applications.items():
            for name in application.names():
                self._by_name.setdefault(normalise_name(name), key)

    def get(self, text):
        name = normalise_name(text)

        if not name:
            return None

        key = self._by_name.get(name)

        return self.applications.get(key) if key else None

    def keys(self):
        return tuple(self.applications)

    def names(self):
        return [application.name for application in self.applications.values()]

    def list_text(self, limit=8):
        names = self.names()

        # Deduplicate while preserving order (allowlist first).
        seen = set()
        unique = []

        for name in names:
            if name in seen:
                continue
            seen.add(name)
            unique.append(name)

        if limit is not None and limit > 0:
            unique = unique[:limit]

        if not unique:
            return ""

        if len(unique) <= 1:
            return "".join(unique)

        return ", ".join(unique[:-1]) + " and " + unique[-1]


def normalise_name(text):
    """'Open the Notepad app' -> 'notepad'."""

    cleaned = " ".join(str(text or "").lower().split())
    cleaned = cleaned.strip(" .!?\"'")

    for filler in ("please ", "the ", "my ", "a "):
        if cleaned.startswith(filler):
            cleaned = cleaned[len(filler):]

    for suffix in (" app", " application", " program", " please"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)]

    return cleaned.strip(" .!?\"'")


def create_registry(extra=None, overrides=None):
    """The allowlist plus the user's extra applications and paths."""

    applications = _merge_extra(
        APPLICATIONS,
        Settings.APPLICATIONS_EXTRA if extra is None else extra,
    )

    applications = _apply_overrides(
        applications,
        Settings.APPLICATION_PATHS if overrides is None else overrides,
    )

    return applications

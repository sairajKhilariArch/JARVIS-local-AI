"""
Application discovery: which programs JARVIS knows about on this device.

Discovery reads the registry (uninstall keys, desktop shortcuts, App Paths)
and the usual install folders. It never installs, moves or edits a program,
and it never guesses a path from a spoken sentence.

Every call reads the machine again, so an app that is installed or removed
shows up at the next lookup.
"""

import os
import re
from pathlib import Path

from config.applications import (
    APPLICATIONS,
    ALLOWED_SUFFIXES,
    Application,
    ApplicationRegistry,
    expand_path,
    resolve_app_path,
    validate_executable,
    normalise_name,
)

# Uninstall keys. Most programs are written to the 64-bit key. The
# WOW6432Node key holds 32-bit programs, and both machines and one user
# install to one of them.
UNINSTALL_KEYS = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
)

# Install folders that usually hold a program's own files.
PROGRAM_FOLDERS = (
    Path("C:/Program Files"),
    Path("C:/Program Files (x86)"),
    Path.home() / "AppData/Local/Programs",
    Path.home() / "AppData/Local/Programs/Python",
    Path.home() / "AppData/Local",
    Path.home() / "AppData/Roaming",
    Path("C:/ProgramData"),
    Path.home() / "scoop/apps",
    Path("C:/ProgramData/chocolatey/bin"),
    Path("C:/ProgramData/chocolatey/lib"),
)

# Installer and runtime entries that are not programs JARVIS can start.
SKIP_NAME_PATTERNS = (
    re.compile(r"^(?:Microsoft|Windows|Java|RTL|VC|Visual C\+|Visual C )", re.I),
    re.compile(
        r"\b(?:Update|Runtime|Visual C\+\+|VCRuntime|KB\d|Service Pack|"
        r"Update for|Feature|Driver|HDR|Location|I2C|Intel|RTC|Audio|"
        r"BIOS|Solution|Toolchain|Runtime)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:SDK|Runtime|App Certification|Desktop Runtime|Host FX|"
        r"Documentation|Development Libraries|Tcl|Add to Path|Executables|"
        r"pip Bootstrap|Core Interpreter|Test Suite|Redistributable|"
        r"Debug Runtime|Additional Runtime|Minimum Runtime)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:NVIDIA|ASUS|AMD|Intel|Razer|Logitech|Realtek|Creative|"
        r"Speaker|Keyboard|Mouse|Joystick|HAL|Driver|Telemetry|Container|"
        r"Service|Update)\b",
        re.I,
    ),
)

MAX_NAME_LENGTH = 40


def _read_value(key, name):
    """One registry value, or None when it is missing or unreadable."""

    try:
        import winreg

        value, _kind = winreg.QueryValueEx(key, name)
        return value
    except Exception:
        return None


def _clean_name(text):
    """'Example App (64-bit)' -> 'Example App'."""

    name = re.sub(
        r"\s*\((?:x86|x64|64-bit|32-bit)\)\s*$", "", str(text or ""))
    name = re.sub(r"\s*\((?:v\d[\d.]*)\)\s*$", "", name)
    name = re.sub(r"\s*-\s+\d+(?:\.\d+)*\s*$", "", name)
    name = name.replace("\u00a0", " ").strip()

    return name[:MAX_NAME_LENGTH]


def _quoted(value):
    """A registry value without the trailing ,0 or ,0.0 icon part."""

    text = str(value or "").strip()

    if not text:
        return ""

    # Windows puts ",0" or ",0.0" on the end of a program path in a
    # shortcut or icon value. The number is not part of the file name.
    text = re.sub(r",\s*\d+(?:\.\d+)?\s*$", "", text)

    return text.strip().strip('"')


def _program_file(value):
    """A real program file from a value, or None.

    The value may be one program, a quoted path, or a command with a
    second argument. Only an existing .exe/.com/.cmd/.bat is accepted.
    """

    text = _quoted(value)

    if not text:
        return None

    # An installer or uninstaller is not the program itself.
    if re.search(
        r"\b(?:unins(?:tall|staller)|setup|upd(?:ate)?|install(?:er)?)\b",
        text,
        re.IGNORECASE,
    ):
        return None

    # Windows paths may contain spaces, so they are read as one item.
    # A command line is split only when it is not one path.
    candidates = []

    raw = str(value or "").strip()

    if len(raw) > 1 and raw[0] == chr(34) and raw[-1] == chr(34):
        # The value was one quoted path, so it stays one item.
        candidates.append(text)
    elif "\\" in text or " " not in text:
        candidates.append(text)
    else:
        parts = text.split()

        if not parts:
            return None

        candidates = [parts[0]]

    for candidate in candidates:
        path = Path(expand_path(candidate))

        if path.is_file() and path.suffix.lower() in ALLOWED_SUFFIXES:
            return path

    return None


def _from_uninstall_key(key, install_hint=""):
    """One Uninstall key: the program name and its program file."""

    name = _clean_name(_read_value(key, "DisplayName"))

    if not name:
        return None

    if _read_value(key, "SystemComponent") == 1:
        return None

    if any(pattern.match(name) for pattern in SKIP_NAME_PATTERNS):
        return None

    icon = _read_value(key, "DisplayIcon")
    uninstall = _read_value(key, "UninstallString")
    quiet = _read_value(key, "QuietUninstallString")

    exe = _program_file(icon) or _program_file(uninstall) or _program_file(quiet)

    # An uninstaller is not the program.
    if exe is not None and re.search(
        r"unins\d*\.exe$", str(exe), re.IGNORECASE
    ):
        exe = None

    if exe is None:
        # Some installers only record a folder. Look for the program in it
        # by name, and by the name of the first file in the folder.
        folder = _read_value(key, "InstallLocation")

        if folder:
            folder = Path(expand_path(str(folder).strip('"')))
            if folder.is_dir():
                wanted = name.lower()
                # Look in the folder (one level).
                for item in folder.glob("*"):
                    if item.suffix.lower() not in ALLOWED_SUFFIXES:
                        continue
                    if wanted in item.name.lower() or item.name.lower() == wanted:
                        exe = item
                        break

    if exe is None and install_hint:
        # A value such as "C:\Program Files\App\app.exe" without a name
        # extension is still a program when the file exists.
        hint = Path(expand_path(str(install_hint).strip('"')))
        if hint.is_file() and hint.suffix.lower() in ALLOWED_SUFFIXES:
            exe = hint

    if exe is None:
        return None

    return Application(
        key=f"installed:{name.lower()}",
        name=name,
        executable=str(exe),
        aliases=(install_hint,) if install_hint else (),
    )


def _read_uninstall_entries():
    """Every application JARVIS finds in the uninstall keys, read-only."""

    found = []
    seen = set()

    try:
        import winreg
    except Exception:
        return found

    views = (
        winreg.KEY_READ,
        winreg.KEY_READ | getattr(winreg, "KEY_WOW64_32KEY", 0),
        winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
    )

    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in views:
            for subkey in UNINSTALL_KEYS:
                try:
                    parent = winreg.OpenKey(hive, subkey, 0, view)
                except Exception:
                    continue

                try:
                    count = winreg.QueryInfoKey(parent)[0]
                    for index in range(count):
                        try:
                            name_key = winreg.EnumKey(parent, index)
                            with winreg.OpenKey(parent, name_key, 0, view) as key:
                                entry = _from_uninstall_key(key)
                        except Exception:
                            entry = None

                        if entry is None:
                            continue

                        if entry.name.lower() in seen:
                            continue

                        seen.add(entry.name.lower())
                        found.append(entry)
                finally:
                    winreg.CloseKey(parent)

    return found


def _read_shortcut_targets(path):
    """Program files that a .lnk shortcut points to, read-only."""

    targets = []

    try:
        import shelllink
    except Exception:
        return targets

    try:
        link = shelllink.Shortcut(str(path))
        target = str(link.GetPath() or "").strip()
    except Exception:
        return targets

    if not target:
        return targets

    found = _program_file(target) or _program_file(Path(target).name)

    if found is not None:
        targets.append(found)

    return targets


def _desktop_folders():
    """The desktop folders, including a desktop that was moved."""

    folders = []

    try:
        import winreg
    except Exception:
        return folders

    for key_name in (
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
    ):
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, key_name, 0, winreg.KEY_READ
            ) as key:
                value = _read_value(key, "Desktop")
            if value:
                folders.append(str(value))
        except Exception:
            continue

    return folders


def _read_shortcuts():
    """Programs that appear as desktop or start-menu shortcuts."""

    found = []
    seen = set()

    for folder in _desktop_folders():
        path = Path(os.path.expandvars(str(folder).strip('"'))).expanduser()
        try:
            if not path.is_dir():
                continue
            for link in path.rglob("*.lnk"):
                for target in _read_shortcut_targets(link):
                    key = str(target).lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append(target)
        except Exception:
            continue

    # The start menu is a common place for shortcuts, but it needs the
    # shell folder names, so it is read when those folders exist.
    for folder in (
        Path.home() / "AppData/Roaming/Microsoft/Windows/Start Menu/Programs",
        Path.home() / "AppData/Local/Microsoft/Windows/Start Menu/Programs",
        Path("C:/ProgramData/Microsoft/Windows/Start Menu/Programs"),
    ):
        try:
            if not folder.is_dir():
                continue
            for link in folder.rglob("*.lnk"):
                for target in _read_shortcut_targets(link):
                    key = str(target).lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append(target)
        except Exception:
            continue

    return found


def _read_app_paths():
    """Program paths Windows recorded in App Paths, for known names."""

    found = []

    for application in APPLICATIONS.values():
        name = str(application.executable or "")

        if not name.lower().endswith(".exe"):
            continue

        path, _reason = resolve_app_path(name)

        if path is not None:
            found.append(Application(
                key=f"apppath:{application.key}",
                name=application.name,
                executable=str(path),
            ))

    return found


def _read_program_folders():
    """Program files in the usual install folders, as a last resort.

    Only a small set of folders is read, so this stays fast. A program
    that is not in a uninstall key and not in a known folder is not
    listed.
    """

    found = []
    seen = set()

    # Skip helper executables that are not programs JARVIS can start.
    _skip_exe = re.compile(
        r"unins|uninstall|setup|update|install|helper|service|updater|"
        r"launcher|crash|reporter|diagnostic|utility|"
        r"extexport|iediag|ieinstal|ielowutil|iexplore|mpcmdrun|mpeng|"
        r"ambiguous|classifier|cntraining|combine|dawg|lstmeval|lstmtraining|"
        r"merge_unicharset|mftraining|set_unicharset|shapeclustering|"
        r"text2image|unicharset|wordlist|winpath",
        re.IGNORECASE,
    )

    for folder in PROGRAM_FOLDERS:
        try:
            if not folder.is_dir():
                continue
            # Read up to three levels deep, so programs in nested
            # subfolders are found (most programs live in a subfolder,
            # not at the top).
            for suffix in (".exe", ".com", ".cmd", ".bat"):
                for pattern in (
                    "*" + suffix,
                    "*/*" + suffix,
                    "*/*/*" + suffix,
                    "*/*/*/*" + suffix,
                ):
                    for item in folder.glob(pattern):
                        if not item.is_file():
                            continue
                        if _skip_exe.search(item.name):
                            continue
                        key = str(item).lower()
                        if key in seen:
                            continue
                        seen.add(key)
                        found.append(Application(
                            key=f"path:{key}",
                            name=item.stem,
                            executable=str(item),
                        ))
        except Exception:
            continue

    return found


def discovered_applications():
    """Every application JARVIS found on this device.

    The list is read on every call, so it matches the machine right now.
    Only the disk, the registry and App Paths are read. Nothing starts.
    """

    entries = []
    seen = set()

    def add(application):
        if application is None:
            return

        try:
            path, _reason = validate_executable(application.executable)
        except Exception:
            path = None

        if path is None:
            return

        name = _clean_name(application.name).strip(" .!?")
        if not name:
            return

        # Skip names that are not end-user programs.
        if any(pattern.match(name) for pattern in SKIP_NAME_PATTERNS):
            return

        key = str(application.key or f"path:{path}".lower())

        # A built-in entry wins, so the list stays predictable.
        builtin_key = None

        for known_key in APPLICATIONS:
            known_name = APPLICATIONS[known_key].name.lower()
            known_aliases = {
                alias.lower() for alias in APPLICATIONS[known_key].aliases
            }

            if name.lower() == known_name or name.lower() in known_aliases:
                builtin_key = known_key
                break

        if builtin_key is not None:
            key = builtin_key

        if key in seen:
            return

        seen.add(key)
        entries.append(Application(
            key=key,
            name=name,
            executable=str(path),
            aliases=tuple(application.aliases or ()),
        ))

    # The allowlist first, in its fixed order.
    for key, application in APPLICATIONS.items():
        path, _reason = validate_executable(application.executable)

        if path is not None:
            seen.add(key)
            entries.append(Application(
                key=key,
                name=application.name,
                executable=str(path),
                aliases=tuple(application.aliases or ()),
            ))

    for entry in _read_uninstall_entries():
        add(entry)

    for entry in _read_shortcuts():
        add(Application(
            key=f"shortcut:{str(entry).lower()}",
            name=Path(entry).stem,
            executable=str(entry),
        ))

    for entry in _read_app_paths():
        add(entry)

    for entry in _read_program_folders():
        add(entry)

    return entries


class ApplicationDirectory:
    """Reads the installed applications and finds one by name or alias."""

    def __init__(self, applications=None):
        # The allowlist plus the user's extra entries from
        # Settings.APPLICATIONS_EXTRA. The installed scan is added on every
        # lookup, so it always matches the machine as it is now.
        from config.applications import create_registry

        if applications is None:
            base = ApplicationRegistry(create_registry())
        else:
            base = ApplicationRegistry(applications)

        self._base = base

    # ------------------------------------------------------------------
    # the installed list
    # ------------------------------------------------------------------

    def all_applications(self):
        """The allowlist plus every program found on this device."""

        entries = dict(self._base.applications)

        for application in discovered_applications():
            entries.setdefault(application.key, application)

        return entries

    def names(self):
        return [entry.name for entry in self.all_applications().values()]

    def list_text(self, limit=8):
        """A short list of names JARVIS can open, for a spoken reply."""

        names = []
        seen = set()

        for entry in self.all_applications().values():
            name = entry.name

            if name in seen:
                continue

            seen.add(name)
            names.append(name)

            if len(names) >= limit:
                break

        if not names:
            return ""

        if len(names) <= 1:
            return names[0]

        return ", ".join(names[:-1]) + " and " + names[-1]

    # ------------------------------------------------------------------
    # lookup
    # ------------------------------------------------------------------

    def get(self, text):
        """The application for a name or alias, or None."""

        if text is None:
            return None

        from config.applications import normalise_name

        wanted = normalise_name(text)

        if not wanted:
            return None

        # 1. The allowlist and the user's extra entries.
        entry = self._base.get(wanted)

        if entry is not None:
            return entry

        # 2. A program found on disk.
        matches = [
            entry for entry in self.all_applications().values()
            if self._matches(entry, wanted)
        ]

        if len(matches) == 1:
            return matches[0]

        return None

    @staticmethod
    def _matches(entry, wanted):
        """True when `wanted` names this program, with no extra words."""

        names = [normalise_name(entry.name)]
        names.extend(
            normalise_name(alias) for alias in (entry.aliases or ())
        )

        if wanted in names:
            return True

        if len(wanted.split()) > 2:
            return False

        # A short word is accepted when it is the start or the end of
        # the name, for example "code" in "Visual Studio Code".
        return any(
            name == wanted or name.startswith(wanted + " ")
            or name.endswith(" " + wanted)
            for name in names
            if name
        )

    def is_known(self, text):
        return self.get(text) is not None


def create_directory():
    """The directory JARVIS uses for application discovery."""

    return ApplicationDirectory()


def create_finder():
    """A registry that also finds apps installed on this device."""

    from config.applications import ApplicationRegistry

    class Finder(ApplicationRegistry):
        def get(self, text):
            entry = super().get(text)

            if entry is not None:
                return entry

            # A short name such as "gimp" for "GIMP 3.2.8".
            directory = ApplicationDirectory()

            return directory.get(text)

    directory = ApplicationDirectory()

    return Finder(directory.all_applications())


def scan_installed_applications():
    """A short summary of the installed list, for tests and messages."""

    entries = discovered_applications()

    return {
        "count": len(entries),
        "names": [entry.name for entry in entries],
    }

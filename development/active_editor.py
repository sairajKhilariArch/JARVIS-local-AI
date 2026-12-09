"""
The file that is open in the editor in front.

VS Code shows the active tab and the workspace folder in its window title.
This module reads that title, takes the file name, and finds the same file
inside one of the allowed project folders. It never guesses between two
files and it never writes anything.

No extra dependency is used: the window is read through the existing window
manager, and the file is found with the existing allowed path rules.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from computer_control.window_manager import WindowManager
from config.settings import Settings
from development.paths import ProjectPaths


EDITOR_TITLES = ("visual studio code",)
EDITOR_PROCESSES = ("code.exe", "code - insiders.exe")

FILE_IN_TITLE = re.compile(
    r"(?<![\w.])(?P<name>[A-Za-z0-9_][A-Za-z0-9_.-]*\."
    r"(?:py|pyi|js|jsx|ts|tsx|html|htm|css|scss|json|md|txt|java|kt|cs|"
    r"c|h|cpp|hpp|go|rs|rb|php|swift|sql|sh|ps1|yml|yaml|toml|ini|xml|"
    r"vue|svelte|astro))(?![\w.])",
    re.IGNORECASE,
)

SKIPPED_FOLDERS = frozenset((
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
    "env", "dist", "build", ".next", ".nuxt", "target", ".idea", ".vscode",
    "models", ".jarvis_backups",
))

MAX_DEPTH = 6
MAX_FOLDERS = 8000


class ActiveEditorError(Exception):
    """The editor or its file cannot be determined safely."""


@dataclass(frozen=True)
class ActiveFile:
    window_title: str
    process_name: str
    path: Path
    project_root: Path

    @property
    def name(self):
        return self.path.name

    @property
    def relative_path(self):
        try:
            return self.path.relative_to(self.project_root).as_posix()
        except ValueError:
            return self.path.name


def file_names_in_title(title):
    """Every file name shown in an editor window title, in order."""

    found = []
    seen = set()

    for match in FILE_IN_TITLE.finditer(str(title or "")):
        name = match.group("name")

        if name.lower() in seen:
            continue

        seen.add(name.lower())
        found.append(name)

    return found


def is_editor(window):
    """True when a window belongs to a supported editor."""

    process = str(getattr(window, "process_name", "") or "").lower()
    title = str(getattr(window, "title", "") or "").lower()

    return process in EDITOR_PROCESSES or any(
        marker in title for marker in EDITOR_TITLES
    )


class ActiveEditor:
    """Finds the file shown in the active editor window."""

    def __init__(self, windows=None, paths=None, roots=None):

        self.windows = windows if windows is not None else WindowManager()
        self.paths = paths if paths is not None else ProjectPaths()
        self.roots = tuple(
            Path(root).expanduser().resolve()
            for root in (
                roots
                if roots is not None
                else Settings.PROJECT_ALLOWED_DIRECTORIES
            )
        )

    # ------------------------------------------------------------------

    def foreground(self):
        getter = getattr(self.windows, "foreground", None)
        window = getter() if getter is not None else None

        if window is None:
            raise ActiveEditorError(
                "Windows did not report which window is in front, so I "
                "cannot see the open file."
            )

        return window

    def find(self):
        """The ActiveFile in the editor, or ActiveEditorError.

        The editor does not have to be the window in front: JARVIS itself
        is in front while the user speaks. When VS Code is behind it, the
        real window list is used. Several editor windows are never guessed.
        """

        window = self.foreground()

        if not is_editor(window):
            window = self._only_editor()

        if window is None:
            raise ActiveEditorError(
                "I do not see an open VS Code window, so I cannot tell which "
                "file to change. Open the file in VS Code first."
            )

        names = file_names_in_title(window.title)

        if not names:
            raise ActiveEditorError(
                "I cannot see a file name in the VS Code window, so I do "
                "not know which file to change. Open the file and save it, "
                "then try again."
            )

        matches = []

        for name in names:
            matches = self._find(name)

            if matches:
                break

        if not matches:
            raise ActiveEditorError(
                "The file in VS Code is not inside a folder I am allowed to "
                f"change. I looked for {', '.join(names[:3])}."
            )

        if len(matches) > 1:
            shown = ", ".join(
                str(path.relative_to(root))
                for path, root in matches[:4]
            )
            raise ActiveEditorError(
                "I found more than one file with that name: "
                f"{shown}. Please give the full path."
            )

        path, root = matches[0]

        return ActiveFile(
            window_title=window.title,
            process_name=window.process_name,
            path=path,
            project_root=root,
        )

    def _only_editor(self):
        """The one open editor window, or None/ActiveEditorError."""

        lister = getattr(self.windows, "list_windows", None)
        windows = lister() if lister is not None else []
        editors = [window for window in windows if is_editor(window)]

        if not editors:
            return None

        if len(editors) > 1:
            titles = ", ".join(f"'{item.title}'" for item in editors[:3])
            raise ActiveEditorError(
                f"I see {len(editors)} VS Code windows: {titles}. Please "
                "tell me the file name or the folder."
            )

        return editors[0]

    # ------------------------------------------------------------------

    def _find(self, name):
        """[(path, project root)] for one file name inside allowed roots."""

        matches = []

        # The default project is the most likely place, and it is cheap.
        try:
            default = self.paths.resolve()
        except Exception:
            default = None

        if default is not None:
            candidate = default / name

            if candidate.is_file():
                return [(candidate.resolve(), default)]

        for root in self.roots:
            if not root.is_dir():
                continue

            found = self._walk(root, name, matches)

            if found:
                break

        return matches

    @staticmethod
    def _walk(root, name, matches):
        wanted = name.lower()
        seen = 0

        for folder, folders, files in _walk_folders(root):
            seen += 1

            if seen > MAX_FOLDERS:
                break

            for file_name in files:
                if file_name.lower() != wanted:
                    continue

                path = Path(folder) / file_name
                entry = (path.resolve(), root)

                if entry not in matches:
                    matches.append(entry)

                if len(matches) > 1:
                    return True

        return bool(matches)


def _walk_folders(root):
    """Breadth-first folders, without heavy or hidden build folders."""

    import os

    queue = [(str(root), 0)]

    while queue:
        folder, depth = queue.pop(0)

        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue

        folders = []
        files = []

        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if (
                        entry.name.lower() not in SKIPPED_FOLDERS
                        and depth < MAX_DEPTH
                    ):
                        folders.append(entry.name)
                elif entry.is_file(follow_symlinks=False):
                    files.append(entry.name)
            except OSError:
                continue

        yield folder, folders, files

        for child in sorted(folders):
            queue.append((os.path.join(folder, child), depth + 1))


__all__ = [
    "ActiveEditor",
    "ActiveEditorError",
    "ActiveFile",
    "file_names_in_title",
    "is_editor",
]

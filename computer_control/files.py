"""
Safe file and folder management inside user-approved directories.

Every path is resolved and checked against Settings.FILE_ALLOWED_DIRECTORIES
before anything is read or changed. Nothing is ever deleted or overwritten.
"""

import os
import shutil
from datetime import datetime
from pathlib import Path

from computer_control.launcher import create_opener
from config.settings import PROJECT_ROOT, Settings


# Folders that are never walked: they are huge, hidden or irrelevant.
SKIPPED_DIRECTORIES = frozenset((
    ".git", ".venv", "venv", "__pycache__", "node_modules",
    "AppData", "Windows", "Program Files", "Program Files (x86)",
))

FOLDER_SUFFIXES = (" folder", " directory", " path")


class FileAccessError(Exception):
    """A request outside the allowed folders, or one that cannot be done."""


KNOWN_FOLDER_NAMES = {
    "downloads": Path.home() / "Downloads",
    "download": Path.home() / "Downloads",
    "documents": Path.home() / "Documents",
    "document": Path.home() / "Documents",
    "desktop": Path.home() / "Desktop",
    "pictures": Path.home() / "Pictures",
    "picture": Path.home() / "Pictures",
}

PROJECT_FOLDER_NAMES = frozenset((
    "project", "projects", "project folder", "project directory",
    "jarvis", "jarvis folder", "current project", "this project",
))

PROGRAMMING_FOLDER_NAMES = frozenset((
    "programming", "programming folder", "programming directory",
    "programming projects", "github", "github folder", "code folder",
    "workspace", "workspace folder",
))


def known_folder(name):
    """The real folder for a spoken name, or None.

    Only real known folders and configured project paths are returned. The
    caller still checks the result against the allowed roots.
    """

    cleaned = " ".join(str(name or "").strip().lower().split())

    for article in ("the ", "my "):
        if cleaned.startswith(article):
            cleaned = cleaned[len(article):].strip()

    for suffix in FOLDER_SUFFIXES:
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()

    if cleaned in PROJECT_FOLDER_NAMES:
        return Path(PROJECT_ROOT)

    if cleaned in PROGRAMMING_FOLDER_NAMES:
        # Use the real folder with this name above the project, when there
        # is one. C:\programming\github\project -> C:\programming.
        for word in cleaned.split():
            if word in ("folder", "directory", "projects"):
                continue

            for parent in Path(PROJECT_ROOT).parents:
                if parent.name.lower() == word:
                    return parent

        return Path(Settings.PROJECT_WORKSPACE_DIRECTORY)

    return KNOWN_FOLDER_NAMES.get(cleaned)


def _default_allowed_directories():
    """The configured folders, plus the home folder when that is enabled.

    Protected system folders are never added, even with home access on.
    """

    directories = [Path(folder) for folder in Settings.FILE_ALLOWED_DIRECTORIES]

    extra = os.environ.get("JARVIS_FILE_EXTRA_DIRECTORIES", "")

    for item in extra.split(";"):
        item = item.strip()
        if item:
            directories.append(Path(item))

    if getattr(Settings, "FILE_ALLOW_HOME_DIRECTORY", False):
        home = Path.home()

        if not _is_protected(
            home, getattr(Settings, "FILE_PROTECTED_DIRECTORIES", ())
        ):
            directories.append(home)

    return directories


def _is_protected(path, protected):
    """True when path is protected or inside a protected folder."""

    try:
        resolved = Path(path).expanduser().resolve()
    except OSError:
        return False

    if isinstance(protected, (str, Path)):
        protected = (protected,)

    for folder in protected:
        try:
            root = Path(folder).expanduser().resolve()
        except OSError:
            continue

        if resolved == root or root in resolved.parents:
            return True

    return False


class FileManager:

    def __init__(
        self,
        allowed_directories=None,
        max_results=None,
        max_depth=None,
        opener=None,
        access_store=None,
    ):

        self.access_store = access_store

        if access_store is not None:
            self._read_roots = ()
            self._write_roots = ()
        else:
            directories = (
                allowed_directories
                if allowed_directories is not None
                else _default_allowed_directories()
            )

            roots = []
            for directory in directories:
                resolved = Path(directory).expanduser().resolve()
                if resolved not in roots:
                    roots.append(resolved)

            self._read_roots = tuple(roots)
            self._write_roots = tuple(roots)

            if not self._read_roots:
                raise ValueError("At least one allowed directory is required.")

        self.max_results = (
            max_results
            if max_results is not None
            else Settings.FILE_SEARCH_MAX_RESULTS
        )

        self.max_depth = (
            max_depth
            if max_depth is not None
            else Settings.FILE_SEARCH_MAX_DEPTH
        )

        self.opener = opener if opener is not None else create_opener()

    # ------------------------------------------------------------------
    # path validation
    # ------------------------------------------------------------------

    @property
    def read_roots(self):
        if self.access_store is not None:
            return self.access_store.read_roots()
        return self._read_roots

    @property
    def write_roots(self):
        if self.access_store is not None:
            return self.access_store.write_roots()
        return self._write_roots

    @property
    def roots(self):
        return self.read_roots

    @property
    def default_folder(self):
        """Where new folders are created when none is named."""

        if self.write_roots:
            return self.write_roots[0]

        if self.read_roots:
            return self.read_roots[0]

        raise FileAccessError(
            "JARVIS does not have access to any folders. Add one in Settings > Access."
        )

    @staticmethod
    def _resolve_path(path):
        try:
            return Path(path).expanduser().resolve()
        except (OSError, RuntimeError):
            return None

    def ensure_allowed(self, path, modify=False):
        """Resolved path, or FileAccessError when outside the allowed roots."""

        resolved = self._resolve_path(path)

        if resolved is None:
            raise FileAccessError(
                "I could not understand that location."
            )

        roots = self.write_roots if modify else self.read_roots

        if not roots:
            raise FileAccessError(
                "JARVIS does not have access to any folders. "
                "Add one in Settings > Access."
            )

        for root in roots:
            if resolved == root or root in resolved.parents:
                return resolved

        if modify:
            raise FileAccessError(
                "That location is outside the folders JARVIS can modify."
            )

        raise FileAccessError(
            "That location is outside the folders I am allowed to use."
        )

    def folder_by_name(self, name, modify=False):
        """'Downloads', 'my Documents folder' -> an allowed folder path."""

        cleaned = str(name).strip().strip(" .!?\"").lower()

        for article in ("the ", "a "):
            if cleaned.startswith(article):
                cleaned = cleaned[len(article):].strip()

        for suffix in FOLDER_SUFFIXES:
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)].strip()

        if cleaned.startswith("my "):
            cleaned = cleaned[3:].strip()

        if not cleaned:
            raise FileAccessError("Which folder do you mean?")

        roots = self.write_roots if modify else self.read_roots

        for root in roots:
            if root.name.lower() == cleaned:
                return root

        known = known_folder(cleaned)

        if known is not None:
            resolved = self.ensure_allowed(known, modify=modify)

            if resolved.is_dir():
                return resolved

            raise FileAccessError(
                f"The folder '{name}' does not exist on this computer."
            )

        candidate = Path(str(name).strip()).expanduser()

        if candidate.is_absolute():
            return self.ensure_allowed(candidate, modify=modify)

        raise FileAccessError(
            "I don't know the folder "
            f"'{name}'. I can use: "
            + ", ".join(root.name for root in roots)
        )

    # ------------------------------------------------------------------
    # searching and listing
    # ------------------------------------------------------------------

    def _walk(self, roots):
        """Yield files and folders below the roots, with limits."""

        entries = 0

        for root in roots:
            base_depth = len(root.parts)

            for current, directories, files in os.walk(
                root, onerror=lambda _error: None
            ):

                depth = len(Path(current).parts) - base_depth

                if depth >= self.max_depth:
                    directories[:] = []
                else:
                    directories[:] = [
                        name
                        for name in directories
                        if name not in SKIPPED_DIRECTORIES
                        and not name.startswith(".")
                    ]

                for name in files:
                    entries += 1

                    if entries > Settings.FILE_SEARCH_MAX_ENTRIES:
                        return

                    yield Path(current) / name

                for name in directories:
                    entries += 1

                    if entries > Settings.FILE_SEARCH_MAX_ENTRIES:
                        return

                    yield Path(current) / name

    def search(self, name=None, extensions=None, folder=None):
        """Files whose name contains `name` and whose suffix matches."""

        roots = (
            [self.folder_by_name(folder)]
            if folder
            else list(self.read_roots)
        )

        wanted = tuple(
            extension.lower().lstrip(".")
            for extension in (extensions or ())
        )

        needle = name.lower() if name else None
        matches = []

        for path in self._walk(roots):

            if path.is_dir():
                continue

            if wanted and path.suffix.lower().lstrip(".") not in wanted:
                continue

            if needle and needle not in path.name.lower():
                continue

            matches.append(path)

            if len(matches) >= self.max_results:
                break

        return matches

    def find(self, name, folder=None):
        """One existing file or folder by name (or path)."""

        cleaned = str(name).strip().strip(" .!?\"'")

        if not cleaned:
            raise FileAccessError("Which file or folder do you mean?")

        looks_like_path = (
            os.sep in cleaned
            or "/" in cleaned
            or Path(cleaned).is_absolute()
        )

        if looks_like_path:
            candidate = Path(cleaned).expanduser()

            if not candidate.is_absolute():
                candidate = self.default_folder / candidate

            resolved = self.ensure_allowed(candidate)

            if resolved.exists():
                return resolved

            raise FileAccessError(f"I could not find '{cleaned}'.")

        roots = [self.folder_by_name(folder)] if folder else list(self.read_roots)
        wanted = cleaned.lower()

        for root in roots:
            direct = root / cleaned

            if direct.exists():
                return self.ensure_allowed(direct)

        for path in self._walk(roots):
            if path.name.lower() == wanted:
                return path

        raise FileAccessError(f"I could not find '{cleaned}'.")

    def list_directory(self, folder=None):
        """Folders and files directly inside one allowed folder."""

        path = (
            self.folder_by_name(folder)
            if isinstance(folder, str)
            else self.ensure_allowed(folder)
        )

        if not path.exists():
            raise FileAccessError(f"I could not find the folder '{path.name}'.")

        if not path.is_dir():
            raise FileAccessError(f"'{path.name}' is a file, not a folder.")

        try:
            entries = list(path.iterdir())
        except OSError as error:
            raise FileAccessError(
                f"I do not have permission to read '{path.name}'."
            ) from error

        folders = sorted(
            (entry.name for entry in entries if entry.is_dir()),
            key=str.lower,
        )
        files = sorted(
            (entry.name for entry in entries if entry.is_file()),
            key=str.lower,
        )

        limit = Settings.FILE_LIST_MAX_ITEMS

        return {
            "path": path,
            "folders": folders[:limit],
            "files": files[:limit],
            "folder_count": len(folders),
            "file_count": len(files),
        }

    # ------------------------------------------------------------------
    # metadata
    # ------------------------------------------------------------------

    def metadata(self, path):

        resolved = self.ensure_allowed(path)

        if not resolved.exists():
            raise FileAccessError(f"I could not find '{resolved.name}'.")

        try:
            info = resolved.stat()
        except OSError as error:
            raise FileAccessError(
                f"I do not have permission to read '{resolved.name}'."
            ) from error

        return {
            "path": resolved,
            "name": resolved.name,
            "is_dir": resolved.is_dir(),
            "size_bytes": None if resolved.is_dir() else info.st_size,
            "modified": datetime.fromtimestamp(info.st_mtime),
        }

    # ------------------------------------------------------------------
    # changes (never overwrite, never delete)
    # ------------------------------------------------------------------

    def create_folder(self, name, folder=None):

        cleaned = str(name).strip().strip(" .!?\"'")

        if not cleaned:
            raise FileAccessError("What should the new folder be called?")

        if any(separator in cleaned for separator in ("/", "\\")):
            raise FileAccessError("Please give just a folder name, not a path.")

        parent = (
            self.folder_by_name(folder, modify=True)
            if folder
            else self.default_folder
        )

        self.ensure_allowed(parent, modify=True)

        target = parent / cleaned

        if target.exists():
            raise FileAccessError(
                f"'{cleaned}' already exists in {parent.name}."
            )

        try:
            target.mkdir()
        except OSError as error:
            raise FileAccessError(
                f"I could not create '{cleaned}' in {parent.name}."
            ) from error

        return target

    def rename(self, path, new_name):

        source = self.ensure_allowed(path, modify=True)

        if not source.exists():
            raise FileAccessError(f"I could not find '{source.name}'.")

        cleaned = str(new_name).strip().strip(" .!?\"'")

        if not cleaned:
            raise FileAccessError("What should the new name be?")

        if any(separator in cleaned for separator in ("/", "\\")):
            raise FileAccessError("Please give just a name, not a path.")

        target = source.with_name(cleaned)

        if target.exists():
            raise FileAccessError(
                f"'{cleaned}' already exists; I will not overwrite it."
            )

        try:
            source.rename(target)
        except OSError as error:
            raise FileAccessError(
                f"I could not rename '{source.name}'."
            ) from error

        return target

    def move(self, source_path, destination_folder):

        source = self.ensure_allowed(source_path, modify=True)

        if not source.exists():
            raise FileAccessError(f"I could not find '{source.name}'.")

        if source.is_dir():
            raise FileAccessError("I can move files, but not folders.")

        destination = self.folder_by_name(destination_folder, modify=True)
        target = destination / source.name

        if target.exists():
            raise FileAccessError(
                f"'{source.name}' already exists in {destination.name}; "
                "I will not overwrite it."
            )

        try:
            shutil.move(str(source), str(target))
        except OSError as error:
            raise FileAccessError(
                f"I could not move '{source.name}'."
            ) from error

        return target

    def copy(self, source_path, destination_folder):

        source = self.ensure_allowed(source_path)

        if not source.exists():
            raise FileAccessError(f"I could not find '{source.name}'.")

        if source.is_dir():
            raise FileAccessError("I can copy files, but not folders.")

        destination = self.folder_by_name(destination_folder, modify=True)
        target = destination / source.name

        if target.exists():
            raise FileAccessError(
                f"'{source.name}' already exists in {destination.name}; "
                "I will not overwrite it."
            )

        try:
            shutil.copy2(str(source), str(target))
        except OSError as error:
            raise FileAccessError(
                f"I could not copy '{source.name}'."
            ) from error

        return target

    def save_text(self, path, text):
        """Write new text to an allowed file; never overwrites an existing one."""

        target = self.ensure_allowed(path, modify=True)

        if target.exists():
            raise FileAccessError(
                f"'{target.name}' already exists; I will not overwrite it."
            )

        if not target.parent.is_dir():
            raise FileAccessError(
                f"I could not find the folder '{target.parent.name}'."
            )

        try:
            target.write_text(str(text), encoding="utf-8")
        except OSError as error:
            raise FileAccessError(
                f"I could not save '{target.name}'."
            ) from error

        return target

    # ------------------------------------------------------------------

    def open(self, path):

        resolved = self.ensure_allowed(path)

        if not resolved.exists():
            raise FileAccessError(f"I could not find '{resolved.name}'.")

        return self.opener.open_path(resolved)

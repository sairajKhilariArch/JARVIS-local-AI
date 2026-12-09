"""
Path rules for project analysis.

Every project path must be inside one of the allowed folders, and a path
with '..' in it is refused before anything is read. This keeps the engine
away from personal folders and from traversal tricks.
"""

from pathlib import Path

from config.settings import PROJECT_ROOT, Settings
from development.errors import ProjectError


class ProjectPaths:
    """Resolves a project folder safely."""

    def __init__(self, roots=None, default=None):

        configured = (
            roots if roots is not None else Settings.PROJECT_ALLOWED_DIRECTORIES
        )

        self.roots = tuple(
            Path(root).expanduser().resolve() for root in configured
        )

        self.default = (
            Path(default).expanduser().resolve()
            if default is not None
            else Path(PROJECT_ROOT).resolve()
        )

    # ------------------------------------------------------------------

    def default_path(self):
        return self.default

    def _inside(self, path):
        return any(
            path == root or root in path.parents for root in self.roots
        )

    def resolve(self, path=None):
        """An allowed project folder, or ProjectError."""

        if path is None or not str(path).strip():
            candidate = self.default
        else:
            text = str(path).strip().strip("\"'")

            if ".." in Path(text).parts:
                raise ProjectError(
                    "I will not open a path with '..' in it."
                )

            candidate = Path(text).expanduser()

            if not candidate.is_absolute():
                candidate = self.default / candidate

        try:
            resolved = candidate.resolve()
        except OSError as error:
            raise ProjectError("I could not understand that path.") from error

        if not self._inside(resolved):
            self._raise_outside()

        if not resolved.exists():
            raise ProjectError(f"I could not find the folder '{resolved}'.")

        if not resolved.is_dir():
            raise ProjectError(f"'{resolved.name}' is a file, not a folder.")

        return resolved

    def resolve_file(self, project_root, name):
        """One file inside a project folder, or ProjectError."""

        text = str(name or "").strip().strip("\"'")

        if not text:
            raise ProjectError("Which file do you mean?")

        if ".." in Path(text).parts:
            raise ProjectError("I will not open a path with '..' in it.")

        candidate = Path(text)

        if not candidate.is_absolute():
            candidate = project_root / candidate

        try:
            resolved = candidate.resolve()
        except OSError as error:
            raise ProjectError("I could not understand that path.") from error

        if not (resolved == project_root or project_root in resolved.parents):
            raise ProjectError("That file is outside the project folder.")

        if not resolved.is_file():
            raise ProjectError(f"I could not find the file '{text}'.")

        return resolved

    def _raise_outside(self):
        names = ", ".join(root.name for root in self.roots)

        raise ProjectError(
            "That folder is outside the folders I am allowed to read. "
            f"I can read: {names}."
        )

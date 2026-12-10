"""Persistent folder access grants, stored in SQLite.

Each row is one folder JARVIS may use. ``can_read`` controls browsing,
searching and opening; ``can_modify`` controls creating, writing, renaming,
moving and copying inside it. Folders are remembered by path, and when a
folder is moved (same name) the path is repaired automatically. Renamed
folders can be repointed from Settings > Access.

The store is the runtime source of truth when a FileManager is built with it.
"""

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from config.settings import PROJECT_ROOT, Settings

SCHEMA_VERSION = 1

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS folder_access (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        can_read INTEGER NOT NULL DEFAULT 1,
        can_modify INTEGER NOT NULL DEFAULT 0,
        is_default INTEGER NOT NULL DEFAULT 0,
        aliases TEXT NOT NULL DEFAULT '[]',
        previous_paths TEXT NOT NULL DEFAULT '[]',
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        last_seen REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS folder_access_name ON folder_access(name)",
)


class FolderAccessError(Exception):
    """A folder cannot be read, modified or added."""


@dataclass(frozen=True)
class FolderAccess:
    id: int
    path: Path
    name: str
    can_read: bool
    can_modify: bool
    is_default: bool = False
    aliases: tuple = ()
    previous_paths: tuple = ()
    created_at: float = 0.0
    updated_at: float = 0.0
    last_seen: float | None = None

    @property
    def exists(self):
        return self.path.is_dir()

    @property
    def status(self):
        if self.path.is_dir():
            return "ok"
        if self.path.exists():
            return "file"
        return "missing"


def _resolve(path):
    try:
        return Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        return None


def _json_list(value):
    try:
        data = json.loads(value or "[]")
    except (ValueError, TypeError):
        return []
    return tuple(str(item) for item in data if str(item).strip())


def _row_to_entry(row):
    return FolderAccess(
        id=int(row["id"]),
        path=Path(row["path"]),
        name=row["name"],
        can_read=bool(row["can_read"]),
        can_modify=bool(row["can_modify"]),
        is_default=bool(row["is_default"]),
        aliases=_json_list(row["aliases"]),
        previous_paths=_json_list(row["previous_paths"]),
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        last_seen=None if row["last_seen"] is None else float(row["last_seen"]),
    )


def _default_directories():
    """The same seed folders the old FileManager used."""

    directories = [Path(folder) for folder in Settings.FILE_ALLOWED_DIRECTORIES]

    extra = os.environ.get("JARVIS_FILE_EXTRA_DIRECTORIES", "")
    for item in extra.split(";"):
        item = item.strip()
        if item:
            directories.append(Path(item))

    if getattr(Settings, "FILE_ALLOW_HOME_DIRECTORY", False):
        directories.append(Path.home())

    return directories


class FolderAccessStore:
    """SQLite-backed folder grants with path repair."""

    def __init__(self, path=None, seed=True):
        self.path = Path(path) if path is not None else Settings.FOLDER_ACCESS_DB_PATH
        self._lock = threading.RLock()
        self._initialize(seed)

    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------

    def _initialize(self, seed):
        with self._lock, self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA foreign_keys = ON")

            for statement in SCHEMA:
                connection.execute(statement)

            row = connection.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            version = int(row["value"]) if row else 0

            if version < SCHEMA_VERSION:
                # The schema is created with the current version; future
                # migrations would go here.
                connection.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    ("schema_version", str(SCHEMA_VERSION)),
                )

            seeded = connection.execute(
                "SELECT value FROM meta WHERE key = 'seeded'"
            ).fetchone()

            if seed and (seeded is None or not seeded["value"]):
                self._seed_defaults(connection)
                connection.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES ('seeded', '1')"
                )

    def _seed_defaults(self, connection):
        now = time.time()

        for folder in _default_directories():
            resolved = _resolve(folder)

            if resolved is None:
                continue

            try:
                exists = resolved.is_dir()
            except OSError:
                exists = False

            if not exists:
                continue

            connection.execute(
                """
                INSERT OR IGNORE INTO folder_access
                    (path, name, can_read, can_modify, is_default, aliases,
                     previous_paths, created_at, updated_at, last_seen)
                VALUES (?, ?, 1, 1, 1, '[]', '[]', ?, ?, ?)
                """,
                (
                    str(resolved),
                    resolved.name,
                    now,
                    now,
                    now,
                ),
            )

    @contextmanager
    def _connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=5)
        connection.row_factory = sqlite3.Row

        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    # ------------------------------------------------------------------
    # writes
    # ------------------------------------------------------------------

    def add(
        self,
        path,
        can_read=True,
        can_modify=True,
        aliases=(),
        is_default=False,
    ):
        """Add or update a folder grant. Returns the stored entry."""

        resolved = _resolve(path)

        if resolved is None:
            raise FolderAccessError(f"I could not understand that path: {path}")

        try:
            exists = resolved.is_dir()
        except OSError as error:
            raise FolderAccessError(f"I could not read that folder: {error}") from error

        if not exists:
            raise FolderAccessError(f"That folder does not exist: {resolved}")

        clean_aliases = []

        for alias in aliases:
            text = " ".join(str(alias).split())
            if text and not any(
                text.casefold() == existing.casefold() for existing in clean_aliases
            ):
                clean_aliases.append(text)

        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM folder_access WHERE path = ?", (str(resolved),)
            ).fetchone()

            now = time.time()

            if row is not None:
                connection.execute(
                    "UPDATE folder_access SET can_read = ?, can_modify = ?, "
                    "aliases = ?, updated_at = ? WHERE id = ?",
                    (
                        int(bool(can_read)),
                        int(bool(can_modify)),
                        json.dumps(clean_aliases),
                        now,
                        int(row["id"]),
                    ),
                )
                entry = _row_to_entry(
                    connection.execute(
                        "SELECT * FROM folder_access WHERE id = ?",
                        (int(row["id"]),),
                    ).fetchone()
                )
            else:
                cursor = connection.execute(
                    """
                    INSERT INTO folder_access
                        (path, name, can_read, can_modify, is_default, aliases,
                         previous_paths, created_at, updated_at, last_seen)
                    VALUES (?, ?, ?, ?, ?, ?, '[]', ?, ?, ?)
                    """,
                    (
                        str(resolved),
                        resolved.name,
                        int(bool(can_read)),
                        int(bool(can_modify)),
                        int(bool(is_default)),
                        json.dumps(clean_aliases),
                        now,
                        now,
                        now,
                    ),
                )
                entry = _row_to_entry(
                    connection.execute(
                        "SELECT * FROM folder_access WHERE id = ?",
                        (int(cursor.lastrowid),),
                    ).fetchone()
                )

        return entry

    def set_permissions(self, path, can_read=None, can_modify=None):
        """Change the access/modify flags for a folder."""

        entry = self._find_by_query(path)

        if entry is None:
            raise FolderAccessError(f"That folder is not in Access: {path}")

        read = int(entry.can_read if can_read is None else bool(can_read))
        modify = int(entry.can_modify if can_modify is None else bool(can_modify))
        now = time.time()

        with self._lock, self._connection() as connection:
            connection.execute(
                "UPDATE folder_access SET can_read = ?, can_modify = ?, "
                "updated_at = ? WHERE id = ?",
                (read, modify, now, entry.id),
            )

        return self.get(entry.path)

    def update_path(self, old_path, new_path, aliases=None):
        """Point a stored grant at a new path (folder moved or renamed)."""

        old = _resolve(old_path)
        new = _resolve(new_path)

        if old is None or new is None:
            raise FolderAccessError("I could not understand that path.")

        if not new.is_dir():
            raise FolderAccessError(f"The new folder does not exist: {new}")

        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM folder_access WHERE path = ?", (str(old),)
            ).fetchone()

            if row is None:
                # Maybe the caller has the new path or an old alias.
                entry = self._find_by_query(old_path)
                if entry is None:
                    raise FolderAccessError(
                        f"That folder is not in Access: {old_path}"
                    )
                row = connection.execute(
                    "SELECT * FROM folder_access WHERE id = ?", (int(entry.id),)
                ).fetchone()

            clash = connection.execute(
                "SELECT * FROM folder_access WHERE path = ? AND id != ?",
                (str(new), int(row["id"])),
            ).fetchone()

            if clash is not None:
                raise FolderAccessError(
                    f"Access already has a grant for {new}; remove it first."
                )

            previous = list(_json_list(row["previous_paths"]))
            if str(old) not in previous:
                previous.append(str(old))

            clean_aliases = list(_json_list(row["aliases"]))

            if aliases is not None:
                for alias in aliases:
                    text = " ".join(str(alias).split())
                    if text and not any(
                        text.casefold() == existing.casefold()
                        for existing in clean_aliases
                    ):
                        clean_aliases.append(text)

            connection.execute(
                "UPDATE folder_access SET path = ?, name = ?, aliases = ?, "
                "previous_paths = ?, updated_at = ? WHERE id = ?",
                (
                    str(new),
                    new.name,
                    json.dumps(clean_aliases),
                    json.dumps(previous),
                    time.time(),
                    int(row["id"]),
                ),
            )

        return self.get(new)

    def remove(self, path):
        entry = self._find_by_query(path)

        if entry is None:
            return False

        with self._lock, self._connection() as connection:
            connection.execute(
                "DELETE FROM folder_access WHERE id = ?", (int(entry.id),)
            )

        return True

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------

    def entries(self):
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM folder_access ORDER BY name COLLATE NOCASE, path"
            ).fetchall()

        return [_row_to_entry(row) for row in rows]

    def get(self, path):
        entry = self._find_by_query(path)

        if entry is None:
            return None

        with self._lock, self._connection() as connection:
            connection.execute(
                "UPDATE folder_access SET last_seen = ? WHERE id = ?",
                (time.time(), int(entry.id)),
            )

        return self._by_id(entry.id)

    def _by_id(self, entry_id):
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM folder_access WHERE id = ?", (int(entry_id),)
            ).fetchone()

        return _row_to_entry(row) if row is not None else None

    def _find_by_query(self, query):
        text = str(query or "").strip()

        if not text:
            return None

        resolved = _resolve(text)

        with self._connection() as connection:
            if resolved is not None:
                row = connection.execute(
                    "SELECT * FROM folder_access WHERE path = ?", (str(resolved),)
                ).fetchone()

                if row is not None:
                    return _row_to_entry(row)

            rows = connection.execute("SELECT * FROM folder_access").fetchall()

        matches = [
            _row_to_entry(row)
            for row in rows
            if self._matches(_row_to_entry(row), text)
        ]

        if len(matches) == 1:
            return matches[0]

        return None

    @staticmethod
    def _matches(entry, text):
        folded = text.casefold().strip(" .\"'")

        paths = [entry.path, *entry.previous_paths]

        if any(str(path).casefold() == folded for path in paths):
            return True

        if entry.name.casefold() == folded:
            return True

        return any(
            alias.casefold() == folded for alias in entry.aliases
        )

    def find(self, query, repair=False):
        """All grants matching a path, old path, alias or folder name."""

        entries = self.entries()
        matches = [entry for entry in entries if self._matches(entry, query)]

        if not repair:
            return matches

        repaired = []
        seen = set()

        for entry in matches:
            if entry.path.is_dir():
                repaired.append(entry)
                seen.add(entry.id)
                continue

            try:
                updated, status = self.repair_entry(entry)
            except FolderAccessError:
                continue

            if status == "moved" and updated is not None and updated.id not in seen:
                repaired.append(updated)
                seen.add(updated.id)

        return repaired

    def read_roots(self):
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT path FROM folder_access WHERE can_read = 1"
            ).fetchall()

        roots = []

        for row in rows:
            path = Path(row["path"])

            try:
                if path.is_dir():
                    roots.append(path)
            except OSError:
                continue

        return tuple(dict.fromkeys(roots))

    def write_roots(self):
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT path FROM folder_access WHERE can_modify = 1"
            ).fetchall()

        roots = []

        for row in rows:
            path = Path(row["path"])

            try:
                if path.is_dir():
                    roots.append(path)
            except OSError:
                continue

        return tuple(dict.fromkeys(roots))

    # ------------------------------------------------------------------
    # path repair
    # ------------------------------------------------------------------

    def repair_entry(self, entry):
        """If a stored folder moved, find it and update the row.

        Returns ``(entry, status)`` where status is ok, moved, ambiguous or
        missing. A rename is not guessed: the user can repoint it in Access.
        """

        if entry.path.is_dir():
            with self._lock, self._connection() as connection:
                connection.execute(
                    "UPDATE folder_access SET last_seen = ? WHERE id = ?",
                    (time.time(), int(entry.id)),
                )

            return self.get(entry.path), "ok"

        if entry.path.exists():
            return entry, "file"

        candidates = self._find_candidates(entry)

        if len(candidates) == 1:
            updated = self.update_path(entry.path, candidates[0])
            return updated, "moved"

        if len(candidates) > 1:
            return entry, "ambiguous"

        return entry, "missing"

    def repair_all(self):
        """Repair every missing grant that has a unique moved match."""

        repaired = []

        for entry in self.entries():
            if entry.path.is_dir():
                continue

            try:
                updated, status = self.repair_entry(entry)
            except FolderAccessError:
                continue

            if status == "moved" and updated is not None:
                repaired.append(updated)

        return repaired

    def _find_candidates(self, entry):
        """Find a same-named folder, preferring shallow paths."""

        names = {entry.name.casefold()}
        names.update(alias.casefold() for alias in entry.aliases)

        roots = []

        def add(root):
            try:
                root = Path(root).expanduser().resolve()
            except (OSError, RuntimeError):
                return

            if root.is_dir() and root not in roots:
                roots.append(root)

        add(entry.path.parent)
        add(PROJECT_ROOT)
        add(Path.home())

        drive = entry.path.anchor

        if drive:
            add(Path(drive))

        found = []

        for root in roots:
            for path in self._iter_dirs(root, depth=3, limit=1500):
                if path.is_dir() and path.name.casefold() in names:
                    found.append(path)

        # Prefer the shallowest, then the shortest path.
        found.sort(key=lambda path: (len(path.parts), len(str(path))))
        return list(dict.fromkeys(found))

    @staticmethod
    def _iter_dirs(root, depth=3, limit=1500):
        """Yield directories under root up to depth, skipping machine noise."""

        skipped = {
            "$recycle.bin",
            "system volume information",
            "appdata",
            "windows",
            "program files",
            "program files (x86)",
            "programdata",
            ".git",
            "node_modules",
            "venv",
            ".venv",
            "__pycache__",
        }

        counted = 0

        for current, dirs, _files in os.walk(root, topdown=True, followlinks=False):
            if counted >= limit:
                return

            try:
                depth_now = len(Path(current).parts) - len(Path(root).parts)
            except OSError:
                continue

            if depth_now > depth:
                dirs[:] = []
                continue

            keep = []

            for name in dirs:
                full = Path(current) / name

                if name.casefold() in skipped:
                    continue

                try:
                    if full.is_symlink() or full.is_dir():
                        keep.append(name)
                except OSError:
                    continue

            dirs[:] = keep
            counted += 1

            if depth_now < depth:
                yield Path(current)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
"""
Safe text file operations and backups.

A backup is one folder per change:
    <backup root>/<backup id>/meta.json
    <backup root>/<backup id>/original.txt

Every apply and rollback adds one line to history.json. Nothing here runs code.
"""

import hashlib
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from config.settings import Settings
from development.errors import ModificationError

META_FILE = "meta.json"
ORIGINAL_FILE = "original.txt"
HISTORY_FILE = "history.jsonl"
TEMP_MARK = ".jarvis-tmp"


def text_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_text_file(path, max_bytes=None):
    """One text file. Binary, empty and large files are refused."""

    limit = max_bytes if max_bytes is not None else Settings.PROJECT_MAX_FILE_BYTES
    path = Path(path)

    try:
        size = path.stat().st_size
    except OSError as error:
        raise ModificationError(
            f"I could not read '{path.name}'."
        ) from error

    if size > limit:
        raise ModificationError(
            f"'{path.name}' is too large to change safely "
            f"({size} bytes, limit {limit})."
        )

    try:
        raw = path.read_bytes()
    except OSError as error:
        raise ModificationError(
            f"I could not read '{path.name}'."
        ) from error

    if b"\x00" in raw:
        raise ModificationError(f"'{path.name}' is a binary file.")

    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ModificationError(
            f"'{path.name}' is not UTF-8 text."
        ) from error


def write_text_atomic(path, text):
    """Write a file in one step, so a failure leaves the old file intact."""

    path = Path(path)
    temp = path.with_name(path.name + TEMP_MARK)

    try:
        with open(temp, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temp, path)
    except OSError as error:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass

        raise ModificationError(
            f"I could not write '{path.name}': {error}"
        ) from error


@dataclass(frozen=True)
class BackupRecord:
    backup_id: str
    folder: Path
    project: str
    location: str
    relative_path: str
    created_at: float
    proposal_id: str
    original_sha256: str
    applied_sha256: str

    def original_text(self):
        path = self.folder / ORIGINAL_FILE

        try:
            return path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise ModificationError(
                "I could not read that backup file."
            ) from error


def _meta_path(folder):
    return Path(folder) / META_FILE


class BackupStore:
    """Saves one copy of a file before it is changed, and keeps a history."""

    def __init__(self, root=None):
        self.root = Path(
            root if root is not None else Settings.MODIFICATION_BACKUP_DIR
        )

    # ------------------------------------------------------------------

    def create(self, project, location, relative_path, original, applied,
               proposal_id):
        backup_id = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        folder = self.root / backup_id
        meta = {
            "backup_id": backup_id,
            "project": project,
            "location": location,
            "relative_path": relative_path,
            "created_at": time.time(),
            "proposal_id": proposal_id,
            "original_sha256": text_hash(original),
            "applied_sha256": text_hash(applied),
        }

        try:
            folder.mkdir(parents=True, exist_ok=False)

            with open(
                folder / ORIGINAL_FILE, "w", encoding="utf-8", newline=""
            ) as handle:
                handle.write(original)

            _meta_path(folder).write_text(
                json.dumps(meta, indent=2), encoding="utf-8"
            )
        except OSError as error:
            raise ModificationError(
                f"I could not create a backup: {error}"
            ) from error

        return BackupRecord(folder=folder, **meta)

    # ------------------------------------------------------------------

    def records(self):
        """Every backup, newest first."""

        if not self.root.is_dir():
            return []

        records = []

        for folder in sorted(self.root.iterdir(), reverse=True):
            if not folder.is_dir():
                continue

            try:
                meta = json.loads(
                    _meta_path(folder).read_text(encoding="utf-8")
                )
            except (OSError, ValueError):
                continue

            try:
                records.append(BackupRecord(folder=folder, **meta))
            except TypeError:
                continue

        records.sort(key=lambda record: record.created_at, reverse=True)

        return records

    def for_file(self, location, relative_path):
        location = str(Path(location).resolve())
        relative_path = relative_path.replace("\\", "/")

        return [
            record for record in self.records()
            if record.location == location
            and record.relative_path == relative_path
        ]

    def latest(self, location, relative_path):
        records = self.for_file(location, relative_path)

        return records[0] if records else None

    def get(self, backup_id):
        for record in self.records():
            if record.backup_id == backup_id:
                return record

        raise ModificationError(f"I found no backup called '{backup_id}'.")

    # ------------------------------------------------------------------

    def add_history(self, **entry):
        entry.setdefault("time", time.time())

        try:
            self.root.mkdir(parents=True, exist_ok=True)

            with open(
                self.root / HISTORY_FILE, "a", encoding="utf-8"
            ) as handle:
                handle.write(json.dumps(entry) + "\n")
        except OSError:
            # History must never break a completed change.
            pass

    def history(self, limit=10):
        path = self.root / HISTORY_FILE

        if not path.is_file():
            return []

        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

        entries = []

        for line in lines[-limit:]:
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue

        return list(reversed(entries))

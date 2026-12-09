"""
Development task memory.

A small local SQLite database for development work only. It is separate from
the future general conversation memory. It stores requests, stages, files,
approvals, validation results and errors, but never source code and never a
secret.
"""

import json
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from config.settings import Settings
from development.errors import HistoryError
from development.generator import find_secret

SCHEMA_VERSION = 1

STATUS_CREATED = "created"
STATUS_PLANNED = "planned"
STATUS_IN_PROGRESS = "in_progress"
STATUS_WAITING = "waiting_for_approval"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

STATUSES = (
    STATUS_CREATED,
    STATUS_PLANNED,
    STATUS_IN_PROGRESS,
    STATUS_WAITING,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_CANCELLED,
)

FINISHED = (STATUS_COMPLETED, STATUS_CANCELLED)

SCHEMA = {
    1: (
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            project TEXT NOT NULL,
            location TEXT NOT NULL,
            request TEXT NOT NULL,
            goal TEXT NOT NULL,
            intent TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            completed_stages TEXT NOT NULL DEFAULT '[]',
            pending_stages TEXT NOT NULL DEFAULT '[]',
            files_inspected TEXT NOT NULL DEFAULT '[]',
            files_generated TEXT NOT NULL DEFAULT '[]',
            files_modified TEXT NOT NULL DEFAULT '[]',
            approvals TEXT NOT NULL DEFAULT '[]',
            validation TEXT NOT NULL DEFAULT '{}',
            errors TEXT NOT NULL DEFAULT '[]',
            warnings TEXT NOT NULL DEFAULT '[]',
            result TEXT NOT NULL DEFAULT ''
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS task_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS tasks_by_project ON tasks (location)",
        "CREATE INDEX IF NOT EXISTS tasks_by_status ON tasks (status)",
        "CREATE INDEX IF NOT EXISTS tasks_by_time ON tasks (updated_at)",
        "CREATE INDEX IF NOT EXISTS events_by_task ON task_events (task_id)",
    ),
}

TEXT_LIMIT = 600


def _clean(value, limit=TEXT_LIMIT):
    """Short, secret-free text for storage."""

    text = " ".join(str(value if value is not None else "").split())
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)

    if find_secret(text):
        text = "[removed: a secret was in this text]"

    return text[:limit]


def _clean_list(values, limit=20):
    if isinstance(values, str):
        values = [values]

    if not isinstance(values, (list, tuple)):
        return []

    return [_clean(value, 200) for value in values if str(value).strip()][:limit]


@dataclass
class TaskRecord:
    id: str
    project: str
    location: str
    request: str
    goal: str
    intent: str
    status: str
    created_at: float
    updated_at: float
    completed_stages: tuple = field(default_factory=tuple)
    pending_stages: tuple = field(default_factory=tuple)
    files_inspected: tuple = field(default_factory=tuple)
    files_generated: tuple = field(default_factory=tuple)
    files_modified: tuple = field(default_factory=tuple)
    approvals: tuple = field(default_factory=tuple)
    validation: dict = field(default_factory=dict)
    errors: tuple = field(default_factory=tuple)
    warnings: tuple = field(default_factory=tuple)
    result: str = ""
    events: tuple = field(default_factory=tuple)

    # ------------------------------------------------------------------

    @property
    def unfinished(self):
        return self.status not in FINISHED

    def to_text(self):
        stamp = time.strftime(
            "%d %b %Y %H:%M", time.localtime(self.updated_at)
        )

        lines = [
            f"Task {self.id}: {self.goal}",
            f"Project: {self.project} ({self.location})",
            f"Status: {self.status}",
            f"Updated: {stamp}",
            "Request: " + self.request,
        ]

        if self.completed_stages:
            lines.append(
                "Done: " + ", ".join(self.completed_stages)
            )

        if self.pending_stages:
            lines.append(
                "Still to do: " + ", ".join(self.pending_stages)
            )

        if self.files_modified:
            lines.append("Files changed: " + ", ".join(self.files_modified))
        elif self.files_generated:
            lines.append("Files made: " + ", ".join(self.files_generated))

        if self.validation:
            lines.append(
                "Validation: "
                + str(self.validation.get("status", "unknown"))
                + (
                    f" (passed {self.validation.get('passed')}, "
                    f"failed {self.validation.get('failed')})"
                    if "passed" in self.validation else ""
                )
            )

        if self.errors:
            lines.append("Errors: " + "; ".join(self.errors))

        if self.warnings:
            lines.append("Warnings: " + "; ".join(self.warnings))

        if self.events:
            lines.append("Events:")

            for event in self.events[-8:]:
                event_time = time.strftime(
                    "%d %b %H:%M", time.localtime(event.get("created_at", 0))
                )
                lines.append(
                    f"  {event_time} {event.get('kind', '?')}"
                    + (
                        f": {event['detail']}" if event.get("detail") else ""
                    )
                )

        return "\n".join(lines)

    def to_dict(self):
        return {
            "id": self.id,
            "project": self.project,
            "location": self.location,
            "request": self.request,
            "goal": self.goal,
            "intent": self.intent,
            "status": self.status,
            "completed_stages": list(self.completed_stages),
            "pending_stages": list(self.pending_stages),
            "files_inspected": list(self.files_inspected),
            "files_generated": list(self.files_generated),
            "files_modified": list(self.files_modified),
            "validation": dict(self.validation),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "result": self.result,
        }


class DevelopmentHistory:
    """The task memory for development work."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else Path(
            Settings.DEVELOPMENT_DB_PATH
        )
        self._connection = None

    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------

    def connect(self):
        if self._connection is not None:
            return self._connection

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(str(self.path), timeout=5)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            self._connection = connection
            self.initialize(connection)
        except (sqlite3.Error, OSError) as error:
            if self._connection is not None:
                try:
                    self._connection.close()
                except sqlite3.Error:
                    pass

            self._connection = None

            raise HistoryError(
                "I could not open the development history database: "
                f"{error}"
            ) from error

        return self._connection

    def initialize(self, connection=None):
        connection = connection if connection is not None else self.connect()

        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_version "
                "(version INTEGER NOT NULL)"
            )
            row = connection.execute(
                "SELECT version FROM schema_version"
            ).fetchone()
            current = int(row["version"]) if row else 0

            for version in sorted(SCHEMA):
                if version <= current:
                    continue

                for statement in SCHEMA[version]:
                    connection.execute(statement)

                current = version

            if row is None:
                connection.execute(
                    "INSERT INTO schema_version (version) VALUES (?)",
                    (current,),
                )
            else:
                connection.execute(
                    "UPDATE schema_version SET version = ?", (current,)
                )

            connection.commit()
        except sqlite3.DatabaseError as error:
            raise HistoryError(
                "The development history database is damaged or unusable: "
                f"{error}"
            ) from error

        return current

    def close(self):
        if self._connection is not None:
            try:
                self._connection.close()
            except sqlite3.Error:
                pass

            self._connection = None

    @property
    def available(self):
        try:
            self.connect()
        except HistoryError:
            return False

        return True

    # ------------------------------------------------------------------
    # create and update
    # ------------------------------------------------------------------

    def create_task(self, task_id, project, location, request, goal,
                    intent="", status=STATUS_CREATED, pending_stages=(),
                    completed_stages=()):
        connection = self.connect()
        location = self._check_location(location)
        now = time.time()

        try:
            connection.execute(
                """
                INSERT INTO tasks (
                    id, project, location, request, goal, intent, status,
                    created_at, updated_at, completed_stages, pending_stages
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(task_id), _clean(project, 200), location,
                    _clean(request), _clean(goal), _clean(intent, 60),
                    status, now, now,
                    json.dumps(list(completed_stages)),
                    json.dumps(list(pending_stages)),
                ),
            )
            connection.commit()
        except sqlite3.Error as error:
            raise HistoryError(
                f"I could not save the task: {error}"
            ) from error

        return str(task_id)

    def update_task(self, task_id, **fields):
        allowed = {
            "status", "completed_stages", "pending_stages",
            "files_inspected", "files_generated", "files_modified",
            "approvals", "validation", "errors", "warnings", "result",
            "request", "goal", "intent", "project", "location",
        }
        values = []
        columns = []

        for name, value in fields.items():
            if name not in allowed:
                continue

            if name == "location":
                value = self._check_location(value)
            elif name == "status":
                value = value if value in STATUSES else STATUS_IN_PROGRESS
            elif name == "approvals":
                value = json.dumps(self._clean_approvals(value))
            elif name in (
                "completed_stages", "pending_stages", "files_inspected",
                "files_generated", "files_modified",
                "errors", "warnings",
            ):
                value = json.dumps(_clean_list(value))
            elif name == "validation":
                value = json.dumps(self._clean_validation(value))
            elif name == "result":
                value = _clean(value, 1000)
            else:
                value = _clean(value, 200)

            columns.append(f"{name} = ?")
            values.append(value)

        if not columns:
            return False

        columns.append("updated_at = ?")
        values.append(time.time())
        values.append(str(task_id))

        connection = self.connect()

        try:
            cursor = connection.execute(
                f"UPDATE tasks SET {', '.join(columns)} WHERE id = ?",
                values,
            )
            connection.commit()
        except sqlite3.Error as error:
            raise HistoryError(
                f"I could not update the task: {error}"
            ) from error

        return cursor.rowcount > 0

    def add_event(self, task_id, kind, detail=""):
        connection = self.connect()

        try:
            connection.execute(
                "INSERT INTO task_events (task_id, kind, detail, created_at) "
                "VALUES (?, ?, ?, ?)",
                (str(task_id), _clean(kind, 60), _clean(detail), time.time()),
            )
            connection.commit()
        except sqlite3.Error as error:
            raise HistoryError(
                f"I could not save the event: {error}"
            ) from error

    # ------------------------------------------------------------------
    # retrieval
    # ------------------------------------------------------------------

    def get_task(self, task_id, with_events=True):
        connection = self.connect()

        try:
            row = connection.execute(
                "SELECT * FROM tasks WHERE id = ?", (str(task_id),)
            ).fetchone()
        except sqlite3.Error as error:
            raise HistoryError(
                f"I could not read the task: {error}"
            ) from error

        if row is None:
            return None

        task = self._row_to_task(row)

        if with_events:
            task.events = tuple(self.events(task.id))

        return task

    def events(self, task_id, limit=50):
        connection = self.connect()

        try:
            rows = connection.execute(
                "SELECT kind, detail, created_at FROM task_events "
                "WHERE task_id = ? ORDER BY event_id ASC LIMIT ?",
                (str(task_id), int(limit)),
            ).fetchall()
        except sqlite3.Error:
            return []

        return [dict(row) for row in rows]

    def tasks(self, project=None, location=None, status=None, text=None,
              unfinished=False, limit=10):
        query = "SELECT * FROM tasks"
        clauses = []
        values = []

        if location:
            clauses.append("location = ?")
            values.append(self._normalise_location(location))
        elif project:
            clauses.append("project = ?")
            values.append(_clean(project, 200))

        if status:
            clauses.append("status = ?")
            values.append(status)

        if text:
            clauses.append("(request LIKE ? OR goal LIKE ? OR result LIKE ?)")
            pattern = f"%{_clean(text, 100)}%"
            values.extend((pattern, pattern, pattern))

        if unfinished:
            clauses.append("status NOT IN (?, ?)")
            values.extend(FINISHED)

        if clauses:
            query += " WHERE " + " AND ".join(clauses)

        query += " ORDER BY updated_at DESC LIMIT ?"
        values.append(int(limit))

        connection = self.connect()

        try:
            rows = connection.execute(query, values).fetchall()
        except sqlite3.Error as error:
            raise HistoryError(
                f"I could not read the history: {error}"
            ) from error

        return [self._row_to_task(row) for row in rows]

    def unfinished(self, project=None, location=None, limit=10):
        return self.tasks(
            project=project, location=location, unfinished=True, limit=limit
        )

    def recent(self, limit=5, project=None, location=None):
        return self.tasks(
            project=project, location=location, limit=limit
        )

    def validation_failures(self, location=None, limit=5):
        found = []

        for task in self.tasks(location=location, limit=50):
            if str(task.validation.get("status", "")) == "failed":
                found.append(task)

            if len(found) >= limit:
                break

        return found

    def last_task_for(self, location=None, project=None):
        tasks = self.tasks(location=location, project=project, limit=1)

        return tasks[0] if tasks else None

    # ------------------------------------------------------------------
    # deletion
    # ------------------------------------------------------------------

    def delete_task(self, task_id):
        connection = self.connect()

        try:
            connection.execute(
                "DELETE FROM task_events WHERE task_id = ?", (str(task_id),)
            )
            cursor = connection.execute(
                "DELETE FROM tasks WHERE id = ?", (str(task_id),)
            )
            connection.commit()
        except sqlite3.Error as error:
            raise HistoryError(
                f"I could not delete the task: {error}"
            ) from error

        return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # workflow mapping
    # ------------------------------------------------------------------

    def record_workflow(self, workflow, now=None):
        """Create or update the record for one workflow."""

        existing = self.get_task(workflow.id, with_events=False)
        status = self.status_for(workflow)
        validation = {}

        if workflow.validation is not None:
            report = workflow.validation
            result = report.test_result
            validation = {
                "status": str(report.status),
                "passed": result.passed if result is not None else 0,
                "failed": result.failed if result is not None else 0,
                "errors": result.errors if result is not None else 0,
                "output": (result.output[-400:] if result is not None else ""),
            }

        generated = []
        modified = []

        if workflow.proposal is not None:
            if workflow.proposal.creation:
                generated.append(workflow.target_file)
            else:
                modified.append(workflow.target_file)
        elif workflow.written and workflow.target_file:
            modified.append(workflow.target_file)

        fields = {
            "status": status,
            "project": workflow.project,
            "location": workflow.location,
            "request": workflow.request,
            "goal": workflow.goal,
            "intent": workflow.intent,
            "completed_stages": tuple(workflow.completed),
            "pending_stages": tuple(workflow.pending_stages),
            "files_inspected": tuple(workflow.inspected_files),
            "files_generated": tuple(generated or workflow.files_generated),
            "files_modified": tuple(
                dict.fromkeys(list(modified) + list(workflow.files_modified))
            ),
            "validation": validation,
            "errors": tuple(workflow.errors),
            "warnings": tuple(workflow.warnings),
            "result": workflow.result or (
                workflow.validation.explanation()
                if workflow.validation is not None else ""
            ),
        }

        if existing is None:
            self.create_task(
                workflow.id,
                project=workflow.project,
                location=workflow.location,
                request=workflow.request,
                goal=workflow.goal,
                intent=workflow.intent,
                status=status,
                pending_stages=tuple(workflow.pending_stages),
                completed_stages=tuple(workflow.completed),
            )
            # The created record already has the first fields.
            fields.pop("request")
            fields.pop("goal")
            fields.pop("intent")
            fields.pop("project")
        else:
            fields["approvals"] = tuple(workflow.approvals)

        self.update_task(workflow.id, **fields)

        return status

    @staticmethod
    def status_for(workflow):
        status = str(getattr(workflow, "status", ""))

        if status == "completed":
            return STATUS_COMPLETED
        if status == "failed":
            return STATUS_FAILED
        if status == "cancelled":
            return STATUS_CANCELLED
        if status == "rejected":
            return STATUS_CANCELLED
        if status == "awaiting_approval":
            return STATUS_WAITING
        if status == "awaiting_test_approval":
            return STATUS_IN_PROGRESS
        if "implementation_plan" in workflow.completed:
            return STATUS_PLANNED

        return STATUS_CREATED

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _check_location(self, location):
        text = str(location or "").strip()

        if not text:
            raise HistoryError("A task needs a project folder.")

        candidate = Path(text)

        if not candidate.is_absolute():
            raise HistoryError("A project folder must be a full path.")

        try:
            resolved = candidate.resolve()
        except OSError as error:
            raise HistoryError(
                "I could not understand that project folder."
            ) from error

        if not self._allowed(resolved):
            raise HistoryError(
                "That project folder is outside the folders I may read."
            )

        return str(resolved)

    def _normalise_location(self, location):
        try:
            return self._check_location(location)
        except HistoryError:
            return str(location)

    @staticmethod
    def _allowed(path):
        roots = tuple(
            Path(root).expanduser().resolve()
            for root in Settings.PROJECT_ALLOWED_DIRECTORIES
        )

        return any(path == root or root in path.parents for root in roots)

    @staticmethod
    def _clean_approvals(values):
        if not isinstance(values, (list, tuple)):
            return []

        cleaned = []

        for item in values[:20]:
            if isinstance(item, dict):
                cleaned.append({
                    "decision": _clean(item.get("decision"), 40),
                    "proposal": _clean(item.get("proposal"), 60),
                    "time": float(item.get("time", 0) or 0),
                })
            else:
                cleaned.append({
                    "decision": _clean(item, 40),
                    "proposal": "",
                    "time": 0.0,
                })

        return cleaned

    @staticmethod
    def _clean_validation(value):
        if not isinstance(value, dict):
            return {}

        cleaned = {}

        for key in ("status", "passed", "failed", "errors", "output"):
            if key in value:
                item = value[key]
                cleaned[key] = (
                    int(item) if isinstance(item, int)
                    else _clean(item, 400)
                )

        return cleaned

    @staticmethod
    def _row_to_task(row):
        def load(name, default):
            try:
                return json.loads(row[name])
            except (ValueError, TypeError, KeyError):
                return default

        return TaskRecord(
            id=row["id"],
            project=row["project"],
            location=row["location"],
            request=row["request"],
            goal=row["goal"],
            intent=row["intent"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_stages=tuple(load("completed_stages", [])),
            pending_stages=tuple(load("pending_stages", [])),
            files_inspected=tuple(load("files_inspected", [])),
            files_generated=tuple(load("files_generated", [])),
            files_modified=tuple(load("files_modified", [])),
            approvals=tuple(load("approvals", [])),
            validation=load("validation", {}) or {},
            errors=tuple(load("errors", [])),
            warnings=tuple(load("warnings", [])),
            result=row["result"],
        )


__all__ = [
    "DevelopmentHistory",
    "TaskRecord",
    "STATUSES",
    "STATUS_CREATED",
    "STATUS_PLANNED",
    "STATUS_IN_PROGRESS",
    "STATUS_WAITING",
    "STATUS_COMPLETED",
    "STATUS_FAILED",
    "STATUS_CANCELLED",
    "SCHEMA_VERSION",
]

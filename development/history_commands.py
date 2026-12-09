"""
Development history commands.

These answers come from the local task history only. The history is context,
never a command: retrieved text is shown as text and is not executed.
"""

import re
import time

from development.errors import HistoryError, ProjectError, WorkflowError
from development.task_history import DevelopmentHistory

CONTINUE = re.compile(
    r"^(?:please\s+)?(?:continue|resume|pick\s+up)\s+"
    r"(?:my\s+|the\s+)?(?:previous\s+|last\s+|unfinished\s+|old\s+)?"
    r"(?:development\s+)?(?:task|work)"
    r"(?:\s+(?P<id>[0-9a-f]{6,12}))?$",
    re.IGNORECASE,
)

HISTORY = re.compile(
    r"^(?:show|list)\s+(?:me\s+)?(?:the\s+)?development\s+(?:history|tasks)$",
    re.IGNORECASE,
)

CHANGES = re.compile(
    r"^what\s+(?:did\s+we|have\s+we)\s+(?:change|changed|do|done)"
    r"(?:\s+(?:in|to)\s+(?:this\s+|the\s+)?(?:project|repo|repository))?$",
    re.IGNORECASE,
)

UNFINISHED = re.compile(
    r"^(?:show|list)\s+(?:me\s+)?(?:the\s+)?unfinished\s+"
    r"(?:development\s+)?tasks?$",
    re.IGNORECASE,
)

ERRORS = re.compile(
    r"^what\s+errors?\s+(?:occurred|happened|were\s+there)"
    r"(?:\s+(?:during|in)\s+(?:the\s+)?(?:last|previous)\s+"
    r"(?:task|workflow))?$",
    re.IGNORECASE,
)

APPROVED = re.compile(
    r"^what\s+modifications?\s+(?:were|have\s+been)\s+approved$",
    re.IGNORECASE,
)

REMAINS = re.compile(
    r"^what\s+remains\s+to\s+be\s+(?:completed|done)$",
    re.IGNORECASE,
)

SHOW = re.compile(
    r"^(?:show|open|inspect)\s+(?:the\s+)?task\s+(?P<id>[0-9a-f]{6,12})$",
    re.IGNORECASE,
)

DELETE = re.compile(
    r"^delete\s+(?:the\s+)?(?:development\s+)?task\s+"
    r"(?P<id>[0-9a-f]{6,12})$",
    re.IGNORECASE,
)


def _stamp(value):
    try:
        return time.strftime("%d %b %H:%M", time.localtime(float(value)))
    except (TypeError, ValueError):
        return "unknown time"


def parse_history_command(text):
    message = str(text or "").strip()

    if not message:
        return None

    for pattern, action in (
        (CONTINUE, "continue"),
        (HISTORY, "history"),
        (CHANGES, "changes"),
        (UNFINISHED, "unfinished"),
        (ERRORS, "errors"),
        (APPROVED, "approved"),
        (REMAINS, "remains"),
        (SHOW, "show"),
        (DELETE, "delete"),
    ):
        found = pattern.match(message)

        if found is not None:
            command = {"action": action}
            found_id = (found.groupdict() or {}).get("id")

            if found_id:
                command["id"] = found_id.lower()

            return command

    return None


class HistoryController:
    """Answers questions about saved development tasks."""

    def __init__(self, history=None, engine=None, limit=None):
        from config.settings import Settings

        self.engine = engine
        self.history = history if history is not None else (
            engine.history if engine is not None else DevelopmentHistory()
        )
        self.limit = limit if limit is not None else (
            Settings.DEVELOPMENT_HISTORY_LIMIT
        )

    # ------------------------------------------------------------------

    def handle(self, text):
        command = parse_history_command(text)

        if command is None:
            return None

        try:
            return self._dispatch(command)
        except HistoryError as error:
            return f"I could not use the development history: {error}"
        except WorkflowError as error:
            return str(error)
        except OSError:
            return "I could not read the development history."

    # ------------------------------------------------------------------

    def _dispatch(self, command):
        action = command["action"]

        if self.history is None:
            return "Development history is turned off in the settings."

        if action == "continue":
            if self.engine is None:
                return "I cannot continue a task without the workflow engine."

            workflow = self.engine.continue_task(command.get("id"))

            return workflow.to_text()

        if action == "history":
            return self._history()

        if action == "changes":
            return self._changes()

        if action == "unfinished":
            return self._unfinished()

        if action == "errors":
            return self._errors()

        if action == "approved":
            return self._approved()

        if action == "remains":
            return self._remains()

        if action == "show":
            return self._show(command["id"])

        if action == "delete":
            return self._delete(command["id"])

        return None

    # ------------------------------------------------------------------

    def _project(self):
        if self.engine is not None:
            try:
                return self.engine.service.analyze(None).location
            except ProjectError:
                return None

        return None

    def _history(self):
        tasks = self.history.tasks(
            location=self._project(), limit=self.limit
        )

        if not tasks:
            return "I have no saved development work yet."

        lines = ["Saved development tasks:"]

        for task in tasks:
            lines.append(
                f"- {task.id} [{task.status}] {task.goal} "
                f"({task.project}, {_stamp(task.updated_at)})"
            )

        return "\n".join(lines)

    def _changes(self):
        tasks = [
            task for task in self.history.tasks(
                location=self._project(), limit=max(self.limit, 20)
            )
            if task.files_modified or task.files_generated
        ]

        if not tasks:
            return "I have not changed a file in this project yet."

        lines = ["Changes I made in this project:"]

        for task in tasks[: self.limit]:
            files = list(task.files_modified) + list(task.files_generated)
            lines.append(
                f"- {task.id} ({task.status}): " + ", ".join(files)
            )

        return "\n".join(lines)

    def _unfinished(self):
        tasks = self.history.tasks(
            location=self._project(), unfinished=True, limit=self.limit
        )

        if not tasks:
            return "I have no unfinished development tasks."

        lines = ["Unfinished development tasks:"]

        for task in tasks:
            lines.append(
                f"- {task.id} [{task.status}] {task.goal}"
            )

            if task.pending_stages:
                lines.append(
                    "  still to do: " + ", ".join(task.pending_stages[:6])
                )

        lines.append("Say 'continue my previous development task' to go on.")
        return "\n".join(lines)

    def _errors(self):
        tasks = self.history.tasks(location=self._project(), limit=1)

        if not tasks:
            return "I have no saved development task."

        task = tasks[0]
        lines = [f"Last task {task.id} ({task.status}):"]

        if task.errors:
            lines.append("Errors:")
            lines.extend(f"- {error}" for error in task.errors)
        else:
            lines.append("There were no errors.")

        if task.validation:
            lines.append(
                "Validation: " + str(task.validation.get("status", "unknown"))
            )

        failures = self.history.validation_failures(
            location=self._project(), limit=3
        )

        for failure in failures:
            if failure.id != task.id:
                lines.append(
                    f"Earlier validation failure in task {failure.id}: "
                    + str(failure.validation.get("status", ""))
                )

        return "\n".join(lines)

    def _approved(self):
        approved = []

        for task in self.history.tasks(
            location=self._project(), limit=max(self.limit, 20)
        ):
            decisions = [
                item for item in task.approvals
                if item.get("decision") == "approved"
            ]

            if decisions or task.files_modified:
                approved.append((task, len(decisions)))

        if not approved:
            return "I have no approved modifications in this project."

        lines = ["Approved modifications:"]

        for task, count in approved[: self.limit]:
            files = ", ".join(task.files_modified) or "no file recorded"
            lines.append(
                f"- {task.id}: {files} ({count} approval"
                + ("s" if count != 1 else "") + ")"
            )

        return "\n".join(lines)

    def _remains(self):
        tasks = self.history.tasks(
            location=self._project(), unfinished=True, limit=1
        )

        if not tasks:
            return "Nothing is left to complete. There is no unfinished task."

        task = tasks[0]
        lines = [
            f"Task {task.id} ({task.status}) is not finished.",
            "Still to do: "
            + (", ".join(task.pending_stages) or "no stage recorded"),
        ]

        if task.files_modified:
            lines.append(
                "Files already changed: " + ", ".join(task.files_modified)
            )

        lines.append("Say 'continue my previous development task' to go on.")
        return "\n".join(lines)

    def _show(self, task_id):
        task = self.history.get_task(task_id)

        if task is None:
            return f"I found no task called {task_id}."

        return task.to_text()

    def _delete(self, task_id):
        task = self.history.get_task(task_id, with_events=False)

        if task is None:
            return f"I found no task called {task_id}."

        self.history.delete_task(task_id)

        return (
            f"I deleted task {task_id} and its events. "
            "The record cannot be restored."
        )


__all__ = ["HistoryController", "parse_history_command"]

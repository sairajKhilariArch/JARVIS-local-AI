"""
Natural-language modification commands and the approval flow.

One proposal is held at a time. It is applied only by a clear approval, and
only when the file has not changed since the proposal.
"""

import re

from development.errors import ModificationError, ProjectError
from development.modifier import CodeModifier

PROJECT_SUFFIX = re.compile(
    r"\s+(?:in|for|inside)\s+(?:the\s+)?(?:project|codebase|repo|repository)"
    r"\s+(?:at|in)\s+(?P<path>.+)$",
    re.IGNORECASE,
)

# One file name inside the request. The last match wins.
FILE_SEARCH = re.compile(
    r"[A-Za-z0-9_][A-Za-z0-9_./\\-]*\.[A-Za-z0-9]{1,5}"
    r"(?![A-Za-z0-9_])"
)

MODIFY_VERBS = re.compile(
    r"^(?:please\s+)?(?:add|insert|fix|repair|rename|refactor|improve|"
    r"modify|change|edit|update|implement|remove|delete|create|build)\b",
    re.IGNORECASE,
)

# "create a new file utils.py with ..." is handled first.
NEW_FILE = re.compile(
    r"^(?:please\s+)?(?:create|add|make)\s+(?:a\s+)?(?:new\s+)?file\s+"
    r"(?P<file>[A-Za-z0-9_][A-Za-z0-9_./\\-]*\.[A-Za-z0-9]{1,5})"
    r"(?![A-Za-z0-9_])"
    r"(?:\s+(?:with|that|containing|which)\s+.+)?$",
    re.IGNORECASE,
)

APPLY = re.compile(
    r"^(?:(?:yes|ok|okay)[,\s]+)?(?:please\s+)?"
    r"(?P<confirm>confirm\s+)?(?:apply|approve|accept)"
    r"(?:\s+(?:it|this|that|the\s+"
    r"(?:change|changes|proposal|diff|modification)))?"
    r"(?:\s+(?P<id>[0-9a-f]{6,12}))?"
    r"(?:\s*,?\s*confirm)?(?:\s*,?\s*please)?$",
    re.IGNORECASE,
)

REJECT = re.compile(
    r"^(?:(?:no|nope)[,\s]+)?(?:please\s+)?"
    r"(?:reject|cancel|discard|deny|do\s+not\s+apply|don't\s+apply)"
    r"(?:\s+(?:it|this|that|the\s+"
    r"(?:change|changes|proposal|diff|modification)))?"
    r"(?:\s+(?P<id>[0-9a-f]{6,12}))?(?:\s*,?\s*please)?$",
    re.IGNORECASE,
)

ACTIVE_FILE_TARGET = re.compile(
    r"\b(?:in|into|inside)\s+(?:it|this\s+file|the\s+open\s+file|"
    r"the\s+current\s+file|the\s+active\s+file|the\s+file)\b"
    r"|\b(?:open|active|current)\s+file\b",
    re.IGNORECASE,
)

ACTIVE_EDIT_ACTION = re.compile(
    r"\b(?:write|create|add|make|build|implement|modify|edit|update|"
    r"change|replace|put|insert)\b",
    re.IGNORECASE,
)

REVISE = re.compile(
    r"^(?:please\s+)?(?:revise|request\s+revision|try\s+again|regenerate|"
    r"change\s+the\s+proposal|redo)"
    r"(?:\s*[:\-]\s*(?P<rest>.+))?$",
    re.IGNORECASE,
)

ROLLBACK = re.compile(
    r"^(?:please\s+)?(?:roll\s*back|restore|undo)\s+(?:the\s+)?(?:last\s+)?"
    r"(?:change\s+(?:to|in)\s+)?"
    r"(?P<file>[A-Za-z0-9_][A-Za-z0-9_./\\-]*\.[A-Za-z0-9]{1,5})"
    r"(?:\s+(?:from|using)\s+backup\s+(?P<backup>[0-9-]+-[0-9a-f]{6}))?"
    r"(?:\s*,?\s*(?P<confirm>confirm))?(?:\s*,?\s*please)?$",
    re.IGNORECASE,
)

HISTORY = re.compile(
    r"^(?:show|list|tell\s+me)\s+(?:me\s+)?(?:the\s+)?"
    r"(?:modification|change|edit|code)\s+history"
    r"(?:\s+for\s+(?P<path>.+))?$",
    re.IGNORECASE,
)


def _clean(value):
    return str(value or "").strip().strip("\"'").rstrip(" .!?").strip()


def _project_path(message):
    """Split 'in the project at X' off the end of a request."""

    found = PROJECT_SUFFIX.search(message)

    if found is None:
        return message, None

    return message[: found.start()].strip(), _clean(found.group("path"))


def _file_name(text):
    matches = FILE_SEARCH.findall(text)

    return matches[-1] if matches else ""


def parse_modification_command(text):
    """A modification command, or None for every other sentence."""

    message = str(text or "").strip()

    if not message:
        return None

    found = HISTORY.match(message)

    if found is not None:
        command = {"action": "history"}

        if found.group("path"):
            command["path"] = _clean(found.group("path"))

        return command

    found = ROLLBACK.match(message)

    if found is not None:
        command = {
            "action": "rollback",
            "file": _clean(found.group("file")),
            "confirm": bool(found.group("confirm")),
        }

        if found.group("backup"):
            command["backup"] = found.group("backup")

        return command

    for pattern, action in ((APPLY, "apply"), (REJECT, "reject")):
        found = pattern.match(message)

        if found is not None:
            command = {"action": action}
            groups = found.groupdict()

            if groups.get("id"):
                command["id"] = groups["id"].lower()

            if groups.get("confirm"):
                command["confirm"] = True

            return command

    found = REVISE.match(message)

    if found is not None:
        command = {"action": "revise"}

        if found.group("rest"):
            command["instruction"] = _clean(found.group("rest"))
            command["path"] = None

        return command

    instruction, path = _project_path(message)

    found = NEW_FILE.match(instruction)

    if found is not None:
        return {
            "action": "propose",
            "instruction": instruction,
            "file": _clean(found.group("file")),
            "path": path,
        }

    file_name = _file_name(instruction)

    if file_name and MODIFY_VERBS.match(instruction):
        return {
            "action": "propose",
            "instruction": instruction,
            "file": file_name,
            "path": path,
        }

    return None


# Code Studio Ask JARVIS sends its questions with this marker. They are
# questions about the open file, never edit commands, so file content
# words must not trigger the external-editor flow.
CODE_STUDIO_MARKER = "[Code Studio]"


def is_code_studio_question(text):
    """True for an Ask JARVIS question from inside Code Studio."""

    return str(text or "").lstrip().startswith(CODE_STUDIO_MARKER)


def looks_like_active_file_edit(text):
    """True for 'write a Snake game in the file open in VS Code'."""

    message = str(text or "").strip()

    if is_code_studio_question(message):
        return False

    return bool(ACTIVE_EDIT_ACTION.search(message)) and bool(
        ACTIVE_FILE_TARGET.search(message)
    )


class ModificationController:
    """Holds one proposal and applies it only after a clear approval."""

    def __init__(self, llm=None, modifier=None, active_editor=None):
        self.modifier = (
            modifier if modifier is not None else CodeModifier(llm=llm)
        )
        self._active_editor = active_editor
        self.pending = None
        self.last_file = None

    @property
    def active_editor(self):
        if self._active_editor is None:
            from development.active_editor import ActiveEditor

            self._active_editor = ActiveEditor()

        return self._active_editor

    # ------------------------------------------------------------------

    def handle(self, text):
        # A Code Studio Ask JARVIS question goes to the model. It is not
        # a file-edit command, whatever words the file content holds.
        if is_code_studio_question(text):
            return None

        # A request to create a new file in a named folder belongs to the
        # file tools, not to the code modifier (which edits existing files).
        from computer_control.control_commands import _looks_like_file_write

        if _looks_like_file_write(text):
            return None

        command = parse_modification_command(text)

        if command is None:
            # No file name was given. A request about the file that is open
            # in the editor uses the real window title to find that file.
            if not looks_like_active_file_edit(text):
                return None

            command = {"action": "active", "instruction": str(text)}

        try:
            return self._dispatch(command)
        except ProjectError as error:
            return str(error)
        except OSError:
            return "I could not change that file: permission denied."

    # ------------------------------------------------------------------

    def _dispatch(self, command):
        action = command["action"]

        if action == "propose":
            return self._propose(
                command["instruction"], command.get("path"),
                command.get("file"),
            )

        if action == "active":
            return self._active_propose(command["instruction"])

        if action == "apply":
            return self._apply(command)

        if action == "reject":
            return self._reject(command)

        if action == "revise":
            return self._revise(command)

        if action == "rollback":
            result = self.modifier.rollback(
                file_name=command["file"],
                backup_id=command.get("backup"),
                allow_critical=bool(command.get("confirm")),
            )

            return result.to_text()

        if action == "history":
            return self.modifier.history_text(command.get("path"))

        return None

    def _active_propose(self, instruction):
        """Propose a change to the file open in the front editor."""

        from development.active_editor import ActiveEditorError

        try:
            active = self.active_editor.find()
        except ActiveEditorError as error:
            return str(error)

        text = (
            f"I found {active.relative_path} open in VS Code. "
        )

        proposal = self._propose(
            instruction,
            str(active.project_root),
            active.relative_path,
        )

        if self.pending is None:
            return proposal

        return (
            text
            + proposal
            + "\n\nNothing was saved yet. Say 'apply' to save the change and "
            "keep a backup of the old file."
        )

    def _propose(self, instruction, path, file_name):
        dropped = self.pending

        proposal = self.modifier.propose(
            instruction, project_path=path, file_name=file_name
        )

        self.pending = proposal
        self.last_file = proposal.relative_path

        text = proposal.to_text()

        if dropped is not None and dropped.id != proposal.id:
            text = (
                f"I replaced proposal {dropped.id} with this one. "
                "Nothing was written for the old proposal.\n\n" + text
            )

        return text

    def _apply(self, command):
        if self.pending is None:
            return (
                "There is no change waiting for approval. Ask me for a "
                "change first, for example: 'add a function that splits a "
                "list in helper.py'."
            )

        wanted = command.get("id")

        if wanted and wanted != self.pending.id:
            raise ModificationError(
                f"Proposal {wanted} is not the proposal that is waiting. "
                f"The waiting proposal is {self.pending.id}, so I did not "
                "change anything."
            )

        result = self.modifier.apply(
            self.pending, allow_critical=bool(command.get("confirm"))
        )

        self.pending = None

        return (
            result.to_text()
            + f" You can undo it with 'rollback {result.relative_path}'."
        )

    def _reject(self, command):
        if self.pending is None:
            return "There is no change waiting for approval."

        wanted = command.get("id")

        if wanted and wanted != self.pending.id:
            raise ModificationError(
                f"Proposal {wanted} is not the waiting proposal "
                f"({self.pending.id}). I discarded nothing."
            )

        proposal_id = self.pending.id
        self.pending = None

        return f"I discarded proposal {proposal_id}. No file was changed."

    def _revise(self, command):
        if self.pending is None:
            return (
                "There is no proposal to revise. Ask me for a change first."
            )

        old = self.pending
        self.pending = None

        instruction = command.get("instruction")

        if not instruction:
            return (
                f"I discarded proposal {old.id}. Tell me the change you "
                "want instead."
            )

        return (
            f"I discarded proposal {old.id}. Here is the new one.\n\n"
            + self._propose(instruction, old.location, old.relative_path)
        )


__all__ = [
    "ModificationController",
    "parse_modification_command",
]

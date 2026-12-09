"""
Natural-language clipboard commands.

Parsing, confirmation and replies only. The clipboard itself is handled by
computer_control.clipboard, and saving goes through FileManager so files
stay inside the allowed folders.

Clipboard text is data: it is never executed and never sent to the LLM.
"""

import re
from datetime import datetime
from pathlib import Path

from computer_control.clipboard import (
    TEXT,
    UNSUPPORTED,
    ClipboardError,
    ClipboardManager,
)
from computer_control.file_commands import AFFIRMATIVE, NEGATIVE
from computer_control.files import FileAccessError, FileManager
from config.settings import Settings


COPY_TO_CLIPBOARD = re.compile(
    r"^(?:copy|put|place)\s+(?P<text>.+?)\s+(?:to|on|onto|in|into)\s+"
    r"(?:my\s+|the\s+)?clipboard\s*[.!?]*$",
    re.IGNORECASE,
)

SET_CLIPBOARD = re.compile(
    r"^set\s+(?:my\s+|the\s+)?clipboard\s+to\s+(?P<text>.+?)\s*[.!?]*$",
    re.IGNORECASE,
)

READ_COMMANDS = (
    re.compile(
        r"^(?:read|show|display|check)\s+(?:me\s+)?(?:my\s+|the\s+)?clipboard"
        r"(?:\s+(?:text|contents?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^what(?:'s|\s+is)\s+(?:on|in)\s+(?:my\s+|the\s+)?clipboard\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:my|the)\s+clipboard(?:\s+(?:text|contents?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^tell\s+me\s+what(?:'s|\s+is)\s+(?:on|in)\s+"
        r"(?:my\s+|the\s+)?clipboard\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^clipboard(?:\s+(?:text|contents?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

CLEAR_COMMANDS = (
    re.compile(
        r"^(?:clear|empty|wipe|erase)\s+(?:my\s+|the\s+)?clipboard"
        r"(?:\s+(?:text|contents?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

COPY_WITHOUT_TEXT = re.compile(
    r"^(?:copy|put|place)\s+(?:it\s+|that\s+|something\s+)?"
    r"(?:to|on|onto|in|into)\s+(?:my\s+|the\s+)?clipboard\s*[.!?]*$",
    re.IGNORECASE,
)

SAVE_COMMAND = re.compile(
    r"^save\s+(?:my\s+|the\s+)?clipboard(?:\s+(?:text|contents?))?"
    r"(?:\s+(?P<connector>to|in|into|as|under)\s+(?P<target>.+?))?"
    r"\s*[.!?]*$",
    re.IGNORECASE,
)


def _clean(text):
    return str(text).strip().strip(" .!?\"'")


def _looks_like_filename(name):

    suffix = Path(str(name)).suffix
    return bool(suffix) and 2 <= len(suffix) <= 6


def parse_clipboard_command(text):
    """A clipboard command description, or None for every other sentence."""

    message = str(text or "").strip()

    if not message:
        return None

    for pattern in READ_COMMANDS:
        if pattern.match(message):
            return {"action": "read"}

    for pattern in CLEAR_COMMANDS:
        if pattern.match(message):
            return {"action": "clear"}

    if COPY_WITHOUT_TEXT.match(message):
        return {"action": "copy_missing"}

    match = COPY_TO_CLIPBOARD.match(message)

    if match is not None:
        copied = _clean(match.group("text"))

        if copied:
            return {"action": "copy", "text": copied}

        return {"action": "copy_missing"}

    match = SET_CLIPBOARD.match(message)

    if match is not None:
        copied = _clean(match.group("text"))

        if copied:
            return {"action": "copy", "text": copied}

        return {"action": "copy_missing"}

    match = SAVE_COMMAND.match(message)

    if match is not None:
        connector = match.group("connector")

        return {
            "action": "save",
            "connector": connector.lower() if connector else None,
            "target": _clean(match.group("target") or ""),
        }

    return None


class ClipboardController:

    def __init__(self, clipboard=None, files=None):

        self.clipboard = (
            clipboard if clipboard is not None else ClipboardManager()
        )

        self._files = files
        self.pending = None

    @property
    def files(self):
        """The file manager used to save clipboard text (created on demand)."""

        if self._files is None:
            self._files = FileManager()

        return self._files

    # ------------------------------------------------------------------

    def handle(self, text):
        """Reply to a clipboard command, or None for every other sentence."""

        message = str(text or "").strip()

        if not message:
            return None

        if self.pending is not None:
            reply = self._confirmation_reply(message)

            if reply is not None:
                return reply

        command = parse_clipboard_command(message)

        if command is None:
            return None

        try:
            return self._dispatch(command)
        except (ClipboardError, FileAccessError) as error:
            return str(error)
        except OSError:
            return "I could not use the clipboard: permission denied."

    # ------------------------------------------------------------------

    def _dispatch(self, command):

        action = command["action"]

        if action == "read":
            return self._read_reply()

        if action == "copy":
            return self._copy(command["text"])

        if action == "clear":
            return self._ask_clear()

        if action == "save":
            return self._save(
                command.get("target"), command.get("connector")
            )

        if action == "copy_missing":
            return "What should I copy? Say: copy hello to my clipboard."

        return None

    # ------------------------------------------------------------------

    def _read_reply(self):

        kind, text = self.clipboard.read()

        if kind == UNSUPPORTED:
            return (
                "Your clipboard holds a picture or files, not text, "
                "so I cannot read it."
            )

        if kind != TEXT or not text.strip():
            return "Your clipboard is empty."

        preview, shortened = self.clipboard.preview(text)
        note = " (shortened)" if shortened else ""

        return f"Your clipboard contains{note}: {preview}"

    def _copy(self, text):

        cleaned = str(text or "").strip()

        if not cleaned:
            return "What should I copy? Say: copy hello to my clipboard."

        count = self.clipboard.write(cleaned)

        return f"Copied {count} characters to your clipboard."

    def _ask_clear(self):

        self.pending = {"action": "clear"}

        return "Clear your clipboard? Say yes to confirm."

    def _save(self, target, connector=None):

        kind, text = self.clipboard.read()

        if kind == UNSUPPORTED:
            return (
                "Your clipboard holds a picture or files, not text, "
                "so there is nothing to save."
            )

        if kind != TEXT or not text.strip():
            return "Your clipboard is empty, so there is nothing to save."

        path = self._save_path(target, connector)
        saved = self.files.save_text(path, text)

        return f"Saved your clipboard to {saved.name} in {saved.parent.name}."

    # ------------------------------------------------------------------

    def _save_path(self, target, connector=None):
        """'notes.txt in Downloads' -> an allowed path inside Downloads."""

        spec = str(target or "").strip()
        folder_name = None
        filename = None

        # "save my clipboard as notes.txt" names the file directly.
        if connector == "as" and spec:
            filename = spec
            spec = ""

        match = re.search(
            r"\s+(?:as|named|called)\s+(.+?)\s*$", spec, re.IGNORECASE
        )

        if match is not None:
            filename = match.group(1)
            spec = spec[: match.start()]

        match = re.search(
            r"\s+(?:in|inside|under|to|into)\s+(?:my\s+|the\s+)?(.+?)\s*$",
            spec,
            re.IGNORECASE,
        )

        if match is not None:
            folder_name = match.group(1)
            spec = spec[: match.start()]

        leftover = _clean(spec)

        # A full path is checked against the allowed folders like any file.
        if leftover and any(separator in leftover for separator in ("/", "\\")):
            candidate = Path(leftover).expanduser()

            if not candidate.is_absolute():
                candidate = self.files.default_folder / candidate

            return self.files.ensure_allowed(candidate)

        if leftover:
            if filename is None and _looks_like_filename(leftover):
                filename = leftover
            elif folder_name is None:
                folder_name = leftover

        folder = None

        if folder_name is not None:
            try:
                folder = self.files.folder_by_name(folder_name)
            except FileAccessError:
                # "save my clipboard to notes.txt" names a file, not a folder.
                if filename is None and _looks_like_filename(folder_name):
                    filename = folder_name
                else:
                    raise

        if folder is None:
            folder = self.files.default_folder

        if filename:
            cleaned = _clean(filename)

            if any(separator in cleaned for separator in ("/", "\\")):
                raise FileAccessError("Please give just a file name, not a path.")

            if not _looks_like_filename(cleaned):
                cleaned += ".txt"

            filename = cleaned
        else:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            filename = f"{Settings.CLIPBOARD_SAVE_FILENAME}-{stamp}.txt"

        return folder / filename

    # ------------------------------------------------------------------

    def _confirmation_reply(self, message):

        normalized = " ".join(
            "".join(
                character if character.isalnum() else " "
                for character in message.lower()
            ).split()
        )

        command = self.pending
        self.pending = None

        if normalized in AFFIRMATIVE:
            return self._execute(command)

        if normalized in NEGATIVE:
            return "Okay, I cancelled that."

        return None

    def _execute(self, command):

        if command["action"] == "clear":

            try:
                self.clipboard.clear()
            except ClipboardError as error:
                return str(error)

            return "Cleared your clipboard."

        return "Nothing to do."

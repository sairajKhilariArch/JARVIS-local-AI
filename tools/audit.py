"""
Tool call log.

Every call and every error is recorded: the tool name, the status, the
error code, a short form of the arguments, the reply and the duration.

Arguments are cleaned before they are kept. A value whose name looks like a
secret is replaced, and long text is cut. A tool result is never written to
the log, because it may hold private screen text or file content.
"""

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from config.settings import Settings


SECRET_NAMES = re.compile(
    r"(pass(word|phrase)?|secret|token|api[_-]?key|access[_-]?key|"
    r"private[_-]?key|auth|credential|cookie|session[_-]?id)",
    re.IGNORECASE,
)

SECRET_VALUES = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|"
    r"AKIA[0-9A-Z]{12,}|-----BEGIN [A-Z ]+-----)",
)

REMOVED = "[removed]"
MAX_VALUE_CHARS = 120


@dataclass(frozen=True)
class ToolRecord:
    time: float
    tool: str
    status: str
    code: str = ""
    arguments: dict = field(default_factory=dict)
    message: str = ""
    duration: float = 0.0


def clean_text(value, limit=MAX_VALUE_CHARS):
    """A short, secret-free form of one value."""

    text = str(value if value is not None else "")

    if SECRET_VALUES.search(text):
        return REMOVED

    text = " ".join(text.split())

    if len(text) > limit:
        text = text[:limit].rstrip() + "..."

    return text


def clean_arguments(arguments):
    """A short, secret-free form of a tool argument object."""

    if not isinstance(arguments, dict):
        return {}

    cleaned = {}

    for name, value in list(arguments.items())[:20]:
        if SECRET_NAMES.search(str(name)):
            cleaned[str(name)] = REMOVED
            continue

        if isinstance(value, (int, float, bool)) and not isinstance(
            value, str
        ):
            cleaned[str(name)] = value
        elif isinstance(value, str):
            cleaned[str(name)] = clean_text(value)
        elif isinstance(value, (list, tuple)):
            cleaned[str(name)] = [
                clean_text(item, 40) for item in value[:10]
            ]
        elif value is None:
            cleaned[str(name)] = None
        else:
            cleaned[str(name)] = "[object]"

    return cleaned


class ToolAuditLog:
    """A small in-memory log, with an optional JSONL file."""

    def __init__(self, limit=None, path=None):

        self.limit = (
            int(limit)
            if limit is not None
            else int(Settings.TOOL_AUDIT_LIMIT)
        )
        self.path = Path(path) if path else None
        self.records = []

    # ------------------------------------------------------------------

    def record(
        self,
        tool,
        status,
        code="",
        arguments=None,
        message="",
        duration=0.0,
    ):
        entry = ToolRecord(
            time=time.time(),
            tool=clean_text(tool, 60),
            status=clean_text(status, 30),
            code=clean_text(code, 40),
            arguments=clean_arguments(arguments),
            message=clean_text(message, 200),
            duration=round(float(duration), 4),
        )

        self.records.append(entry)

        if len(self.records) > self.limit:
            del self.records[: len(self.records) - self.limit]

        self._write(entry)

        return entry

    def _write(self, entry):
        if self.path is None:
            return

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)

            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            "time": entry.time,
                            "tool": entry.tool,
                            "status": entry.status,
                            "code": entry.code,
                            "arguments": entry.arguments,
                            "message": entry.message,
                            "duration": entry.duration,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except OSError:
            # A log problem must never stop a tool.
            pass

    # ------------------------------------------------------------------

    def entries(self):
        return tuple(self.records)

    def last(self):
        return self.records[-1] if self.records else None

    def by_status(self, status):
        return tuple(
            record for record in self.records if record.status == status
        )

    def clear(self):
        self.records.clear()

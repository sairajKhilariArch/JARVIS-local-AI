"""
Persistent conversations for the desktop application.

One JSON file holds every conversation. Text and voice messages are written
to the same conversation, so there is one history only.
"""

import json
import threading
import time
import uuid
from pathlib import Path

from config.settings import PROJECT_ROOT


DEFAULT_PATH = PROJECT_ROOT / "memory" / "conversations.json"

MAX_TITLE_CHARS = 46


def _now():
    return time.time()


def title_from_text(text):
    """A short title from the first user message."""

    cleaned = " ".join(str(text or "").split())

    if not cleaned:
        return "New conversation"

    if len(cleaned) > MAX_TITLE_CHARS:
        return cleaned[: MAX_TITLE_CHARS - 1].rstrip() + "…"

    return cleaned


def new_conversation(title="New conversation"):
    stamp = _now()

    return {
        "id": uuid.uuid4().hex,
        "title": title,
        "created": stamp,
        "updated": stamp,
        "pinned": False,
        "messages": [],
    }


class ConversationStore:
    """Conversations on disk, with simple search and editing."""

    def __init__(self, path=None):

        self.path = Path(path) if path is not None else DEFAULT_PATH
        self._lock = threading.RLock()
        self.conversations = []
        self._load()

    # ------------------------------------------------------------------

    def _load(self):

        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}

        rows = data.get("conversations") if isinstance(data, dict) else None

        if not isinstance(rows, list):
            rows = []

        self.conversations = [
            row for row in rows
            if isinstance(row, dict)
            and isinstance(row.get("messages"), list)
            and row.get("id")
        ]

        for row in self.conversations:
            row.setdefault("title", "New conversation")
            row.setdefault("created", _now())
            row.setdefault("updated", row["created"])
            row["pinned"] = bool(row.get("pinned"))

    def save(self):
        """Write all conversations. A failure never breaks the interface."""

        with self._lock:
            payload = {"version": 1, "conversations": self.conversations}

            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                temp = self.path.with_suffix(".tmp")
                temp.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                temp.replace(self.path)
            except OSError:
                pass

    # ------------------------------------------------------------------

    def _ordered(self, rows):
        """Pinned conversations first, then the most recently changed."""

        return sorted(
            rows,
            key=lambda row: (
                0 if row.get("pinned") else 1,
                -float(row.get("updated", 0) or 0),
            ),
        )

    def all(self):
        with self._lock:
            return self._ordered(self.conversations)

    def search(self, query):
        wanted = " ".join(str(query or "").lower().split())

        if not wanted:
            return self.all()

        with self._lock:
            matches = []

            for row in self.conversations:
                title = str(row.get("title", "")).lower()
                text = " ".join(
                    str(message.get("text", ""))
                    for message in row.get("messages", [])
                ).lower()

                if wanted in title or wanted in text:
                    matches.append(row)

            return self._ordered(matches)

    def get(self, conversation_id):
        with self._lock:
            for row in self.conversations:
                if row["id"] == conversation_id:
                    return row

        return None

    def new(self, title="New conversation"):
        row = new_conversation(title)

        with self._lock:
            self.conversations.append(row)
            self.save()

        return row

    def rename(self, conversation_id, title):
        cleaned = " ".join(str(title or "").split())

        if not cleaned:
            return False

        with self._lock:
            row = self.get(conversation_id)

            if row is None:
                return False

            row["title"] = cleaned[:80]
            row["updated"] = _now()
            self.save()

        return True

    def set_pinned(self, conversation_id, pinned):
        """Pin or unpin a conversation without changing its date."""

        with self._lock:
            row = self.get(conversation_id)

            if row is None:
                return False

            row["pinned"] = bool(pinned)
            self.save()

        return True

    def delete(self, conversation_id):
        with self._lock:
            before = len(self.conversations)
            self.conversations = [
                row for row in self.conversations
                if row["id"] != conversation_id
            ]
            removed = len(self.conversations) != before

            if removed:
                self.save()

        return removed

    def clear(self, conversation_id):
        with self._lock:
            row = self.get(conversation_id)

            if row is None:
                return False

            row["messages"] = []
            row["updated"] = _now()
            self.save()

        return True

    # ------------------------------------------------------------------

    def append(self, conversation_id, role, text, source="text", extra=None):
        """Add one message and update the title after the first question."""

        message = {
            "role": str(role),
            "text": str(text if text is not None else ""),
            "time": _now(),
            "source": source,
        }

        if isinstance(extra, dict):
            message.update(extra)

        with self._lock:
            row = self.get(conversation_id)

            if row is None:
                return None

            row["messages"].append(message)
            row["updated"] = _now()

            if (
                role == "user"
                and row.get("title") in ("", "New conversation")
            ):
                row["title"] = title_from_text(message["text"])

            self.save()

        return message

    def append_tool(self, conversation_id, tool, status, message="",
                    duration=0.0):
        return self.append(
            conversation_id,
            "tool",
            json.dumps(
                {
                    "tool": tool,
                    "status": status,
                    "message": message,
                    "duration": round(float(duration or 0), 3),
                },
                ensure_ascii=False,
            ),
            source="tool",
        )

    def remove_last_user(self, conversation_id):
        with self._lock:
            row = self.get(conversation_id)

            if row is None:
                return False

            for index in range(len(row["messages"]) - 1, -1, -1):
                if row["messages"][index].get("role") == "user":
                    del row["messages"][index]
                    self.save()
                    return True

        return False

    def delete_message(self, conversation_id, index):
        """Remove one stored message by its position."""

        with self._lock:
            row = self.get(conversation_id)

            if row is None:
                return False

            messages = row["messages"]

            if not isinstance(index, int) or not (0 <= index < len(messages)):
                return False

            del messages[index]
            row["updated"] = _now()
            self.save()

        return True

    def truncate_messages(self, conversation_id, index):
        """Keep messages before index; remove index and all later ones."""

        with self._lock:
            row = self.get(conversation_id)

            if row is None:
                return False

            messages = row["messages"]

            if not isinstance(index, int) or not (0 <= index < len(messages)):
                return False

            del messages[index:]
            row["updated"] = _now()
            self.save()

        return True

    def edit_message(self, conversation_id, index, text):
        """Change the text of one user message."""

        cleaned = " ".join(str(text or "").split())

        if not cleaned:
            return False

        with self._lock:
            row = self.get(conversation_id)

            if row is None:
                return False

            messages = row["messages"]

            if not isinstance(index, int) or not (0 <= index < len(messages)):
                return False

            message = messages[index]

            if message.get("role") != "user":
                return False

            message["text"] = cleaned
            message["edited"] = True
            row["updated"] = _now()
            self.save()

        return True

    def set_feedback(self, conversation_id, index, value):
        """Store 'up', 'down' or None as feedback on an assistant reply."""

        if value not in ("up", "down", None):
            return False

        with self._lock:
            row = self.get(conversation_id)

            if row is None:
                return False

            messages = row["messages"]

            if not isinstance(index, int) or not (0 <= index < len(messages)):
                return False

            message = messages[index]

            if message.get("role") != "assistant":
                return False

            if value is None:
                message.pop("feedback", None)
            else:
                message["feedback"] = value

            self.save()

        return True

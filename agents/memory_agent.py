"""Persistent, agent-curated memory for JARVIS.

Ported from Hermes Agent's memory system: two small text files,
``MEMORY.md`` (facts about the environment and projects) and
``USER.md`` (facts about the user), each with a size limit. The agent
adds, lists, searches and removes entries. Nothing is uploaded.

    agent = MemoryAgent()
    agent.remember("User prefers dark theme and short answers.")
    print(agent.recall("theme"))
"""

import os
import re
from pathlib import Path

from agents.base import Agent
from config.settings import Settings

MEMORY_LIMIT = 2200
USER_LIMIT = 1375


class MemoryAgent(Agent):
    """Curate small persistent memory files."""

    name = "memory"
    description = (
        "Remembers facts about the user and the environment in two small "
        "files (MEMORY.md, USER.md) and recalls them later."
    )

    def __init__(self, manager=None, memory_dir=None, memory_limit=None,
                 user_limit=None, on_complete=None):
        self.manager = manager
        if memory_dir is None:
            memory_dir = getattr(Settings, "MEMORY_DIR", None)
        if memory_dir is None:
            try:
                memory_dir = Path(__file__).resolve().parents[1] / "memory"
            except Exception:
                memory_dir = Path("memory")
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.memory_path = self.memory_dir / "MEMORY.md"
        self.user_path = self.memory_dir / "USER.md"
        self.memory_limit = int(memory_limit or MEMORY_LIMIT)
        self.user_limit = int(user_limit or USER_LIMIT)
        self.on_complete = on_complete
        self._running = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        self._running = True

    def stop(self):
        self._running = False

    @property
    def running(self):
        return self._running

    # ------------------------------------------------------------------
    # file helpers
    # ------------------------------------------------------------------

    def _path_for(self, kind):
        kind = str(kind or "memory").lower()
        if kind in ("user", "profile", "me"):
            return self.user_path, self.user_limit
        return self.memory_path, self.memory_limit

    def _read(self, path):
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""
        except OSError:
            return ""

    def _write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def _entries(self, path):
        text = self._read(path)
        # Entries are separated by blank lines.
        parts = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        return parts

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def remember(self, fact, kind="memory"):
        fact = " ".join(str(fact or "").split())
        if not fact:
            return "Nothing to remember."
        path, limit = self._path_for(kind)
        entries = self._entries(path)
        # Dedup: skip if an identical or near-identical entry exists.
        for existing in entries:
            if existing.lower() == fact.lower():
                return f"I already remember that: {existing}"
        entries.append(fact)
        new_text = "\n\n".join(entries) + "\n"
        if len(new_text) > limit:
            # Drop oldest until it fits.
            while entries and len("\n\n".join(entries) + "\n") > limit:
                entries.pop(0)
            if not entries:
                return (
                    f"That fact is too long to fit in {path.name} "
                    f"(limit {limit} chars)."
                )
            new_text = "\n\n".join(entries) + "\n"
        self._write(path, new_text)
        return f"Remembered in {path.name}: {fact}"

    def recall(self, query=None, kind=None):
        if kind:
            paths = [self._path_for(kind)[0]]
        else:
            paths = [self.memory_path, self.user_path]
        query = str(query or "").strip().lower()
        results = []
        for path in paths:
            for entry in self._entries(path):
                if not query or query in entry.lower():
                    results.append((path.name, entry))
        if not results:
            if query:
                return f"I do not remember anything matching '{query}'."
            return "Memory is empty."
        lines = []
        for name, entry in results:
            lines.append(f"[{name}] {entry}")
        return "\n".join(lines)

    def forget(self, fact, kind=None):
        fact = str(fact or "").strip().lower()
        if not fact:
            return "What should I forget?"
        paths = [self._path_for(kind)[0]] if kind else [self.memory_path, self.user_path]
        removed = 0
        for path in paths:
            entries = self._entries(path)
            kept = [e for e in entries if fact not in e.lower()]
            if len(kept) != len(entries):
                removed += len(entries) - len(kept)
                self._write(path, "\n\n".join(kept) + ("\n" if kept else ""))
        if removed == 0:
            return f"I do not remember anything matching '{fact}'."
        return f"Forgot {removed} entr{'y' if removed == 1 else 'ies'}."

    def list_all(self, kind=None):
        return self.recall(query=None, kind=kind)

    def clear(self, kind=None):
        if kind:
            path, _ = self._path_for(kind)
            self._write(path, "")
            return f"Cleared {path.name}."
        self._write(self.memory_path, "")
        self._write(self.user_path, "")
        return "Cleared all memory."

    def handle(self, text):
        """Reply to a memory request, or None for other sentences."""
        message = str(text or "").strip()
        if not message:
            return None
        lowered = message.lower()
        # remember
        m = re.search(
            r"\b(?:remember|note|save|store)\b(?:\s+that)?\s+(?P<fact>.+)$",
            message, re.IGNORECASE,
        )
        if m and any(w in lowered for w in ("remember", "note that", "save that", "store that")):
            fact = m.group("fact").strip(" .!?")
            # detect kind
            kind = "memory"
            if any(w in lowered for w in ("about me", "i am", "i prefer", "my name", "i like")):
                kind = "user"
            return self.remember(fact, kind=kind)
        # forget
        m = re.search(r"\b(?:forget|delete|remove)\b\s+(?P<fact>.+)$", message, re.IGNORECASE)
        if m and "forget" in lowered:
            return self.forget(m.group("fact").strip(" .!?"))
        # recall / what do you know
        if any(w in lowered for w in ("what do you remember", "what do you know",
                                      "recall", "list memory", "show memory",
                                      "what have you learned")):
            # optional query
            query = None
            m = re.search(r"(?:about|for)\s+(?P<q>.+)$", message, re.IGNORECASE)
            if m:
                query = m.group("q").strip(" .!?")
            return self.recall(query=query)
        # clear
        if "clear memory" in lowered or "forget everything" in lowered:
            return self.clear()
        return None

    # Backwards/alternate names.
    add = remember
    store = remember
    get = recall
    search = recall
    delete = forget
    remove = forget


MemoryAgent2 = MemoryAgent
PersistentMemoryAgent = MemoryAgent
HermesMemoryAgent = MemoryAgent
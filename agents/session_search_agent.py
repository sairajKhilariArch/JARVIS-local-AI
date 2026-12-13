"""Search past conversations and return matching snippets.

Ported from Hermes Agent's ``session_search`` tool. It reads the
persistent conversation store (memory/conversations.json) and returns
conversations and message snippets that match a query.

    agent = SessionSearchAgent()
    print(agent.search("python"))
"""

import re
from pathlib import Path

from agents.base import Agent
from app.ui.store import ConversationStore, DEFAULT_PATH
from config.settings import Settings


class SessionSearchAgent(Agent):
    """Search past conversations by keyword."""

    name = "session_search"
    description = (
        "Searches past JARVIS conversations for a keyword and returns "
        "matching titles and message snippets."
    )

    def __init__(self, manager=None, store=None, store_path=None,
                 on_complete=None, max_results=None, snippet_chars=None):
        self.manager = manager
        if store is not None:
            self.store = store
        else:
            path = store_path
            if path is None:
                path = getattr(Settings, "CONVERSATION_STORE_PATH", None)
            if path is None:
                path = DEFAULT_PATH
            self.store = ConversationStore(path=path)
        self.on_complete = on_complete
        self.max_results = int(max_results or 10)
        self.snippet_chars = int(snippet_chars or 160)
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
    # public API
    # ------------------------------------------------------------------

    def search(self, query, limit=None):
        return self.find(query, limit=limit)

    def find(self, query, limit=None):
        query = " ".join(str(query or "").split())
        if not query:
            return "What should I search for?"
        limit = int(limit or self.max_results)
        rows = self.store.search(query)
        if not rows:
            return f"No conversations match '{query}'."
        lines = [f"Found {len(rows)} conversation(s) matching '{query}':"]
        shown = 0
        for row in rows:
            if shown >= limit:
                break
            title = row.get("title") or "Untitled"
            snippets = self._snippets(row, query)
            lines.append(f"\n[{title}]")
            if snippets:
                for snippet in snippets[:3]:
                    lines.append(f"  - {snippet}")
            else:
                lines.append("  (matched in title)")
            shown += 1
        if len(rows) > shown:
            lines.append(f"\n... and {len(rows) - shown} more.")
        return "\n".join(lines)

    def recent(self, limit=None):
        limit = int(limit or self.max_results)
        rows = self.store.all()[:limit]
        if not rows:
            return "No conversations yet."
        lines = ["Recent conversations:"]
        for row in rows:
            title = row.get("title") or "Untitled"
            count = len(row.get("messages", []))
            lines.append(f"- {title} ({count} messages)")
        return "\n".join(lines)

    def handle(self, text):
        """Reply to a history-search request, or None for other sentences."""
        message = str(text or "").strip()
        if not message:
            return None
        lowered = message.lower()
        triggers = (
            "search history", "search conversations", "search chats",
            "find in history", "find in past", "past conversations",
            "past chats", "what did we talk", "recall conversation",
            "previous conversation", "earlier conversation",
        )
        if not any(t in lowered for t in triggers):
            return None
        # Extract query after common markers.
        query = None
        for marker in ("for ", "about ", "containing ", ":"):
            idx = lowered.find(marker)
            if idx != -1:
                candidate = message[idx + len(marker):].strip(" .!?")
                if candidate and candidate.lower() != message.lower():
                    query = candidate
                    break
        if not query:
            # Use the whole message minus trigger words.
            query = message
            for t in triggers:
                query = re.sub(re.escape(t), " ", query, flags=re.IGNORECASE)
            query = " ".join(query.split()).strip(" .!?")
        if not query:
            return self.recent()
        return self.find(query)

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def _snippets(self, row, query):
        q = query.lower()
        out = []
        for msg in row.get("messages", []):
            txt = str(msg.get("text", ""))
            low = txt.lower()
            idx = low.find(q)
            if idx == -1:
                continue
            start = max(0, idx - 40)
            end = min(len(txt), idx + len(query) + 80)
            snippet = txt[start:end].replace("\n", " ").strip()
            if start > 0:
                snippet = "..." + snippet
            if end < len(txt):
                snippet = snippet + "..."
            out.append(snippet)
            if len(out) >= 3:
                break
        return out


# Backwards/alternate names.
HistorySearchAgent = SessionSearchAgent
PastChatAgent = SessionSearchAgent
ConversationSearchAgent = SessionSearchAgent
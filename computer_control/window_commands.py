"""
Natural-language window commands.

Parsing, confirmation and replies only. The windows themselves are handled
by computer_control.window_manager, and nothing here runs shell commands or
asks the language model to do anything.
"""

import re

from computer_control.file_commands import AFFIRMATIVE, NEGATIVE
from computer_control.window_backend import WindowError
from computer_control.window_manager import WindowManager


LIST_COMMANDS = (
    re.compile(
        r"^(?:list|show|display)\s+(?:me\s+)?(?:all\s+)?(?:the\s+|my\s+)?"
        r"(?:open\s+)?(?:application\s+|app\s+)?windows\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:list|show|display)\s+(?:me\s+)?(?:all\s+)?(?:the\s+|my\s+)?"
        r"(?:open\s+)?(?:applications|apps)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^what\s+(?:application\s+|app\s+)?windows\s+"
        r"(?:are\s+)?(?:open|running|up)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^which\s+(?:application\s+|app\s+)?windows\s+"
        r"(?:are\s+)?(?:open|running)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

ACTIVE_COMMANDS = (
    re.compile(
        r"^(?:what(?:'s|\s+is)|which|identify|tell\s+me|show\s+me|name)\s+"
        r"(?:the\s+|my\s+)?(?:active|current|front|foreground)\s+"
        r"(?:application\s+|app\s+)?window(?:\s+now)?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^which\s+(?:application\s+|app\s+)?window\s+is\s+"
        r"(?:active|in\s+front|focused)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^what\s+(?:application\s+|app\s+)?is\s+(?:active|in\s+front|"
        r"focused)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

FIND_COMMANDS = (
    re.compile(
        r"^(?:find|locate|search\s+for)\s+(?:the\s+)?window\s+"
        r"(?:for|of|with|called|named|titled)\s+(?P<query>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:find|locate|search\s+for)\s+(?:the\s+)?window\s+"
        r"(?P<query>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:find|locate|search\s+for)\s+(?P<query>.+?)\s+window\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^which\s+window\s+is\s+(?P<query>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

FOCUS_COMMANDS = (
    re.compile(
        r"^(?:switch|change)\s+(?:focus\s+)?(?:to|over\s+to)\s+"
        r"(?P<query>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^focus\s+(?:on\s+)?(?P<query>.+?)\s*[.!?]*$", re.IGNORECASE
    ),
    re.compile(
        r"^bring\s+(?P<query>.+?)\s+(?:to\s+the\s+front|forward|up)"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:activate|select)\s+(?:the\s+)?(?P<query>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

MINIMIZE_COMMANDS = (
    re.compile(r"^minimi[sz]e\s+(?P<query>.+?)\s*[.!?]*$", re.IGNORECASE),
)

MAXIMIZE_COMMANDS = (
    re.compile(r"^maximi[sz]e\s+(?P<query>.+?)\s*[.!?]*$", re.IGNORECASE),
)

RESTORE_COMMANDS = (
    re.compile(
        r"^(?:restore|un-?minimi[sz]e|un-?maximi[sz]e)\s+"
        r"(?P<query>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

CLOSE_COMMANDS = (
    re.compile(
        r"^(?:close|quit|exit)\s+(?P<query>.+?)\s*[.!?]*$", re.IGNORECASE
    ),
)

VERBS = {
    "focus": "Switched to",
    "minimize": "Minimized",
    "maximize": "Maximized",
    "restore": "Restored",
}


def clean_target(text):
    """'the Google Chrome window' -> 'Google Chrome'."""

    cleaned = str(text or "").strip().strip(" .!?\"'")
    cleaned = re.sub(r"^(?:the|my|a)\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"^(?:window|application|app)\s+(?:for|of|called|named|titled)\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^window\s+(?:called\s+|named\s+)?", "", cleaned, flags=re.IGNORECASE
    )
    cleaned = re.sub(
        r"\s+(?:window|application|app)$", "", cleaned, flags=re.IGNORECASE
    )

    cleaned = cleaned.strip(" .!?\"'")

    # "close the window" names no application, so JARVIS must not guess.
    if cleaned.lower() in {"window", "windows", "app", "apps", "application"}:
        return ""

    return cleaned


def _first_match(patterns, message, action):

    for pattern in patterns:
        match = pattern.match(message)

        if match is not None:

            if "query" not in pattern.groupindex:
                return {"action": action}

            query = clean_target(match.group("query"))

            if query:
                return {"action": action, "query": query}

            return None

    return None


def parse_window_command(text):
    """A window command description, or None for every other sentence."""

    message = str(text or "").strip()

    if not message:
        return None

    for patterns, action in (
        (ACTIVE_COMMANDS, "active"),
        (LIST_COMMANDS, "list"),
        (FIND_COMMANDS, "find"),
        (CLOSE_COMMANDS, "close"),
        (MINIMIZE_COMMANDS, "minimize"),
        (MAXIMIZE_COMMANDS, "maximize"),
        (RESTORE_COMMANDS, "restore"),
        (FOCUS_COMMANDS, "focus"),
    ):
        command = _first_match(patterns, message, action)

        if command is not None:
            return command

    return None


class WindowController:

    def __init__(self, windows=None):

        self.windows = (
            windows if windows is not None else WindowManager()
        )

        self.pending = None

    # ------------------------------------------------------------------

    def handle(self, text):
        """Reply to a window command, or None for every other sentence."""

        message = str(text or "").strip()

        if not message:
            return None

        if self.pending is not None:
            reply = self._confirmation_reply(message)

            if reply is not None:
                return reply

        command = parse_window_command(message)

        if command is None:
            return None

        try:
            return self._dispatch(command)
        except WindowError as error:
            return str(error)
        except OSError:
            return "I could not control that window: permission denied."

    # ------------------------------------------------------------------

    def _dispatch(self, command):

        action = command["action"]

        if action == "list":
            return self._list_reply()

        if action == "active":
            return self._active_reply()

        if action == "find":
            return self._find_reply(command["query"])

        if action == "close":
            return self._ask_close(command["query"])

        return self._act(action, command["query"])

    def _list_reply(self):

        windows = self.windows.list_windows()

        if not windows:
            return "I do not see any open windows."

        limit = self.windows.max_items
        titles = [window.title for window in windows[:limit]]
        extra = len(windows) - len(titles)
        more = f", and {extra} more" if extra > 0 else ""
        word = "window is" if len(windows) == 1 else "windows are"

        return f"{len(windows)} {word} open: " + ", ".join(titles) + more + "."

    def _active_reply(self):
        """The window Windows reports in front, read from the real API."""

        window = self.windows.foreground()

        if window is None:
            return "Windows did not report which window is in front."

        return f"The active window is '{window.label()}'."

    def _find_reply(self, query):

        window = self.windows.find(query)

        return f"I found the window '{window.label()}'."

    def _act(self, action, query):

        window = self.windows.find(query)

        if action == "focus":
            self.windows.focus(window)
        elif action == "minimize":
            self.windows.minimize(window)
        elif action == "maximize":
            self.windows.maximize(window)
        elif action == "restore":
            self.windows.restore(window)

        return f"{VERBS[action]} '{window.title}'."

    def _ask_close(self, query):

        window = self.windows.find(query)

        self.pending = {
            "action": "close",
            "handle": window.handle,
            "title": window.title,
            "query": query,
        }

        return f"Close '{window.label()}'? Say yes to confirm."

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

        window = self._recheck(command)

        if window is None:
            return "That window is no longer open."

        try:
            self.windows.close(window)
        except WindowError as error:
            return str(error)

        return f"Asked '{window.title}' to close."

    def _recheck(self, command):
        """The same window that was confirmed, or None if it changed."""

        for window in self.windows.list_windows():

            if (
                window.handle == command["handle"]
                and window.title == command["title"]
            ):
                return window

        return None

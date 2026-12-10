"""Find a folder anywhere on the PC, after an explicit authorisation.

The agent never scans until the user says yes. The permission is read-only,
time-limited and covers folder-name search plus optional top-level listing
or opening. It never writes, deletes or edits anything.

    agent = LocationAgent(roots=[tmp])
    print(agent.handle("find programming"))   # asks for permission
    print(agent.handle("yes"))                # searches and answers
"""

import os
import re
import stat
import time
from pathlib import Path

from agents.base import Agent
from config.settings import Settings


AFFIRMATIVE = {
    "yes",
    "y",
    "yeah",
    "yep",
    "sure",
    "ok",
    "okay",
    "approve",
    "approved",
    "allow",
    "allowed",
    "permitted",
    "go ahead",
    "do it",
    "yes please",
    "yeah please",
    "that works",
    "fine",
}

NEGATIVE = {
    "no",
    "n",
    "nope",
    "cancel",
    "deny",
    "denied",
    "never",
    "don't",
    "do not",
    "no thanks",
}

PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/][^\s,;:]*|\\\\[^\s,;:]+)")
BARE_FOLDER_RE = re.compile(r"^[^\s]+\s+(?:folder|directory)$", re.IGNORECASE)
STRONG_RE = re.compile(
    r"\b(find|locate|search\s+for|where\s+is|where's|where\s+can\s+i\s+find|"
    r"do\s+you\s+know\s+where|which\s+folder\s+is|what\s+folder\s+is|"
    r"can\s+you\s+(?:find|locate)|access|see)\b",
    re.IGNORECASE,
)
OPEN_RE = re.compile(r"\bopen\b", re.IGNORECASE)
FILE_EXTENSION_RE = re.compile(r"\.[A-Za-z0-9]{1,8}\b")
FILE_WORD_RE = re.compile(r"\bfiles?\b", re.IGNORECASE)
FOLDER_WORD_RE = re.compile(r"\b(?:folder|directory)\b", re.IGNORECASE)
NON_LOCATION_RE = re.compile(
    r"\b(?:weather|time|date|news|internet|browser|chrome|edge|firefox|"
    r"excel|word|powerpoint|spotify|photos|settings|control panel|"
    r"screen|monitor|display)\b",
    re.IGNORECASE,
)
FOLDER_OR_PATH_RE = re.compile(
    r"\b(?:folder|directory|file|project|drive|docs|documents|downloads|"
    r"desktop|programming|code|repo|work)\b|[\\/]",
    re.IGNORECASE,
)


def _normalise(message):
    return " ".join(message.lower().strip(" \t\n.!?").split())


class LocationAgent(Agent):
    """Finds a folder by name or path, but only after the user says yes."""

    name = "location"
    description = (
        "Finds a folder anywhere on the PC after an explicit read-only "
        "authorisation."
    )

    def __init__(self, manager=None, roots=None):
        self._roots_override = [Path(root) for root in roots] if roots else None
        self._pending = None
        self._pending_expires = 0.0
        self._choice = None
        self._grant_expires = 0.0

    # ------------------------------------------------------------------
    # entry point
    # ------------------------------------------------------------------

    def handle(self, text):
        message = " ".join(str(text or "").split())
        if not message:
            return None

        # Choosing between multiple matches.
        if self._choice is not None:
            return self._handle_choice(message)

        # Answering a pending authorisation request.
        if self._pending is not None:
            if time.monotonic() > self._pending_expires:
                self._pending = None
                return "That authorisation request expired. Ask me again."

            if self._is_negative(message):
                self._pending = None
                return "Understood. I won't search your PC."

            if self._is_affirmative(message):
                request = self._pending
                self._pending = None
                self._grant_expires = (
                    time.monotonic() + Settings.LOCATION_GRANT_SECONDS
                )
                return self._run(request)

            if self._location_target(message) is not None:
                return (
                    "I still need a yes or no for the last request. "
                    "Reply yes to allow it, or no to cancel."
                )

            return None

        target = self._location_target(message)
        if target is None:
            return None

        if not target[0].strip() or target[0].strip().lower() in {
            "",
            "the",
            "my",
            "a",
            "an",
        }:
            return None

        # Existing file searches ("Find my Python files") belong to the file
        # manager, which stays within the allowed folders. Only folder lookups
        # anywhere on the PC go through this agent's authorisation step.
        if self._looks_like_file_search(target[0]):
            return None

        if self._is_non_location_target(target[0]):
            return None

        request = {"target": target[0], "mode": target[1]}
        self._pending = request
        self._pending_expires = time.monotonic() + 120
        return self._prompt(request)

    # ------------------------------------------------------------------
    # authorisation prompt
    # ------------------------------------------------------------------

    def _prompt(self, request):
        target = request["target"]
        mode = request["mode"]
        looks_like_path = bool(PATH_RE.match(target)) or os.sep in target or "/" in target

        if looks_like_path:
            action = {
                "find": f"check that path ('{target}')",
                "list": f"open that path ('{target}') and list its top-level items",
                "open": f"open that path ('{target}') in File Explorer",
            }[mode]
        else:
            action = {
                "find": f'search for a folder named "{target}" and give me its path',
                "list": f'find "{target}" and list its top-level items',
                "open": f'find "{target}" and open it in File Explorer',
            }[mode]

        minutes = max(1, Settings.LOCATION_GRANT_SECONDS // 60)

        return (
            f"I can {action}.\n\n"
            "This is read-only: I'll search your fixed drives (including "
            "Windows/system folders) for folder names, skip anything I can't "
            "open, and won't read file contents or change anything. This "
            f"authorises this search for the next {minutes} minutes.\n\n"
            "May I search? Reply yes or no."
        )

    # ------------------------------------------------------------------
    # request handling
    # ------------------------------------------------------------------

    def _run(self, request):
        if time.monotonic() > self._grant_expires:
            self._pending = request
            self._pending_expires = time.monotonic() + 120
            return self._prompt(request)

        target = os.path.expandvars(os.path.expanduser(request["target"]))
        mode = request["mode"]

        if os.path.exists(target):
            return self._inspect(target, mode)

        looks_like_path = (
            os.sep in target or "/" in target or ":" in target or PATH_RE.match(target)
        )
        name = Path(target).name if looks_like_path else target
        matches, skipped, truncated = self._search(name)
        return self._format_results(matches, name, mode, skipped, truncated)

    def _inspect(self, path, mode):
        if not os.path.exists(path):
            return f"I couldn't find '{path}'."

        if mode == "find":
            if os.path.isdir(path):
                return "Found it: " + path
            return f"Found {path} (a file)."

        if mode == "open":
            if os.path.isdir(path):
                try:
                    os.startfile(path)
                    return f"Opened {path} in File Explorer."
                except OSError:
                    return f"I found {path}, but I couldn't open it."
            return f"Found {path} (it's a file, not a folder)."

        if os.path.isdir(path):
            return self._list(path)

        return f"Found {path} (a file)."

    def _list(self, path):
        try:
            with os.scandir(path) as entries:
                names = []
                for entry in entries:
                    if len(names) >= Settings.FILE_LIST_MAX_ITEMS:
                        names.append("...")
                        break
                    marker = "[folder] " if entry.is_dir() else ""
                    names.append(marker + entry.name)
        except OSError:
            return f"I found {path}, but I couldn't read its contents."

        header = f"Found it: {path}"
        if not names:
            return header + "\nIt's empty."
        return header + "\nIt contains:\n" + "\n".join(names)

    def _format_results(self, matches, name, mode, skipped, truncated):
        notes = []
        if skipped:
            notes.append(f"I skipped {skipped} folders I couldn't open.")
        if truncated:
            notes.append(
                "The search reached its time/entry limit, so this may be incomplete."
            )

        if not matches:
            reply = f"I couldn't find a folder named '{name}'."
            if notes:
                reply += " " + " ".join(notes)
            return reply

        if len(matches) == 1:
            path = matches[0]
            if mode in ("list", "open"):
                return self._inspect(path, mode)
            return "Found it: " + path

        self._choice = {"matches": matches, "mode": mode}
        lines = [f"I found several folders named '{name}':"]
        for index, path in enumerate(matches, 1):
            lines.append(f"{index}. {path}")
        lines.append("Which one? Reply 1, 2, and so on.")
        if notes:
            lines.append(" ".join(notes))
        return "\n".join(lines)

    def _handle_choice(self, message):
        choice = self._choice
        text = _normalise(message)

        words = {
            "first": 1,
            "one": 1,
            "second": 2,
            "two": 2,
            "third": 3,
            "fourth": 4,
            "fifth": 5,
        }

        if text.isdigit():
            index = int(text)
        elif text in words:
            index = words[text]
        else:
            return "Please reply with a number from the list (or say cancel)."

        if not 1 <= index <= len(choice["matches"]):
            return "That number is not in the list. Please reply with a number from it."

        path = choice["matches"][index - 1]
        mode = choice["mode"]
        self._choice = None
        return self._inspect(path, mode)

    # ------------------------------------------------------------------
    # request detection
    # ------------------------------------------------------------------

    def _location_target(self, message):
        stripped = message.strip()
        lowered = stripped.lower()

        if PATH_RE.fullmatch(stripped) or BARE_FOLDER_RE.match(stripped):
            target = self._clean_target(stripped)
            return target, self._mode(message)

        strong = STRONG_RE.search(lowered)
        opens_folder = OPEN_RE.search(lowered) and (
            "folder" in lowered or bool(PATH_RE.search(stripped))
        )

        if not (strong or opens_folder):
            return None

        path_match = PATH_RE.search(stripped)
        if path_match and (strong or opens_folder):
            return self._clean_target(path_match.group(0)), self._mode(message)

        target = self._extract_target(message)
        if not target:
            return None

        return self._clean_target(target), self._mode(message)

    def _extract_target(self, message):
        match = re.match(
            r"^\s*(?:can\s+you\s+)?(?:find|locate|search\s+for|where\s+is|where's|"
            r"where\s+can\s+i\s+find|which\s+folder\s+is|what\s+folder\s+is|"
            r"do\s+you\s+know\s+where|is\s+there|access|see|open)\s+"
            r"(?:me\s+)?(?:the\s+)?(?P<target>.+?)\s*[?!.]*\s*$",
            message,
            re.IGNORECASE,
        )
        return match.group("target") if match else None

    def _clean_target(self, text):
        text = text.strip().strip("\"'")
        text = re.sub(
            r"\s+(?:on|in)\s+my\s+(?:pc|computer)$", "", text, flags=re.IGNORECASE
        )
        text = re.sub(
            r"^(?:the\s+)?(?:folder|directory)\s+named\s+", "", text, flags=re.IGNORECASE
        )
        text = re.sub(
            r"^(?:the\s+)?(?:folder|directory)\s+called\s+", "", text, flags=re.IGNORECASE
        )
        text = re.sub(r"\s+(?:folder|directory)$", "", text, flags=re.IGNORECASE)
        text = re.sub(r"^(?:the|my)\s+", "", text, flags=re.IGNORECASE)
        return text.strip()

    def _is_non_location_target(self, target):
        if not NON_LOCATION_RE.search(target):
            return False

        return not FOLDER_OR_PATH_RE.search(target)

    def _looks_like_file_search(self, target):
        if FILE_EXTENSION_RE.search(target):
            return True

        if FILE_WORD_RE.search(target) and not FOLDER_WORD_RE.search(target):
            return True

        return False

    def _mode(self, message):
        lowered = message.lower()

        if re.search(r"\bopen\b", lowered):
            return "open"

        if re.search(r"\b(see|access|list|show|contents)\b", lowered):
            return "list"

        return "find"

    def _is_affirmative(self, message):
        text = _normalise(message)

        if text in AFFIRMATIVE:
            return True

        if text.startswith(
            (
                "yes ",
                "yeah ",
                "sure ",
                "ok ",
                "okay ",
                "yes,",
                "yeah,",
                "sure,",
                "go ahead",
                "do it",
                "that's fine",
                "that is fine",
            )
        ):
            return True

        return False

    def _is_negative(self, message):
        text = _normalise(message)

        if text in NEGATIVE:
            return True

        return text.startswith(
            (
                "no ",
                "don't ",
                "do not ",
                "i don't ",
                "i do not ",
                "no,",
                "cancel",
            )
        )

    # ------------------------------------------------------------------
    # search
    # ------------------------------------------------------------------

    def _search(self, name):
        target = name.lower()
        exact = []
        fuzzy = []

        # A root can itself be the folder the user named.
        for root in self._roots():
            if Path(root).name.lower() == target:
                exact.append(root)

        skipped = 0
        truncated = False
        entries = 0
        deadline = time.monotonic() + Settings.LOCATION_SEARCH_TIMEOUT_SECONDS
        max_entries = Settings.LOCATION_SEARCH_MAX_ENTRIES
        max_depth = Settings.LOCATION_SEARCH_MAX_DEPTH
        max_results = Settings.LOCATION_SEARCH_MAX_RESULTS

        def onerror(_error):
            nonlocal skipped
            skipped += 1

        for root in self._roots():
            if not os.path.isdir(root):
                continue

            stopped = False

            for current, dirs, _files in os.walk(
                root, topdown=True, followlinks=False, onerror=onerror
            ):
                if time.monotonic() > deadline or entries >= max_entries:
                    truncated = True
                    stopped = True
                    break

                entries += 1

                depth = os.path.relpath(current, root).count(os.sep)
                if depth >= max_depth:
                    dirs[:] = []
                    continue

                kept = []

                for directory in dirs:
                    full = os.path.join(current, directory)

                    if self._skip(full):
                        skipped += 1
                        continue

                    kept.append(directory)
                    lower = directory.lower()

                    if lower == target:
                        exact.append(full)
                        if len(exact) >= max_results:
                            break
                    elif target in lower and len(fuzzy) < max_results:
                        fuzzy.append(full)

                dirs[:] = kept

                if len(exact) >= max_results:
                    stopped = True
                    break

            if stopped or truncated:
                break

        matches = exact if exact else fuzzy
        seen = set()
        unique = []

        for match in matches:
            if match not in seen:
                seen.add(match)
                unique.append(match)

        return unique[:max_results], skipped, truncated

    def _skip(self, path):
        name = os.path.basename(path).lower()

        if name in {"$recycle.bin", "system volume information"}:
            return True

        if os.path.islink(path):
            return True

        try:
            info = os.stat(path, follow_symlinks=False)
        except OSError:
            return True

        attributes = getattr(info, "st_file_attributes", 0)
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE", 0x400)
        return bool(attributes & reparse)

    def _roots(self):
        if self._roots_override:
            return [str(root) for root in self._roots_override]

        candidates = [Path.home(), Path(__file__).resolve().parents[1]]

        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            candidates.append(Path(f"{letter}:\\"))

        roots = []

        for candidate in candidates:
            try:
                text = str(candidate)
            except Exception:
                continue

            if os.path.isdir(text) and text not in roots:
                roots.append(text)

        return roots
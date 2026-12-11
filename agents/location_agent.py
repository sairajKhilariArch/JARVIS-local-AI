"""Find a folder anywhere on the PC, after an explicit authorisation.

The agent never scans until the user says yes. With a FolderAccessStore the
grant is remembered in SQLite and shown in Settings > Access; without one it
uses a short-lived in-memory grant. The location agent itself only reads,
lists and opens folders; creating/writing still goes through FileManager and
the same access store.

    agent = LocationAgent(roots=[tmp])
    print(agent.handle("find programming"))   # asks for permission
    print(agent.handle("yes"))                # searches and answers
"""

import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from agents.base import Agent
from computer_control.folder_access import FolderAccessError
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


@dataclass
class _Choice:
    matches: list
    mode: str
    save: bool = False


def _normalise(message):
    return " ".join(message.lower().strip(" \t\n.!?").split())


class LocationAgent(Agent):
    """Finds a folder by name or path, but only after the user says yes."""

    name = "location"
    description = (
        "Finds a folder anywhere on the PC after an explicit read-only "
        "authorisation."
    )

    def __init__(self, manager=None, roots=None, folder_access=None):
        self.access = folder_access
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
                return self._run(request, save=True)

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

        # A folder already granted in Settings > Access needs no new prompt.
        if self.access is not None:
            granted_path = self._existing_path_inside_grant(target[0])

            if granted_path is not None:
                self._choice = None
                return self._inspect(granted_path, target[1])

            matches = self.access.find(target[0], repair=True)
            if matches and all(entry.can_read for entry in matches):
                if len(matches) == 1:
                    self._choice = None
                    return self._inspect(matches[0].path, target[1])
                return self._format_authorized_choices(matches, target[0], target[1])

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

        return (
            f"I can {action}.\n\n"
            "If you approve, I'll save this folder in your Access settings "
            "with read and modify access, so I won't ask about this folder "
            "again. You can change either permission or remove the folder in "
            "Settings > Access.\n\n"
            "I'll search your fixed drives (including Windows/system folders) "
            "for folder names and skip anything I can't open. I won't read "
            "file contents. This authorises the folder until you remove it "
            "in Settings > Access.\n\n"
            "May I search and save access? Reply yes or no."
        )

    # ------------------------------------------------------------------
    # request handling
    # ------------------------------------------------------------------

    def _run(self, request, save=False):
        if time.monotonic() > self._grant_expires:
            self._pending = request
            self._pending_expires = time.monotonic() + 120
            return self._prompt(request)

        target = os.path.expandvars(os.path.expanduser(request["target"]))
        mode = request["mode"]

        if os.path.exists(target):
            if save:
                self._save_folder(target)
            return self._inspect(target, mode)

        looks_like_path = (
            os.sep in target or "/" in target or ":" in target or PATH_RE.match(target)
        )
        name = Path(target).name if looks_like_path else target
        matches, skipped, truncated = self._search(name)

        if save and len(matches) == 1 and not truncated:
            self._save_folder(matches[0])

        return self._format_results(
            matches, name, mode, skipped, truncated, save=save
        )

    def _save_folder(self, path):
        if self.access is None:
            return

        try:
            self.access.add(path, can_read=True, can_modify=True)
        except FolderAccessError:
            # The folder may have vanished between search and save; the
            # answer still stands, and the user can re-add it later.
            pass

    def _existing_path_inside_grant(self, target):
        if self.access is None:
            return None

        looks_like_path = (
            os.sep in target
            or "/" in target
            or ":" in target
            or bool(PATH_RE.match(target))
        )

        if not looks_like_path:
            return None

        try:
            path = Path(os.path.expandvars(os.path.expanduser(target))).resolve()
        except (OSError, RuntimeError):
            return None

        if not path.exists():
            return None

        for entry in self.access.entries():
            if not entry.can_read:
                continue

            if path == entry.path or entry.path in path.parents:
                return path

        return None

    def _inspect(self, path, mode):
        path = os.fspath(path)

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

    def _format_results(
        self, matches, name, mode, skipped, truncated, save=False
    ):
        notes = []
        if skipped:
            notes.append(f"I skipped {skipped} folders I couldn't open.")
        if truncated:
            notes.append(
                "The search reached its time/entry limit, so this may be incomplete."
            )
            if save and len(matches) == 1:
                notes.append(
                    "I haven't saved this folder yet. Give me the full path "
                    "to save it."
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

        self._choice = _Choice(matches=matches, mode=mode, save=save)
        lines = [f"I found several folders named '{name}':"]
        for index, path in enumerate(matches, 1):
            lines.append(f"{index}. {path}")
        lines.append("Which one? Reply 1, 2, and so on.")
        if notes:
            lines.append(" ".join(notes))
        return "\n".join(lines)

    def _format_authorized_choices(self, entries, target, mode):
        self._choice = _Choice(
            matches=[str(entry.path) for entry in entries],
            mode=mode,
        )
        lines = [f"I found several folders matching '{target}':"]
        for index, entry in enumerate(entries, 1):
            lines.append(f"{index}. {entry.path}")
        lines.append("Which one? Reply 1, 2, and so on.")
        return "\n".join(lines)

    def _handle_choice(self, message):
        choice = self._choice

        if choice is None:
            return None

        matches = list(choice.matches)
        mode = choice.mode
        save = choice.save
        text = _normalise(message)

        if text in {"cancel", "no", "nope", "never"}:
            self._choice = None
            return "Cancelled. Nothing was saved."

        # The user may answer with the real location instead of a list
        # number. Accept a typed path, even when it is not in the list.
        path = self._path_from_choice(message)

        if path is not None:
            target = Path(path)

            if not target.exists():
                return (
                    f"I couldn't find {path}. Reply with a folder path, "
                    "a number from the list, or say cancel."
                )

            if not target.is_dir():
                return (
                    f"{path} is a file, not a folder. Reply with a folder "
                    "path or a number from the list."
                )

            if save:
                self._save_folder(str(target))

            self._choice = None
            return self._inspect(str(target), mode)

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

        if not 1 <= index <= len(matches):
            return "That number is not in the list. Please reply with a number from it."

        path = matches[index - 1]

        if save:
            self._save_folder(path)

        self._choice = None
        return self._inspect(path, mode)

    def _path_from_choice(self, message):
        """An absolute folder path typed as the answer to a choice."""

        text = str(message or "").strip().strip("\"'")
        text = re.sub(r"\s+(?:please|now)\s*$", "", text, flags=re.IGNORECASE)

        if not PATH_RE.fullmatch(text):
            return None

        return os.path.expandvars(os.path.expanduser(text))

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
        roots = self._roots()

        # Check the short, obvious locations before a deep scan. A folder at
        # the root of a drive (for example C:\programming) is the one users
        # mean, and a deep scan can reach its time limit before it gets there.
        for root in roots:
            root_path = Path(root)

            # A root can itself be the folder the user named.
            if root_path.name.lower() == target and root_path.is_dir():
                exact.append(root)

            direct = root_path / target

            if direct.is_dir() and not self._skip(str(direct)):
                exact.append(str(direct))

        if exact:
            seen = set()
            unique = []

            for match in exact:
                if match not in seen:
                    seen.add(match)
                    unique.append(match)

            return unique[: Settings.LOCATION_SEARCH_MAX_RESULTS], 0, False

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
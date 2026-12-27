"""
Natural-language application launching.

Parsing and replies only. The program itself is started by
computer_control.app_launcher, and only through its allowlist.
"""

import re

from computer_control.app_launcher import AppLauncher
from computer_control.file_commands import FOLDER_WORDS


LAUNCH_PREFIXES = (
    r"^(?:please\s+)?(?:open|launch|start|run|bring\s+up|fire\s+up)"
    r"\s+(?:the\s+|my\s+|a\s+)?(?P<target>.+?)$",
    r"^(?:can|could|would|will)\s+you\s+(?:please\s+)?"
    r"(?:open|launch|start|run)\s+(?:the\s+|my\s+)?(?P<target>.+?)$",
    r"^i\s+want\s+(?:you\s+)?to\s+(?:open|launch|start|run)\s+"
    r"(?:the\s+|my\s+)?(?P<target>.+?)$",
    # Focus, switch to and activate are also application actions. They
    # reuse the same allowlist instead of the separate window controller.
    r"^(?:please\s+)?(?:focus|activate|switch\s+to|go\s+to|bring\s+up)"
    r"\s+(?:the\s+|my\s+|a\s+)?(?P<target>.+?)$",
)

# Polite endings that are not part of an application name.
POLITE_ENDINGS = (
    " for me",
    " for us",
    " now",
    " please",
    " right now",
)

PATTERNS = tuple(re.compile(text, re.IGNORECASE) for text in LAUNCH_PREFIXES)

# Words that mean "this is a file, folder or website, not an application".
FILE_HINTS = ("/", "\\", ".com", ".org", ".net", ".io", ".pdf", ".txt",
              ".docx", ".png", ".jpg", ".csv", ".py", ".json")

MAX_NAME_WORDS = 4

# Words that cannot be an application name by themselves.
FILLER_TARGETS = frozenset((
    "the", "a", "an", "my", "it", "this", "that", "something",
    "anything", "please",
))


def _clean(text):
    return str(text or "").strip().strip(" .!?\"'")


def _looks_like_something_else(target):
    lowered = target.lower()

    if any(hint in lowered for hint in FILE_HINTS):
        return True

    if lowered.endswith(("folder", "directory", "file", "website", "site")):
        return True

    if lowered in FOLDER_WORDS:
        return True

    return False


def parse_launch_command(text, registry=None):
    """
    A launch command, or None for anything else.

    The result is {"action": "open", "application": key} for a known
    program, or {"action": "unknown", "target": name} for a name that is not
    registered. A file, folder or website is left for the other modules.
    """

    message = _clean(text)

    if not message:
        return None

    for pattern in PATTERNS:
        match = pattern.match(message)

        if match is None:
            continue

        target = _clean(match.group("target"))

        # "open notepad for me" is not an application named "notepad for me".
        for ending in POLITE_ENDINGS:
            if target.lower().endswith(ending):
                target = _clean(target[: -len(ending)])
                break

        if (
            not target
            or target.lower() in FILLER_TARGETS
            or _looks_like_something_else(target)
        ):
            return None

        from config.applications import normalise_name

        if registry is not None:
            finder = registry
        else:
            from computer_control.app_directory import create_finder

            finder = create_finder()
        application = finder.get(target)

        if application is not None:
            return {"action": "open", "application": application.key}

        if len(normalise_name(target).split()) <= MAX_NAME_WORDS:
            return {"action": "unknown", "target": target}

        return None

    return None


class LaunchController:
    """Answers application commands with a real launch result."""

    def __init__(self, launcher=None, registry=None):

        self.launcher = launcher if launcher is not None else AppLauncher(reuse_running=True)
        self.registry = registry if registry is not None else self.launcher.registry

    def handle(self, text):
        """A reply to an application command, or None."""

        command = parse_launch_command(text, registry=self.registry)

        if command is None:
            return None

        if command["action"] == "unknown":
            return (
                f"I do not have '{command['target']}' in my application "
                f"list. I can open: {self.registry.list_text()}."
            )

        application = self.registry.get(command["application"])

        if application is None:
            # The command can name a discovered app by its scan key.
            applications = getattr(self.registry, "applications", None)

            if applications is not None:
                application = applications.get(command["application"])

        if application is None:
            return (
                f"I do not have '{command['application']}' in my "
                f"application list. I can open: {self.registry.list_text()}."
            )

        result = self.launcher.open_app(application.key)

        return result.message

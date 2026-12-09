"""
Natural-language project commands.

Parsing and replies only. All reading is done by development.service, and
the answer is either the scanned report or a model explanation of it.
"""

import re

from development.errors import ProjectError
from development.service import ProjectService


PROJECT_WORDS = r"(?:project|codebase|repo|repository|code base)"

ANALYZE = (
    re.compile(
        rf"^(?:analy[sz]e|inspect|scan)\s+(?:the\s+|this\s+|my\s+)?"
        rf"{PROJECT_WORDS}(?:\s+(?:at|in|from)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:analy[sz]e|inspect|scan)\s+(?P<path>[A-Za-z]:[\\/].+)$",
        re.IGNORECASE,
    ),
)

EXPLAIN = (
    re.compile(
        rf"^(?:explain|describe|summari[sz]e|review)\s+"
        rf"(?:the\s+|this\s+|my\s+)?{PROJECT_WORDS}"
        r"(?:\s+(?:at|in|from)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^what\s+(?:does|is)\s+(?:the\s+|this\s+)?{PROJECT_WORDS}"
        r"(?:\s+do)?(?:\s+(?:at|in)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
)

STRUCTURE = (
    re.compile(
        r"^(?:show|display|give)\s+(?:me\s+)?(?:the\s+)?"
        rf"{PROJECT_WORDS}\s+(?:structure|tree|layout|folders?)"
        r"(?:\s+(?:of|for|at)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?:project\s+)?(?:structure|tree)(?:\s+(?:of|for)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^show\s+(?:me\s+)?(?:the\s+)?files?\s+(?:of|in)\s+"
        rf"(?:the\s+)?{PROJECT_WORDS}(?:\s+(?:at|in)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
)

ENTRY = (
    re.compile(
        r"^(?:find|show|what\s+is|which\s+is|tell\s+me)\s+(?:me\s+)?"
        r"(?:the\s+)?main\s+(?:application\s+)?(?:file|entry\s*point|script)"
        r"(?:\s+(?:of|in|for|at)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
)

DEPENDENCIES = (
    re.compile(
        r"^(?:which|what)\s+dependenc(?:y|ies)\s+(?:does|do)\s+"
        rf"(?:this\s+|the\s+)?{PROJECT_WORDS}\s+use"
        r"(?:\s+(?:at|in)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:list|show)\s+(?:me\s+)?(?:the\s+)?dependenc(?:y|ies)"
        r"(?:\s+(?:of|for|at)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^what\s+(?:are\s+)?(?:the\s+)?dependenc(?:y|ies)"
        r"(?:\s+(?:of|for)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
)

FRAMEWORKS = (
    re.compile(
        r"^(?:which|what)\s+frameworks?(?:\s+and\s+libraries)?\s+"
        rf"(?:does|do)\s+(?:this\s+|the\s+)?{PROJECT_WORDS}\s+use"
        r"(?:\s+(?:at|in)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
)

FILE = (
    re.compile(
        r"^(?:explain|describe|summari[sz]e|what\s+is)\s+(?:the\s+)?"
        r"file\s+(?P<file>.+?)(?:\s+(?:in|of|at)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:explain|describe|summari[sz]e)\s+"
        r"(?P<file>[\w./\\-]+\.\w+)(?:\s+(?:in|of|at)\s+(?P<path>.+))?$",
        re.IGNORECASE,
    ),
)

CHECKS = (
    (FRAMEWORKS, "frameworks"),
    (DEPENDENCIES, "dependencies"),
    (ENTRY, "entry"),
    (STRUCTURE, "structure"),
    (FILE, "file"),
    (EXPLAIN, "explain"),
    (ANALYZE, "analyze"),
)


def _clean(value):
    # A leading dot must stay: "../outside" is a traversal attempt.
    text = str(value or "").strip().strip("\"'")

    return text.rstrip(" .!?").strip()


def parse_project_command(text):
    """A project command, or None for every other sentence."""

    message = str(text or "").strip()

    if not message:
        return None

    for patterns, action in CHECKS:
        for pattern in patterns:
            match = pattern.match(message)

            if match is None:
                continue

            groups = match.groupdict()
            command = {"action": action}

            if groups.get("path"):
                command["path"] = _clean(groups["path"])

            if groups.get("file"):
                command["file"] = _clean(groups["file"])

            if action == "file" and not command.get("file"):
                return None

            return command

    return None


class ProjectController:
    """Answers questions about a project folder."""

    def __init__(self, llm=None, service=None):
        self.service = (
            service if service is not None else ProjectService(llm=llm)
        )

    def handle(self, text):
        """A reply to a project command, or None."""

        command = parse_project_command(text)

        if command is None:
            return None

        try:
            return self._dispatch(command)
        except ProjectError as error:
            return str(error)
        except OSError:
            return "I could not read that project: permission denied."

    # ------------------------------------------------------------------

    def _dispatch(self, command):

        action = command["action"]
        path = command.get("path")

        if action == "analyze":
            return self.service.analyze(path).to_text()

        if action == "explain":
            return self.service.explain(path)

        if action == "structure":
            report = self.service.analyze(path)

            return (
                f"Structure of {report.name}:\n{report.tree}"
            )

        if action == "entry":
            return self.service.entry_point(path)

        if action == "dependencies":
            return self.service.dependencies(path)

        if action == "frameworks":
            report = self.service.analyze(path)

            if not report.frameworks:
                return f"I did not recognise any framework in {report.name}."

            return (
                f"{report.name} uses: " + ", ".join(report.frameworks) + "."
            )

        if action == "file":
            return self.service.file_summary(path, command["file"])

        return None

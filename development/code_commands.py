"""
Natural-language code generation commands.

The controller parses a request, asks the CodeGenerator for one file of code,
and returns it as text for review. It never writes a file.
"""

import re

from development.errors import ProjectError
from development.generator import (
    CODE_TERMS,
    LANGUAGES,
    CodeGenerator,
    CodeResult,
)


REQUEST = re.compile(
    r"^(?:(?:please|jarvis)\s*[,!]?\s+)*"
    r"(?:(?:can|could|would|will)\s+you\s+)?"
    r"(?:create|write|generate|build|make|code|give\s+me|show\s+me)\s+"
    r"(?P<rest>.+)$",
    re.IGNORECASE,
)

PROJECT_PATH = re.compile(
    r"\s+(?:in|for|inside|from)\s+(?:the\s+|my\s+|this\s+)?"
    r"(?:project|codebase|repo|repository)\s+(?:at|in)\s+(?P<path>.+)$",
    re.IGNORECASE,
)

FOLDER_PATH = re.compile(
    r"\s+(?:at|from)\s+(?P<path>[A-Za-z]:[\\/].+)$", re.IGNORECASE
)

# These words show a file task, not a code task.
NOT_CODE = re.compile(
    r"\b(folder|directory|notes?|rename|delete|move|copy|reminder|todo|to-do|"
    r"summar(?:y|ise|ize))\b",
    re.IGNORECASE,
)

# "create a file named notes.txt" is a file task, not code.
FILE_TASK = re.compile(
    r"\bfile\s+(?:named|called|with|containing)\b", re.IGNORECASE
)

# A request to write or save a file is handled by the file tools, not by
# the code generator.
FILE_WRITE_INTENT = re.compile(
    r"\b(?:write|save|put)\b"
    r"(?:[^.]{0,40}?\b(?:to|in|into|as|at|under)\s+"
    r"\b(?:[\w-]+\.[A-Za-z0-9]{1,8}|file|files|folder|folders|documents|downloads|desktop|pictures)\b"
    r"|[^.]{0,40}?\b(?:file|files|folder|folders|documents|downloads|desktop|pictures)\b"
    r"[^.]{0,40}?\b(?:to|in|into|as|at|under)\b)"
    r"|\b(?:write|save|put|create)\b[^.]{0,40}\.[A-Za-z0-9]{1,8}\b",
    re.IGNORECASE,
)

# A request that names a file to write (snake.html in Documents) is handled
# by the file tools, not by the code generator.
FILE_TARGET = re.compile(
    r"\b(?:to|as)\s+[^\s/]+\.[A-Za-z0-9]{1,8}\b"
    r"(?:\s+(?:in|inside|into|under)\s+\S+)?\s*[.!?]*$",
    re.IGNORECASE,
)

LANGUAGE_WORDS = re.compile(
    r"(?<![a-z])(" + "|".join(
        re.escape(name) for name in sorted(LANGUAGES, key=len, reverse=True)
    ) + r")(?![a-z])",
    re.IGNORECASE,
)


def _clean(value):
    return str(value or "").strip().strip("\"'").rstrip(" .!?").strip()


def parse_code_command(text):
    """A code request, or None for every other sentence."""

    message = str(text or "").strip()

    if not message:
        return None

    match = REQUEST.match(message)

    if match is None:
        return None

    rest = match.group("rest").strip()
    lowered = rest.lower()

    if (
        NOT_CODE.search(lowered)
        or FILE_TASK.search(lowered)
        or FILE_TARGET.search(lowered)
        or FILE_WRITE_INTENT.search(message)
        or FILE_WRITE_INTENT.search(lowered)
    ):
        return None

    has_code_word = any(term in lowered for term in CODE_TERMS)
    has_language = bool(LANGUAGE_WORDS.search(lowered))

    if not (has_code_word or has_language):
        return None

    instruction = message
    path = None

    for pattern in (PROJECT_PATH, FOLDER_PATH):
        found = pattern.search(message)

        if found is not None:
            path = _clean(found.group("path"))
            instruction = message[: found.start()].strip()
            break

    return {
        "action": "generate",
        "instruction": instruction,
        "path": path,
    }


class CodeController:
    """Answers 'write a Python calculator' style requests."""

    def __init__(self, llm=None, generator=None):
        self.generator = (
            generator if generator is not None else CodeGenerator(llm=llm)
        )

    def handle(self, text):
        """A review answer for a code request, or None."""

        command = parse_code_command(text)

        if command is None:
            return None

        try:
            result = self.generator.generate(
                command["instruction"], command.get("path")
            )
        except ProjectError as error:
            return str(error)
        except OSError:
            return "I could not read that project: permission denied."

        return result.to_text()


__all__ = [
    "CodeController",
    "CodeResult",
    "parse_code_command",
]

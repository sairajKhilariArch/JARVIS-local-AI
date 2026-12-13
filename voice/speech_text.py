"""
Speech text cleaning for Piper (TTS Phase 1).

The visual reply keeps all Markdown, emojis and code. This module makes
a second, speech-only copy: the same words without formatting symbols,
so Piper reads natural sentences.

Rules in short:
- Fenced code blocks become one short line: the code is on screen.
- Inline code keeps its words, without backticks.
- Links keep their label text; the address is dropped.
- Bold, italic, headings, lists, tables and separators lose their marks.
- HTML tags go; their inner text stays.
- Decorative emojis and symbols go. Letters, numbers and common
  punctuation stay, in English, Hindi, Marathi and other scripts.
- An unclosed fence from a stopped stream also becomes the one line.
"""

import html
import re
import unicodedata

_FENCE = re.compile(r"```([^\n`]*)\n?(.*?)```", re.DOTALL)
_FENCE_OPEN = re.compile(r"```([^\n`]*)\n?.*$", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_REF_LINK = re.compile(r"\[([^\]]+)\]\[[^\]]*\]")
_BARE_URL = re.compile(r"https?://\S+")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_HTML_TAG = re.compile(r"<[^>]+>")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE)
_BLOCKQUOTE = re.compile(r"^\s{0,3}>\s?", re.MULTILINE)
_LIST_MARK = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+", re.MULTILINE)
_SEPARATOR = re.compile(r"^\s*(?:[-*_]\s*){3,}\s*$", re.MULTILINE)
_TABLE_RULE = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*\|?\s*$", re.MULTILINE)
_EMPHASIS = re.compile(r"(\*\*\*|___|\*\*|__|\*|_|~~)")
_STRIKE = re.compile(r"~~")
_WHITESPACE = re.compile(r"\s+")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?।])")

_LANGUAGE_NAMES = {
    "rust": "Rust",
    "python": "Python",
    "py": "Python",
    "javascript": "JavaScript",
    "js": "JavaScript",
    "typescript": "TypeScript",
    "ts": "TypeScript",
    "java": "Java",
    "c++": "C++",
    "cpp": "C++",
    "c#": "C#",
    "csharp": "C#",
    "c": "C",
    "go": "Go",
    "golang": "Go",
    "html": "HTML",
    "css": "CSS",
    "sql": "SQL",
    "bash": "bash",
    "sh": "bash",
    "shell": "shell",
    "json": "JSON",
    "yaml": "YAML",
    "yml": "YAML",
    "xml": "XML",
}


def _code_line(language):
    name = _LANGUAGE_NAMES.get(str(language or "").strip().lower())
    if name:
        return f"I've included a {name} code example on screen."
    return "I've included the code example on screen."


def _keep_char(char):
    """True for letters, numbers, marks and common punctuation."""

    if char in '"\u201c\u201d':
        return False
    if char.isspace():
        return True
    category = unicodedata.category(char)
    if category[0] in ("L", "M", "N"):
        return True
    if category == "Po":
        return True
    return char in ".,;:!?%()-/"


def clean_speech_text(text):
    """
    Return speech-ready text for Piper. Empty or code-only input is safe.

    The input text is never changed. Callers keep the original reply
    for the screen and speak this copy.
    """

    result = str(text if text is not None else "")

    if not result.strip():
        return ""

    # Fenced blocks first: the whole block becomes one short line, so
    # code symbols and language labels never reach Piper.
    def _fence_speech(match):
        return " " + _code_line(match.group(1)) + " "

    result = _FENCE.sub(_fence_speech, result)

    if "```" in result:
        # A stopped stream can leave an open fence. Treat the rest as
        # code on screen instead of speaking symbols mid-stream.
        result = _FENCE_OPEN.sub(
            lambda match: " " + _code_line(match.group(1)) + " ",
            result,
        )

    # Images and links keep their readable label only.
    result = _IMAGE.sub("", result)
    result = _LINK.sub(r"\1", result)
    result = _REF_LINK.sub(r"\1", result)
    result = _BARE_URL.sub("", result)

    # Inline code keeps its words. No backticks reach Piper.
    result = _INLINE_CODE.sub(r"\1", result)

    # HTML tags go; text between tags stays.
    result = _HTML_TAG.sub("", html.unescape(result))

    # Structure marks: headings, quotes, lists, separators, tables.
    result = _HEADING.sub("", result)
    result = _BLOCKQUOTE.sub("", result)
    result = _SEPARATOR.sub(" ", result)
    result = _TABLE_RULE.sub(" ", result)
    result = _LIST_MARK.sub("", result)
    result = result.replace("|", " ")

    # Underscore joins words in names; speech reads them as two words.
    result = result.replace("_", " ")

    # Bold, italic and strike markers go. Words stay.
    result = _STRIKE.sub("", result)
    result = _EMPHASIS.sub("", result)

    # Decorative emojis and symbols go silently. Letters, numbers,
    # marks and common punctuation stay in every script.
    result = "".join(char for char in result if _keep_char(char))

    # One clean paragraph: single spaces, no space before punctuation.
    result = _WHITESPACE.sub(" ", result).strip()
    result = _SPACE_BEFORE_PUNCT.sub(r"\1", result)

    return result.strip()

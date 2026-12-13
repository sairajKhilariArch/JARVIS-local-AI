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

    # Normalize hard-to-pronounce tokens before the final filter:
    # abbreviations, symbols, units and short forms become spoken words,
    # so Piper reads "for example" instead of "e.g.".
    result = _normalize_for_speech(result)

    # Decorative emojis and symbols go silently. Letters, numbers,
    # marks and common punctuation stay in every script.
    result = "".join(char for char in result if _keep_char(char))

    # One clean paragraph: single spaces, no space before punctuation.
    result = _WHITESPACE.sub(" ", result).strip()
    result = _SPACE_BEFORE_PUNCT.sub(r"\1", result)

    return result.strip()


# ----------------------------------------------------------------------
# Normalisation of hard-to-pronounce tokens (abbreviations, symbols,
# units, short forms). Applied inside clean_speech_text so every engine
# hears spoken words instead of "e.g.", "etc.", "&", "%", etc.
# ----------------------------------------------------------------------

_ABBREVIATION_MAP = [
    # (pattern, replacement). Longer / dotted forms first.
    (r"\be\.g\.(?![A-Za-z])", "for example"),
    (r"\beg\b", "for example"),
    (r"\bi\.e\.(?![A-Za-z])", "that is"),
    (r"\bie\b", "that is"),
    (r"\betc\.(?![A-Za-z])", "and so on"),
    (r"\betc\b", "and so on"),
    (r"\bvs\.(?![A-Za-z])", "versus"),
    (r"\bvs\b", "versus"),
    (r"\bdr\.(?![A-Za-z])", "doctor"),
    (r"\bmr\.(?![A-Za-z])", "mister"),
    (r"\bmrs\.(?![A-Za-z])", "missus"),
    (r"\bms\.(?![A-Za-z])", "miss"),
    (r"\bprof\.(?![A-Za-z])", "professor"),
    (r"\bsr\.(?![A-Za-z])", "senior"),
    (r"\bjr\.(?![A-Za-z])", "junior"),
    (r"\bst\.(?![A-Za-z])", "saint"),
    (r"\bapprox\.(?![A-Za-z])", "approximately"),
    (r"\bapprox\b", "approximately"),
    (r"\bdept\.(?![A-Za-z])", "department"),
    (r"\bdept\b", "department"),
    (r"\bfig\.(?![A-Za-z])", "figure"),
    (r"\bvol\.(?![A-Za-z])", "volume"),
    (r"\brev\.(?![A-Za-z])", "reverend"),
    (r"\bhon\.(?![A-Za-z])", "honorable"),
    (r"\bcf\.(?![A-Za-z])", "compare"),
    (r"\bviz\.(?![A-Za-z])", "namely"),
    (r"\bviz\b", "namely"),
    (r"\bet al\.(?![A-Za-z])", "and others"),
    (r"\bet al\b", "and others"),
    (r"\bibid\.(?![A-Za-z])", "same source"),
    (r"\baka\.(?![A-Za-z])", "also known as"),
    (r"\baka\b", "also known as"),
    (r"\bw/(?![A-Za-z])", "with"),
    (r"\bw/o\b", "without"),
    (r"\bb/c\b", "because"),
    (r"\bthx\b", "thanks"),
    (r"\bpls\b", "please"),
    (r"\bplz\b", "please"),
    (r"\binfo\b", "information"),
    (r"\bmin\b", "minutes"),
    (r"\bsec\b", "seconds"),
    (r"\bhrs\b", "hours"),
    (r"\bhr\b", "hour"),
    (r"\bms\b", "milliseconds"),
    (r"\bpx\b", "pixels"),
    (r"\bkb\b", "kilobytes"),
    (r"\bmb\b", "megabytes"),
    (r"\bgb\b", "gigabytes"),
    (r"\btb\b", "terabytes"),
    (r"\bcm\b", "centimeters"),
    (r"\bmm\b", "millimeters"),
    (r"\bkm\b", "kilometers"),
    (r"\bkg\b", "kilograms"),
]

_SYMBOL_MAP = [
    ("&", " and "),
    ("%", " percent"),
    ("+", " plus "),
    ("=", " equals "),
    ("#", " number "),
    ("@", " at "),
    ("$", " dollars "),
    ("\u20ac", " euros "),
    ("\u00a3", " pounds "),
    ("\u00d7", " times "),
    ("\u00f7", " divided by "),
    ("\u00b0", " degrees "),
    (">=", " greater than or equal to "),
    ("<=", " less than or equal to "),
    ("\u2260", " not equal to "),
    ("\u2192", " to "),
    ("\u2190", " from "),
    ("\u2248", " approximately "),
    ("\u221e", " infinity "),
    ("\u00a9", " copyright "),
    ("\u00ae", " registered trademark "),
    ("\u2122", " trademark "),
]


def _normalize_for_speech(text):
    """Turn hard-to-pronounce tokens into spoken words."""

    if not text:
        return text

    result = str(text)

    # Symbols first, so "&" becomes "and" before abbreviation pass.
    for symbol, spoken in _SYMBOL_MAP:
        result = result.replace(symbol, spoken)

    # "No." means "number" only when followed by a digit.
    result = re.sub(r"\bno\.\s*(\d)", r"number \1", result, flags=re.IGNORECASE)

    # Abbreviations: case-insensitive, whole word.
    for pattern, spoken in _ABBREVIATION_MAP:
        result = re.sub(pattern, spoken, result, flags=re.IGNORECASE)

    # Units attached to numbers: "5km" -> "5 kilometers" (spacing).
    result = re.sub(r"(\d)(km|kg|cm|mm|mb|gb|tb|ms|min|sec|hr|hrs|px)\b",
                    lambda m: m.group(1) + " " + m.group(2), result,
                    flags=re.IGNORECASE)

    # Avoid doubled conjunctions introduced by "&" next to an expansion.
    result = re.sub(r"\band\s+and\b", "and", result, flags=re.IGNORECASE)
    result = re.sub(r"\bor\s+or\b", "or", result, flags=re.IGNORECASE)

    # Collapse any double spaces we may have introduced.
    result = re.sub(r"\s+", " ", result)

    return result

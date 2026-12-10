"""Parse shell-style file commands into background jobs.

Supports the everyday shell forms without running a shell:

    echo hello > file.txt
    echo hello >> file.txt
    printf hello > file.txt
    cat > file.txt <<'EOF'
    ...
    EOF
    tee -a file.txt <<'EOF'
    ...
    EOF
    mkdir -p folder
    touch file.txt
    sed -i 's/old/new/g' file.txt

Paths may use ~, $HOME, $USERPROFILE or %USERPROFILE%. Everything still
goes through the normal file permissions, so protected locations stay blocked
and existing files are never overwritten by a write.
"""

import re
from pathlib import Path


def _shell_unquote(text):
    """Remove one pair of matching quotes around a shell word."""

    text = text.strip()

    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]

    return text


def _replace_shell_variable(text, variable, replacement):
    """Replace a shell variable only when a path separator follows it."""

    pieces = []
    index = 0
    backslash = chr(92)

    while True:
        found = text.find(variable, index)

        if found == -1:
            pieces.append(text[index:])
            break

        end = found + len(variable)
        following = text[end:end + 1]

        if following == "" or following in ("/", backslash):
            pieces.append(text[index:found])
            pieces.append(replacement)
            index = end
        else:
            pieces.append(text[index:found + len(variable)])
            index = found + len(variable)

    return "".join(pieces)


def _expand_shell_path(text):
    """Expand ~, $HOME and %USERPROFILE% in a shell target path."""

    text = _shell_unquote(text.strip())
    home = str(Path.home())
    backslash = chr(92)

    if text == "~":
        return home

    if text.startswith("~/") or text.startswith("~" + backslash):
        return home + text[1:]

    for variable in ("$HOME", "$USERPROFILE", "%USERPROFILE%"):
        text = _replace_shell_variable(text, variable, home)

    return text


def _split_shell_redirect(text):
    """Split 'echo hi > file' into left, operator and target.

    Quotes are respected so a '>' inside a quoted string is not a redirect.
    """

    quote = None
    escaped = False

    for index, character in enumerate(text):
        if escaped:
            escaped = False
            continue

        if character == chr(92) and quote != "'":
            escaped = True
            continue

        if quote is not None:
            if character == quote:
                quote = None
            continue

        if character in ("'", '"'):
            quote = character
            continue

        if character == ">":
            if index + 1 < len(text) and text[index + 1] == ">":
                return text[:index], ">>", text[index + 2:]

            return text[:index], ">", text[index + 1:]

    return None


def _shell_payload(left):
    """Return (content, forced action) for echo/printf/tee left-hand side."""

    words = left.strip().split(None, 1)

    if not words:
        return None

    command = words[0].lower()
    rest = words[1] if len(words) > 1 else ""

    if command not in ("echo", "printf", "tee"):
        return None

    if command == "tee":
        flags = []

        while rest.startswith("-"):
            flag, _, rest = rest.partition(" ")
            flags.append(flag)
            rest = rest.lstrip()

        if any(flag in ("-a", "--append") for flag in flags):
            return _shell_unquote(rest), "append"

        return _shell_unquote(rest), "write"

    if command == "echo":
        while rest.startswith("-"):
            flag, _, rest = rest.partition(" ")

            if flag.lower().lstrip("-") not in ("n", "e", "E"):
                return None

            rest = rest.lstrip()

        # echo adds a newline, exactly like the shell.
        return _shell_unquote(rest) + "\n", None

    return _shell_unquote(rest), None


def _shell_split_words(text):
    """Split a shell command into words, keeping quoted text whole."""

    words = []
    current = []
    quote = None

    for character in text:
        if quote is not None:
            if character == quote:
                quote = None
            else:
                current.append(character)
            continue

        if character in ("'", '"'):
            quote = character
            continue

        if character.isspace():
            if current:
                words.append("".join(current))
                current = []
            continue

        current.append(character)

    if current:
        words.append("".join(current))

    return words


def _parse_sed_command(message):
    """Parse 'sed -i ... file' into a background sed job, or None."""

    words = _shell_split_words(message)

    if not words or words[0].lower() != "sed":
        return None

    inplace = any(
        word in ("-i", "--in-place")
        or (word.startswith("-i") and word != "-i")
        for word in words[1:]
    )

    if not inplace:
        return None

    non_options = [word for word in words[1:] if not word.startswith("-")]

    if len(non_options) < 2:
        return None

    target = non_options[-1]
    expressions = non_options[:-1]

    if not target or not expressions:
        return None

    return {
        "action": "sed",
        "path": _expand_shell_path(target),
        "sed_expressions": expressions,
    }


def parse_shell_command(text):
    """Parse a shell-style file command into a background job, or None."""

    message = str(text or "").strip()

    if not message:
        return None

    sed_job = _parse_sed_command(message)

    if sed_job is not None:
        return sed_job

    lines = message.splitlines()
    first = lines[0] if lines else ""

    heredoc = re.match(
        r"^\s*(?P<command>cat|tee)\s*(?P<append>-a\s+)?>\s*"
        r"(?P<target>.+?)\s*<<\s*"
        r"(?P<delim>['\"]?(?P<name>[A-Za-z_]\w*)['\"]?)\s*$",
        first,
        re.IGNORECASE,
    )

    if heredoc is not None:
        delimiter = heredoc.group("name")

        try:
            end = next(
                index
                for index in range(1, len(lines))
                if lines[index].strip() == delimiter
            )
        except StopIteration:
            return None

        if end != len(lines) - 1:
            return None

        body = "\n".join(lines[1:end])

        return {
            "action": "append" if heredoc.group("append") else "write",
            "path": _expand_shell_path(heredoc.group("target")),
            "content": body + "\n" if body else "",
        }

    split = _split_shell_redirect(message)

    if split is not None:
        left, operator, target = split
        payload = _shell_payload(left)

        if payload is None:
            return None

        content, forced_action = payload

        if forced_action == "append" or operator == ">>":
            action = "append"
        else:
            action = "write"

        return {
            "action": action,
            "path": _expand_shell_path(target),
            "content": content or "",
        }

    plain = re.match(
        r"^\s*(?P<command>mkdir|touch)\b(?P<rest>.*)$",
        message,
        re.IGNORECASE,
    )

    if plain is not None:
        command = plain.group("command").lower()
        rest = plain.group("rest").strip()
        parents = False

        if command == "mkdir" and rest.startswith("-"):
            flag, _, rest = rest.partition(" ")

            if flag in ("-p", "--parents"):
                parents = True
            else:
                return None

        target = _expand_shell_path(rest)

        if not target:
            return None

        if command == "touch":
            return {
                "action": "write",
                "path": target,
                "content": "",
            }

        return {
            "action": "mkdir",
            "path": target,
            "parents": parents,
        }

    return None
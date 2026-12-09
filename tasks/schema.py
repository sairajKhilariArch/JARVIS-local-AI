"""
The allowlist of actions JARVIS may run from a natural-language request.

Every action has a fixed name, fixed parameter names, and parameter types.
Anything not in ACTIONS is refused, so a model answer can never become a new
capability.
"""

from dataclasses import dataclass, field


class TaskError(Exception):
    """A request cannot be done, or a model answer is not usable."""


class NeedsClarification(TaskError):
    """A parameter is missing or wrong; the question is the message."""


PREFIX = "(?:the\\s+|my\\s+)?"


@dataclass(frozen=True)
class ActionSpec:
    name: str
    description: str
    required: tuple = ()
    optional: tuple = ()
    kinds: dict = field(default_factory=dict)
    confirm: bool = False
    question: str = "Please give me more detail."


def _spec(*args, **kwargs):
    return ActionSpec(*args, **kwargs)


ACTIONS = {
    # applications and websites
    "open_app": _spec(
        "open_app",
        "Open an installed application by name.",
        required=("name",),
        question="Which application should I open?",
    ),
    "open_website": _spec(
        "open_website",
        "Open a website in the default browser.",
        required=("address",),
        question="Which website should I open?",
    ),
    # files
    "search_files": _spec(
        "search_files",
        "Find files by name or type in the allowed folders.",
        optional=("name", "extensions", "folder"),
        kinds={"extensions": "extensions"},
        question="Which files should I look for?",
    ),
    "list_folder": _spec(
        "list_folder",
        "List the files and folders inside an allowed folder.",
        optional=("folder",),
    ),
    "open_file": _spec(
        "open_file",
        "Open one existing file or folder.",
        required=("name",),
        question="Which file should I open?",
    ),
    "create_folder": _spec(
        "create_folder",
        "Create a new folder inside an allowed folder.",
        required=("name",),
        optional=("folder",),
        question="What should the new folder be called?",
    ),
    # clipboard
    "read_clipboard": _spec("read_clipboard", "Read the text on the clipboard."),
    "write_clipboard": _spec(
        "write_clipboard",
        "Put text on the clipboard.",
        required=("text",),
        question="What text should I copy?",
    ),
    "clear_clipboard": _spec(
        "clear_clipboard",
        "Clear the clipboard.",
        confirm=True,
    ),
    # windows
    "list_windows": _spec("list_windows", "List the open windows."),
    "focus_window": _spec(
        "focus_window",
        "Bring a window to the front.",
        required=("query",),
        question="Which window should I switch to?",
    ),
    "minimize_window": _spec(
        "minimize_window",
        "Minimize a window.",
        required=("query",),
        question="Which window should I minimize?",
    ),
    "maximize_window": _spec(
        "maximize_window",
        "Maximize a window.",
        required=("query",),
        question="Which window should I maximize?",
    ),
    "close_window": _spec(
        "close_window",
        "Close a window after the user confirms.",
        required=("query",),
        confirm=True,
        question="Which window should I close?",
    ),
    # sound and screen
    "volume_get": _spec("volume_get", "Report the volume level."),
    "volume_set": _spec(
        "volume_set",
        "Set the volume to a percentage.",
        required=("percent",),
        kinds={"percent": "percent"},
        question="What volume percentage do you want?",
    ),
    "volume_change": _spec(
        "volume_change",
        "Raise or lower the volume by a percentage.",
        required=("delta",),
        kinds={"delta": "delta"},
        question="How much should I change the volume?",
    ),
    "mute": _spec("mute", "Mute the audio."),
    "unmute": _spec("unmute", "Unmute the audio."),
    "brightness_get": _spec("brightness_get", "Report the screen brightness."),
    "brightness_set": _spec(
        "brightness_set",
        "Set the screen brightness to a percentage.",
        required=("percent",),
        kinds={"percent": "percent"},
        question="What brightness percentage do you want?",
    ),
    "brightness_change": _spec(
        "brightness_change",
        "Raise or lower the screen brightness by a percentage.",
        required=("delta",),
        kinds={"delta": "delta"},
        question="How much should I change the brightness?",
    ),
    # read-only system information
    "system_status": _spec("system_status", "Report the system status."),
    "cpu_status": _spec("cpu_status", "Report CPU usage."),
    "memory_status": _spec("memory_status", "Report RAM usage."),
    "gpu_status": _spec("gpu_status", "Report GPU usage and memory."),
    "battery_status": _spec("battery_status", "Report the battery state."),
    "temperatures": _spec("temperatures", "Report hardware temperatures."),
}


def action_spec(name):
    spec = ACTIONS.get(str(name or "").strip().lower())

    if spec is None:
        raise TaskError("I cannot do that yet.")

    return spec


def _clean_text(value, name, question):
    if not isinstance(value, (str, int, float)):
        raise NeedsClarification(question)

    text = str(value).strip().strip(" .\"'")

    if not text:
        raise NeedsClarification(question)

    if len(text) > 300 or any(character in text for character in "\r\n"):
        raise NeedsClarification(question)

    return text


def _clean_number(value, name, question, low, high):
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise NeedsClarification(question)

    if number < low or number > high:
        raise NeedsClarification(question)

    return number


VAGUE_WINDOW_QUERIES = frozenset((
    "that window", "this window", "the window", "a window", "window",
    "it", "that app", "this app", "the app", "that", "this",
))


def validate_parameters(spec, parameters):
    """Checked parameters for one action, or NeedsClarification."""

    if parameters is None:
        parameters = {}

    if not isinstance(parameters, dict):
        raise TaskError("I could not understand those details.")

    allowed = set(spec.required) | set(spec.optional)
    unknown = set(parameters) - allowed

    if unknown:
        raise TaskError("I could not understand those details.")

    cleaned = {}

    for name in allowed:
        if name not in parameters:
            continue

        value = parameters[name]
        kind = spec.kinds.get(name, "text")

        if kind == "percent":
            cleaned[name] = _clean_number(value, name, spec.question, 0, 100)
        elif kind == "delta":
            number = _clean_number(value, name, spec.question, -100, 100)

            if number == 0:
                raise NeedsClarification(spec.question)

            cleaned[name] = number
        elif kind == "extensions":
            cleaned[name] = _clean_extensions(value, spec.question)
        else:
            cleaned[name] = _clean_text(value, name, spec.question)

    for name in spec.required:
        if name not in cleaned:
            raise NeedsClarification(spec.question)

    query = cleaned.get("query")

    if query and spec.name.endswith("_window"):
        if query.lower() in VAGUE_WINDOW_QUERIES:
            raise NeedsClarification("Which window do you mean?")

    return cleaned


def _clean_extensions(value, question):
    if isinstance(value, (list, tuple)):
        parts = value
    else:
        parts = str(value or "").replace(",", " ").split()

    cleaned = []

    for part in parts:
        text = str(part).strip().lstrip(".").lower()

        if not text.isalpha() or len(text) > 8:
            raise NeedsClarification(question)

        cleaned.append(text)

    if not cleaned:
        raise NeedsClarification(question)

    return tuple(cleaned)


def action_catalog():
    """A short catalog for the model prompt."""

    lines = []

    for spec in ACTIONS.values():
        parameters = list(spec.required) + [
            f"{name}?" for name in spec.optional
        ]
        detail = f" ({', '.join(parameters)})" if parameters else ""

        lines.append(f"- {spec.name}{detail}: {spec.description}")

    return "\n".join(lines)

"""Tool definitions and argument validation for the v1 tool set."""

import os
import re
from dataclasses import dataclass
from urllib.parse import urlparse


AUTOMATIC = "automatic"
CONFIRM = "confirm"
NEVER = "never"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    arguments: dict
    risk: str = AUTOMATIC


TOOLS = {
    "open_app": ToolSpec(
        "open_app",
        "Open one allowlisted application by name.",
        {"name": "string"},
    ),
    "open_url": ToolSpec(
        "open_url",
        "Open one http or https address in Brave, or the default browser.",
        {"url": "string"},
    ),
    "youtube_search": ToolSpec(
        "youtube_search",
        "Search YouTube. The body builds the URL from the query.",
        {"query": "string"},
    ),
    "web_search": ToolSpec(
        "web_search",
        "Search the web. The body builds the URL from the query.",
        {"query": "string"},
    ),
    "open_folder": ToolSpec(
        "open_folder",
        "Open one folder from the fixed folder map.",
        {"folder": "string"},
    ),
    "list_folder": ToolSpec(
        "list_folder",
        "List names in one folder from the fixed folder map.",
        {"folder": "string"},
    ),
    "read_text_file": ToolSpec(
        "read_text_file",
        "Read a text file inside one fixed folder.",
        {"folder": "string", "name": "string"},
    ),
    "system_info": ToolSpec(
        "system_info",
        "Read basic operating-system information.",
        {},
    ),
    "wait": ToolSpec(
        "wait",
        "Wait for a whole number of seconds, at most 10.",
        {"seconds": "integer"},
    ),
    "close_app": ToolSpec(
        "close_app",
        "Close one allowlisted application. The user must confirm.",
        {"name": "string"},
        risk=CONFIRM,
    ),
}

FORBIDDEN = {
    "delete", "move", "rename", "install", "shell", "command", "execute",
    "run", "powershell", "cmd", "bash",
}

SEARCH_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "google.com",
    "www.google.com",
}


class ValidationError(ValueError):
    pass


def tool_prompt():
    lines = []

    for spec in TOOLS.values():
        args = ", ".join(
            f"{name}: {kind}" for name, kind in spec.arguments.items()
        )
        lines.append(
            f"- {spec.name}({args}) [{spec.risk}]: {spec.description}"
        )

    return "\n".join(lines)


def _check_string(value, name, allow_empty=False):
    if not isinstance(value, str):
        raise ValidationError(f"'{name}' must be text.")
    text = value.strip()
    if not allow_empty and not text:
        raise ValidationError(f"'{name}' must not be empty.")
    return text


def _check_query(value):
    text = _check_string(value, "query")
    lowered = text.lower()
    if "http://" in lowered or "https://" in lowered:
        raise ValidationError(
            "Give only the search words, not a web address."
        )
    return text


def _check_app(value, apps):
    name = _check_string(value, "name").lower().replace("_", " ")
    allowed = {str(item).lower().replace("_", " ") for item in apps}
    if name not in allowed:
        raise ValidationError(
            "That app is not in the allowlist. Allowed apps: "
            + ", ".join(sorted(allowed))
        )
    return name


def _check_folder(value, folders):
    name = _check_string(value, "folder").lower()
    if name not in folders:
        raise ValidationError(
            "That folder is not in the fixed folder map. Allowed: "
            + ", ".join(sorted(folders))
        )
    return name


def _check_file_name(value):
    name = _check_string(value, "name")
    if (
        name in {".", ".."}
        or ".." in name
        or "/" in name
        or "\\" in name
        or re.match(r"^[A-Za-z]:", name)
    ):
        raise ValidationError("Use only a file name inside the fixed folder.")
    return name


def validate_call(tool, args, config):
    name = str(tool or "").strip()

    if name in FORBIDDEN:
        raise ValidationError(f"Tool '{name}' is never allowed.")

    spec = TOOLS.get(name)

    if spec is None:
        raise ValidationError(f"Unknown tool '{name}'.")

    if not isinstance(args, dict):
        raise ValidationError("Tool arguments must be a JSON object.")

    expected = set(spec.arguments)
    unknown = set(args) - expected

    if unknown:
        raise ValidationError(
            "Unknown argument(s): " + ", ".join(sorted(unknown))
        )

    apps = config.get("apps", {}).get("allowed", [])
    folders = config.get("folders", {})
    platform = "windows" if os.name == "nt" else "linux"
    folder_names = {
        key for key, value in folders.items()
        if isinstance(value, str) and key != platform
    }

    if name == "open_app":
        return {"name": _check_app(args.get("name"), apps)}

    if name == "close_app":
        return {"name": _check_app(args.get("name"), apps)}

    if name == "open_url":
        url = _check_string(args.get("url"), "url")
        if "\\" in url:
            raise ValidationError("Backslash paths are not web addresses.")
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValidationError("Only http or https addresses are allowed.")
        if parsed.hostname in SEARCH_HOSTS:
            raise ValidationError(
                "Use youtube_search or web_search with query text."
            )
        return {"url": url}

    if name in {"youtube_search", "web_search"}:
        if "url" in args:
            raise ValidationError("Use query text, not a URL.")
        return {"query": _check_query(args.get("query"))}

    if name in {"open_folder", "list_folder"}:
        return {"folder": _check_folder(args.get("folder"), folder_names)}

    if name == "read_text_file":
        return {
            "folder": _check_folder(args.get("folder"), folder_names),
            "name": _check_file_name(args.get("name")),
        }

    if name == "system_info":
        return {}

    if name == "wait":
        seconds = args.get("seconds")
        if isinstance(seconds, bool) or not isinstance(seconds, int):
            raise ValidationError("'seconds' must be a whole number.")
        if seconds < 0 or seconds > 10:
            raise ValidationError("'seconds' must be between 0 and 10.")
        return {"seconds": seconds}

    raise ValidationError(f"Unknown tool '{name}'.")

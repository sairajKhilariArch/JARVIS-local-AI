"""The one version source. Read version.txt at the project root."""

from pathlib import Path

from config.settings import PROJECT_ROOT

_VERSION_FILE = PROJECT_ROOT / "version.txt"


def _read_version():
    try:
        text = _VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return "2.0.0"
    parts = text.split(".")
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        return text
    return "2.0.0"


APP_VERSION = _read_version()

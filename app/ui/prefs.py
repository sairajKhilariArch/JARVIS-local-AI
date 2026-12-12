"""
Small user preferences for the desktop interface.

Only interface choices live here. Assistant permissions stay in
config/settings.py.
"""

import json
from pathlib import Path

from config.settings import PROJECT_ROOT


DEFAULT_PATH = PROJECT_ROOT / "memory" / "ui_preferences.json"

DEFAULTS = {
    "theme": "studio",
    "model": None,
    "temperature": None,
    "max_tokens": None,
    "voice_mode": "text_voice",
    "wake_word": False,
    "animations": True,
    "sidebar": True,
    "right_panel": True,
    "workspace_mode": "Chat",
    "rail_section": "chat",
    "context_tab": "task",
    "code_open_files": [],
    "code_active_file": None,
    "prompt_mode": "Build",
    "onboard_message": False,
    "onboard_voice": False,
    "onboard_settings": False,
    "onboard_pin": False,
    # None means "use config/settings.py". A saved value applies on start.
    "language": None,
    "microphone": None,
    "computer_control": None,
    "screen_capture": None,
    "confirm_destructive": None,
}

VOICE_MODES = {
    "text": "Text only",
    "text_voice": "Text + voice",
    "voice": "Voice replies only",
}


class Preferences:

    def __init__(self, path=None):

        self.path = Path(path) if path is not None else DEFAULT_PATH
        self.values = dict(DEFAULTS)
        self._load()

    def _load(self):

        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}

        if isinstance(data, dict):
            for key in DEFAULTS:
                if key in data:
                    self.values[key] = data[key]

        if self.values.get("voice_mode") not in VOICE_MODES:
            self.values["voice_mode"] = DEFAULTS["voice_mode"]

    def save(self):

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.values, indent=2), encoding="utf-8"
            )
        except OSError:
            pass

    def get(self, key, fallback=None):
        return self.values.get(key, fallback)

    def set(self, key, value, save=True):
        self.values[key] = value

        if save:
            self.save()

        return value

    @property
    def voice_mode(self):
        return self.values.get("voice_mode", DEFAULTS["voice_mode"])

    def speaks(self, source="text"):
        """True when a reply from this source should be spoken."""

        mode = self.voice_mode

        if mode == "text":
            return False

        if mode == "voice":
            return source == "voice"

        return True

    def allows_voice_output(self):
        return self.voice_mode != "text"

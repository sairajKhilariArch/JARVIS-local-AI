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
    "theme": "OpenCode",
    "model": None,
    "temperature": None,
    "max_tokens": None,
    # AI provider selection and FreeLLMAPI settings. The API key is never
    # stored here; it lives in the OS credential store.
    "llm_provider": "lmstudio",
    "freellmapi_base_url": "",
    "freellmapi_model": "auto",
    "voice_mode": "text_voice",
    "voice_choices": {},
    "wake_word": False,
    "animations": True,
    "sidebar": True,
    "right_panel": True,
    "workspace_mode": "Chat",
    "nav_section": "chat",
    "context_tab": "task",
    "code_root": None,
    "prompt_mode": "Build",
    "workspace_page": "Chat",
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
    # Floating HUD (see app/ui/hud_window.py).
    "hud_enabled": True,
    "hud_always_on_top": True,
    "hud_shortcut": "Ctrl+Shift+H",
    "hud_launch_on_start": False,
    "hud_position": None,
    "hud_size": None,
    "hud_transparency": 95,
    "hud_show_activity": True,
    "hud_notifications": True,
    "hud_voice": True,
    "hud_screen_permission": False,
    "hud_collapsed": False,
    # Code Studio editor choices (real settings, saved as typed).
    "code_editor": {
        "font_size": 12,
        "tab_size": 4,
        "spaces": True,
        "word_wrap": False,
        "auto_save": False,
        "line_numbers": True,
    },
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

        # Clean bad saved values. The app must still start after a
        # hand-edited or damaged file. Unknown keys are dropped on save.
        theme = self.values.get("theme")
        if not isinstance(theme, str) or not theme.strip():
            self.values["theme"] = DEFAULTS["theme"]

        if not isinstance(self.values.get("voice_choices"), dict):
            self.values["voice_choices"] = {}

        for key in ("animations", "sidebar", "right_panel", "wake_word",
                    "hud_enabled", "hud_always_on_top", "hud_launch_on_start",
                    "hud_show_activity", "hud_notifications", "hud_voice",
                    "hud_screen_permission", "hud_collapsed"):
            if not isinstance(self.values.get(key), bool):
                self.values[key] = DEFAULTS[key]

        # HUD shortcut must be usable text; bad value falls back.
        shortcut = self.values.get("hud_shortcut")
        if not isinstance(shortcut, str) or not shortcut.strip():
            self.values["hud_shortcut"] = DEFAULTS["hud_shortcut"]
        else:
            self.values["hud_shortcut"] = shortcut.strip()

        transparency = self.values.get("hud_transparency")
        if (not isinstance(transparency, (int, float))
                or isinstance(transparency, bool)):
            self.values["hud_transparency"] = DEFAULTS["hud_transparency"]
        else:
            self.values["hud_transparency"] = max(
                40, min(100, int(transparency))
            )

        for key in ("hud_position", "hud_size"):
            value = self.values.get(key)
            if value is not None:
                ok = (
                    isinstance(value, (list, tuple))
                    and len(value) == 2
                    and all(isinstance(v, int) and not isinstance(v, bool)
                            for v in value)
                )
                if ok and key == "hud_size":
                    # Impossible sizes are corrupt; use default size.
                    if value[0] < 320 or value[1] < 178:
                        ok = False
                if not ok:
                    self.values[key] = None

        if self.values.get("workspace_mode") not in ("Chat", "Code"):
            self.values["workspace_mode"] = DEFAULTS["workspace_mode"]

        if self.values.get("workspace_page") not in ("Chat", "Code", "Details"):
            self.values["workspace_page"] = self.values["workspace_mode"]

        if self.values.get("prompt_mode") not in (
            "Build", "Plan", "Mission", "Skills",
        ):
            self.values["prompt_mode"] = DEFAULTS["prompt_mode"]

        if self.values.get("llm_provider") not in ("lmstudio", "freellmapi"):
            self.values["llm_provider"] = DEFAULTS["llm_provider"]

        base_url = self.values.get("freellmapi_base_url")
        if not isinstance(base_url, str):
            self.values["freellmapi_base_url"] = ""
        else:
            self.values["freellmapi_base_url"] = base_url.strip()

        free_model = self.values.get("freellmapi_model")
        if not isinstance(free_model, str) or not free_model.strip():
            self.values["freellmapi_model"] = DEFAULTS["freellmapi_model"]
        else:
            self.values["freellmapi_model"] = free_model.strip()

        model = self.values.get("model")
        if model is not None and (not isinstance(model, str) or not model.strip()):
            self.values["model"] = None

        temperature = self.values.get("temperature")
        if temperature is not None and not isinstance(
            temperature, (int, float)
        ):
            self.values["temperature"] = None

        max_tokens = self.values.get("max_tokens")
        if max_tokens is not None and (
            not isinstance(max_tokens, int) or isinstance(max_tokens, bool)
        ):
            self.values["max_tokens"] = None

        microphone = self.values.get("microphone")
        if microphone is not None and (
            not isinstance(microphone, int)
            or isinstance(microphone, bool)
            or microphone < 0
        ):
            self.values["microphone"] = None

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

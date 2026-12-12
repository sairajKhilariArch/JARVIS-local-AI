"""
Voice selection for multilingual speech.

This module only decides which local Piper model speaks which language. It
does not synthesise or play audio, so it can be tested without a model.
"""

from pathlib import Path

from config.settings import Settings
from speech.languages import language_name, resolve_language


class VoiceSelectionError(Exception):
    """No usable voice model was found for a language."""


class VoiceRegistry:
    """The Piper voice file for each language, with a fallback chain."""

    def __init__(
        self, voices=None, fallbacks=None, default_language=None, choices=None
    ):

        self.voices = dict(
            voices if voices is not None else Settings.PIPER_VOICE_PATHS
        )
        self.choices = dict(
            choices
            if choices is not None
            else getattr(Settings, "PIPER_VOICE_CHOICES", {})
        )
        self.fallbacks = dict(
            fallbacks if fallbacks is not None
            else Settings.PIPER_VOICE_FALLBACKS
        )
        self.default_language = (
            default_language
            if default_language is not None
            else Settings.DEFAULT_REPLY_LANGUAGE
        )

    # ------------------------------------------------------------------

    def path_for(self, language):
        """The configured path for one language, or None when it is missing."""

        code = resolve_language(language)

        if code is None:
            return None

        configured = self.voices.get(code)
        choice = self.choices.get(code)
        catalog = getattr(Settings, "PIPER_VOICES", {})

        catalog_paths = {
            Path(info.get("path"))
            for info in catalog.values()
            if info.get("language") == code and info.get("path")
        }

        # The configured path is a known catalog voice (the normal app
        # case): the picked voice wins.
        if configured and Path(configured) in catalog_paths:
            if choice and choice in catalog:
                picked = catalog[choice].get("path")

                if picked:
                    return Path(picked)

            return Path(configured)

        # A custom path (for example a test file) always wins.
        if configured:
            return Path(configured)

        # No path for this language: the fallback chain decides.
        return None

    def set_choice(self, language, voice_id):
        """Pick one voice for a language. Returns False for a bad id."""

        code = resolve_language(language)
        catalog = getattr(Settings, "PIPER_VOICES", {})

        if code is None or voice_id not in catalog:
            return False

        if catalog[voice_id].get("language") != code:
            return False

        self.choices[code] = voice_id
        Settings.PIPER_VOICE_CHOICES[code] = voice_id

        return True

    def choice_for(self, language):
        """The picked voice id for a language, or None."""

        code = resolve_language(language)

        return self.choices.get(code) if code else None

    def voice_for_file(self, filename):
        """The catalog id whose model file has this exact name, or None."""

        stem = Path(str(filename))
        catalog = getattr(Settings, "PIPER_VOICES", {})

        for voice_id, info in catalog.items():
            path = info.get("path")
            if path and Path(path).name == stem.name:
                return voice_id

        return None

    def installed_voices(self):
        """Every catalog voice with a real file, in catalog order."""

        catalog = getattr(Settings, "PIPER_VOICES", {})
        installed = {}

        for voice_id, info in catalog.items():
            path = info.get("path")
            if path and Path(path).is_file():
                installed[voice_id] = info

        return installed

    def exists(self, language):
        path = self.path_for(language)

        return bool(path and path.is_file())

    def available(self):
        """Language code -> existing model path."""

        return {
            code: Path(path)
            for code, path in self.voices.items()
            if path and Path(path).is_file()
        }

    def languages(self):
        """Spoken names of the languages that have a real model file."""

        return [language_name(code) for code in self.available()]

    # ------------------------------------------------------------------

    def resolve(self, language=None):
        """
        (language code, model path) for a request.

        Raises VoiceSelectionError when no model exists at all, so the caller
        never pretends a language is spoken.
        """

        code = resolve_language(language) or resolve_language(
            self.default_language
        ) or "en"

        path = self.path_for(code)

        if path is not None and path.is_file():
            return code, path

        for fallback in self.fallbacks.get(code, ()):
            candidate = self.path_for(fallback)

            if candidate is not None and candidate.is_file():
                return fallback, candidate

        available = self.languages()

        if available:
            raise VoiceSelectionError(
                f"There is no voice model for {language_name(code)}. "
                f"I have: {', '.join(available)}."
            )

        raise VoiceSelectionError(
            "I found no voice models. Please check the Piper model paths "
            "in config/settings.py."
        )

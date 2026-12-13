"""Turn any text into speech-ready text.

Ported as a helper agent around ``voice.speech_text``. It expands
abbreviations such as "e.g.", "etc.", "i.e.", converts symbols such
as "&" and "%", and strips markup, so Piper reads natural sentences.

    agent = TtsTextAgent()
    print(agent.normalize("Use e.g. & etc. in code: `x = 1`"))
"""

import re

from agents.base import Agent
from voice.speech_text import clean_speech_text, _normalize_for_speech


class TtsTextAgent(Agent):
    """Normalize text for text-to-speech."""

    name = "tts_text"
    description = (
        "Cleans and normalizes text for speech: expands abbreviations, "
        "converts symbols, removes markup, keeps code as one short line."
    )

    def __init__(self, manager=None, on_complete=None):
        self.manager = manager
        self.on_complete = on_complete
        self._running = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        self._running = True

    def stop(self):
        self._running = False

    @property
    def running(self):
        return self._running

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def normalize(self, text):
        return self.clean(text)

    def clean(self, text):
        return clean_speech_text(text)

    def normalize_tokens(self, text):
        return _normalize_for_speech(str(text or ""))

    def handle(self, text):
        """Reply with the speech-ready version, or None for other sentences."""
        message = str(text or "").strip()
        if not message:
            return None
        lowered = message.lower()
        triggers = (
            "speech text", "tts text", "make speakable", "clean for speech",
            "speech-ready", "pronounce", "normalize for speech",
        )
        if not any(t in lowered for t in triggers):
            return None
        # Remove the trigger phrase to get the payload.
        payload = message
        for t in triggers:
            payload = re.sub(re.escape(t), "", payload, flags=re.IGNORECASE)
        payload = payload.strip(" :.-")
        if not payload:
            return None
        cleaned = clean_speech_text(payload)
        if not cleaned:
            return "Nothing to speak."
        return f"Speech-ready text:\n{cleaned}"


# Backwards/alternate names.
SpeechTextAgent = TtsTextAgent
TtsAgent = TtsTextAgent
VoiceTextAgent = TtsTextAgent
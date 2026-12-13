"""
Speech Agent: the one front door for all spoken output.

JARVIS (the AI) decides what to say. This agent decides how it sounds.
It cleans the text, picks the language, loads one speech engine on
demand, speaks in the background through that engine, and stops at once
when asked. Whisper (hearing) stays where it is; this file is only
about speaking.

Engines sit behind a small shared interface (`SpeechEngine`). Piper is
the one working engine today and stays the fallback. A future engine
(VoxCPM2, Maya 2, ...) joins this registry only when it is written,
installed and tested. Nothing here claims an engine exists before that.

Streaming readiness: `SpeechStream` turns incoming text chunks into
complete sentences, in order, holding back incomplete text (including
an unfinished Markdown code fence) until it is whole. It is a tested
utility for later. The app still speaks only finished replies today,
so no live stream pretends to speak early.
"""

import re
import threading

from voice.speech_text import clean_speech_text


class SpeechEngine:
    """Shared interface every speech engine follows.

    An engine speaks already-cleaned text. Cleaning happens once, in
    the agent, so every engine hears the same natural sentences.
    """

    engine_id = "base"

    def languages(self):
        """Language codes this engine can speak, for example ["en"]."""
        return []

    def load(self):
        """Load the engine now. Raises on failure. Safe to call twice."""
        return True

    def unload(self):
        """Free what load() took. Safe when never loaded."""
        return True

    @property
    def loaded(self):
        return False

    def speak(self, text, language=None):
        """Speak cleaned text. True only when sound was played."""
        return False

    def stop(self):
        """Stop the sound playing now, if any."""
        return None

    def set_voice(self, language, voice_id):
        """Pick a voice for one language. False when not supported."""
        return False

    def preview_voice(self, language, voice_id):
        """Play one sample with a voice. False when not supported."""
        return False


class PiperEngine(SpeechEngine):
    """The existing Piper speaker behind the engine interface.

    Piper voice files load lazily, one per language, on first use.
    unload() drops the loaded voices, so memory is really freed.
    """

    engine_id = "piper"

    def __init__(self, speaker=None, speaker_factory=None):
        self._speaker = speaker
        self._speaker_factory = speaker_factory

    def _get_speaker(self):
        if self._speaker is None:
            if self._speaker_factory is not None:
                self._speaker = self._speaker_factory()
            else:
                from voice.speaker import Speaker

                self._speaker = Speaker()
        return self._speaker

    @property
    def speaker(self):
        """The wrapped speaker, or None before first use (no load yet)."""
        return self._speaker

    @property
    def loaded(self):
        speaker = self._speaker
        return bool(speaker is not None and getattr(speaker, "_voices", None))

    def languages(self):
        try:
            return list(self._get_speaker().registry.languages())
        except Exception:
            return []

    def load(self):
        self._get_speaker()
        return True

    def unload(self):
        speaker = self._speaker
        if speaker is None:
            return True
        try:
            speaker.stop()
        except Exception:
            pass
        voices = getattr(speaker, "_voices", None)
        if isinstance(voices, dict):
            voices.clear()
        return True

    def speak(self, text, language=None):
        return bool(self._get_speaker().speak(text, language=language))

    def stop(self):
        speaker = self._speaker
        if speaker is not None and hasattr(speaker, "stop"):
            speaker.stop()

    def set_voice(self, language, voice_id):
        speaker = self._get_speaker()
        if not hasattr(speaker, "set_voice"):
            return False
        return bool(speaker.set_voice(language, voice_id))

    def preview_voice(self, language, voice_id):
        speaker = self._get_speaker()
        if not hasattr(speaker, "preview_voice"):
            return False
        return bool(speaker.preview_voice(language, voice_id))


# ----------------------------------------------------------------------
# Streaming readiness: chunks in, complete sentences out, in order.
# ----------------------------------------------------------------------

_SENTENCE_END = re.compile(r"[.!?।…]+[\"')\]]*\s")


class SpeechStream:
    """Buffer for a future streamed reply.

    feed() returns the complete sentences that became whole. Text
    without an ending stays in the buffer, so a half sentence or an
    open code fence is never spoken. Emitted sentences are removed
    from the buffer, so nothing can be spoken twice from one stream.
    flush() ends the stream and returns what is left, cleaned.
    """

    def __init__(self):
        self._buffer = ""

    def feed(self, chunk):
        self._buffer += str(chunk or "")
        sentences = []
        while True:
            match = _SENTENCE_END.search(self._buffer)
            if match is None:
                break
            end = match.end()
            raw = self._buffer[:end]
            self._buffer = self._buffer[end:]
            cleaned = clean_speech_text(raw)
            if cleaned:
                sentences.append(cleaned)
        return sentences

    def flush(self):
        cleaned = clean_speech_text(self._buffer)
        self._buffer = ""
        return [cleaned] if cleaned else []

    @property
    def pending(self):
        return self._buffer


# ----------------------------------------------------------------------
# The agent itself.
# ----------------------------------------------------------------------

class SpeechAgent:
    """One agent, one active engine, shared by chat and HUD.

    The agent owns: text cleaning, language pass-through, lazy engine
    load, fallback to Piper on failure, the speaking flag, stop, and
    the last error text. VoiceService keeps the microphone and Whisper
    parts and calls this agent for every sound it makes.
    """

    def __init__(
        self,
        engine=None,
        engines=None,
        active_engine="piper",
        auto_fallback=True,
        speaker=None,
        speaker_factory=None,
    ):
        self._lock = threading.RLock()
        self._engines = dict(engines or {})
        if engine is not None:
            self._engines[engine.engine_id] = engine
        if speaker is not None or speaker_factory is not None:
            self._engines.setdefault(
                "piper", PiperEngine(speaker=speaker, speaker_factory=speaker_factory)
            )
        if "piper" not in self._engines:
            self._engines["piper"] = PiperEngine(speaker_factory=speaker_factory)
        self._active_id = active_engine if active_engine in self._engines else "piper"
        self.auto_fallback = bool(auto_fallback)
        self.enabled = True
        self._speaking = False
        self.last_error = ""

    # -- engine facts ---------------------------------------------------

    def available_engines(self):
        """Engines actually written and registered here. Piper today."""
        return sorted(self._engines)

    @property
    def active_engine_id(self):
        return self._active_id

    @property
    def engine(self):
        return self._engines[self._active_id]

    @property
    def speaking(self):
        with self._lock:
            return self._speaking

    @property
    def loaded(self):
        return bool(self.engine.loaded)

    def set_engine(self, engine_id):
        """Switch the active engine. False keeps the current engine.

        An unknown name is reported in last_error, never faked.
        """
        if engine_id in self._engines:
            with self._lock:
                self._active_id = engine_id
                self.last_error = ""
            return True
        self.last_error = f"No speech engine named {engine_id} is installed."
        return False

    def status(self):
        engine = self.engine
        return {
            "engine": self._active_id,
            "engines": self.available_engines(),
            "languages": engine.languages() if self.loaded else [],
            "loaded": self.loaded,
            "speaking": self.speaking,
            "enabled": self.enabled,
            "last_error": self.last_error,
        }

    # -- speaking ---------------------------------------------------------

    def speak(self, text, language=None):
        """Clean then speak one reply. True only when sound was played.

        The caller's text is never changed. On failure the active
        engine is marked with last_error and, when fallback is on,
        Piper gets its turn before False is returned.
        """
        if not self.enabled:
            self.last_error = "Speech is turned off."
            return False

        cleaned = clean_speech_text(text)
        if not cleaned:
            return False

        order = [self._active_id]
        if self.auto_fallback and self._active_id != "piper":
            order.append("piper")

        with self._lock:
            self._speaking = True
        try:
            for engine_id in order:
                engine = self._engines[engine_id]
                try:
                    engine.load()
                    if engine.speak(cleaned, language=language):
                        self.last_error = ""
                        return True
                    self.last_error = f"The {engine_id} engine made no sound."
                except Exception as error:
                    self.last_error = f"The {engine_id} engine failed: {error}"
            return False
        finally:
            with self._lock:
                self._speaking = False

    def stop(self):
        """Stop the current sound at once. True when speech was active."""
        was = self.speaking
        try:
            self.engine.stop()
        except Exception:
            pass
        with self._lock:
            self._speaking = False
        return was

    def unload(self):
        """Stop and free the active engine. Safe when never loaded."""
        self.stop()
        try:
            self.engine.unload()
        except Exception as error:
            self.last_error = f"Could not unload the engine: {error}"
            return False
        return True

    # -- voice choice and preview (delegated, honest False) ---------------

    def set_voice(self, language, voice_id):
        try:
            return bool(self.engine.set_voice(language, voice_id))
        except Exception as error:
            self.last_error = f"Could not set the voice: {error}"
            return False

    def preview_voice(self, language, voice_id):
        if not self.enabled:
            self.last_error = "Speech is turned off."
            return False
        try:
            return bool(self.engine.preview_voice(language, voice_id))
        except Exception as error:
            self.last_error = f"Could not preview the voice: {error}"
            return False

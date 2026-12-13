"""
Multilingual speech output through local Piper voices.

Voice selection lives in voice/voices.py. This file loads one voice per
language when it is first needed, writes the sentence to a WAV file, and
plays it with sounddevice, like the earlier English-only speaker did.
"""

import wave
from pathlib import Path

import soundfile as sf
import sounddevice as sd

from piper import PiperVoice

from config.settings import Settings
from language.detector import detect_language
from speech.languages import language_name
from voice.speech_text import clean_speech_text
from voice.voices import VoiceRegistry, VoiceSelectionError


def detect_text_language(text, fallback="en"):
    """The language of a reply, or the fallback when it is unclear."""

    detection = detect_language(text)

    if detection.needs_clarification:
        return fallback

    return detection.language


def play_wav(path):
    """Play one WAV file and wait until it ends."""

    audio, sample_rate = sf.read(str(path), dtype="float32")
    sd.play(audio, sample_rate)
    sd.wait()


class Speaker:
    """Speaks text in English, Hindi or Marathi."""

    def __init__(self, registry=None, voice_loader=None, player=None):

        self.registry = (
            registry if registry is not None else VoiceRegistry()
        )
        self.output_path = Path(Settings.TTS_OUTPUT_PATH)
        self._voice_loader = (
            voice_loader if voice_loader is not None else PiperVoice.load
        )
        self._player = player if player is not None else play_wav

        self._voices = {}
        self.last_language = None
        self.last_voice = None

        print(
            "JARVIS voice ready! Languages: "
            + (", ".join(self.registry.languages()) or "none found")
        )

    # ------------------------------------------------------------------

    def stop(self):
        """Stop the sound that is playing now, if any."""

        try:
            sd.stop()
        except Exception:
            pass

    def speak(self, text, language=None):
        """
        Speak one reply and return True when audio was played.

        `language` is "en", "hi", "mr" or a language name. When it is None,
        the language is read from the text.
        """

        text = clean_speech_text(text)

        if not text:
            return False

        if language is None:
            language = detect_text_language(
                text, self.registry.default_language
            )

        try:
            code, path = self.registry.resolve(language)
        except VoiceSelectionError as error:
            print(f"\nJARVIS cannot speak: {error}")
            return False

        requested = language_name(language)

        if code != _code(language):
            print(
                f"\nNo {requested} voice is installed; "
                f"using the {language_name(code)} voice."
            )

        print("JARVIS is speaking...")

        try:
            voice = self._voice(code, path)
        except Exception as error:
            print(f"\nI could not load the {language_name(code)} voice: {error}")
            return False

        try:
            self._synthesise(voice, str(text))
        except Exception as error:
            print(f"\nI could not make the speech: {error}")
            return False

        try:
            self._player(self.output_path)
        except Exception as error:
            print(f"\nI could not play the speech: {error}")
            return False

        self.last_language = code

        return True

    # ------------------------------------------------------------------

    def _voice(self, code, path):
        """One loaded voice per file path, loaded on first use."""

        key = str(path)

        if key in self._voices:
            return self._voices[key]

        if not Path(path).is_file():
            raise FileNotFoundError(str(path))

        voice = self._voice_loader(str(path))
        self._voices[key] = voice
        self.last_voice = key

        return voice

    def set_voice(self, language, voice_id):
        """Pick a different voice for one language. Returns True on success."""

        return self.registry.set_choice(language, voice_id)

    def preview_voice(self, language, voice_id, text=None):
        """
        Speak one sample with the given voice. The saved choice for the
        language does not change. Returns True when audio was played.
        """

        code_language = _code(language)
        catalog = getattr(Settings, "PIPER_VOICES", {})
        info = catalog.get(voice_id)

        if code_language is None or info is None:
            return False

        if info.get("language") != code_language:
            return False

        path = info.get("path")

        if not path or not Path(path).is_file():
            return False

        sample = str(text or "").strip() or {
            "en": "Hello! I am JARVIS. This is my voice.",
            "hi": "नमस्ते! मैं जार्विस हूँ। यह मेरी आवाज़ है।",
            "mr": "नमस्कार! मी जार्विस आहे. हा माझा आवाज आहे.",
        }.get(code_language, "Hello! I am JARVIS. This is my voice.")

        sample = clean_speech_text(sample)
        if not sample:
            return False
        try:
            voice = self._voice(code_language, Path(path))
            self._synthesise(voice, sample)
        except Exception as error:
            print(f"\nI could not preview that voice: {error}")
            return False

        try:
            self._player(self.output_path)
        except Exception as error:
            print(f"\nI could not play the preview: {error}")
            return False

        return True

    def _synthesise(self, voice, text):

        self.output_path.parent.mkdir(parents=True, exist_ok=True)

        with wave.open(str(self.output_path), "wb") as wav_file:
            voice.synthesize_wav(text, wav_file)


def _code(language):
    from speech.languages import resolve_language

    return resolve_language(language)


if __name__ == "__main__":

    speaker = Speaker()

    for language, sentence in (
        ("en", "Hello! I am JARVIS. My voice works in English."),
        ("hi", "नमस्ते! मैं जार्विस हूँ। मेरी आवाज़ हिंदी में काम करती है।"),
        ("mr", "नमस्कार! मी जार्विस आहे. माझा आवाज मराठीत चालतो."),
    ):
        print(f"\n{language_name(language)}:")
        print("played:", speaker.speak(sentence, language=language))

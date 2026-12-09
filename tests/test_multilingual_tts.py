"""
Multilingual text-to-speech tests.

The Piper voices and the sound output are faked, so these tests make no
sound. The real models are checked in the manual test described in the final
report.
"""

import io
import sys
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import Settings
from voice.speaker import Speaker, detect_text_language
from voice.voices import VoiceRegistry, VoiceSelectionError


class FakeVoice:
    """Writes a valid short WAV file instead of speaking."""

    def __init__(self, fail=False):
        self.fail = fail
        self.texts = []

    def synthesize_wav(self, text, wav_file):
        if self.fail:
            raise RuntimeError("synthesis failed")

        self.texts.append(text)

        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(22050)
        wav_file.writeframes(b"\x00\x00" * 200)


class VoiceTests(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.folder = Path(self._folder.name)

        self.paths = {}
        for code in ("en", "hi", "mr"):
            path = self.folder / f"{code}.onnx"
            path.write_bytes(b"model")
            self.paths[code] = path

        self.loaded = []
        self.played = []

    def tearDown(self):
        self._folder.cleanup()

    # ------------------------------------------------------------------

    def make_speaker(
        self,
        paths=None,
        fallbacks=None,
        loader=None,
        player=None,
        default="en",
    ):
        registry = VoiceRegistry(
            voices=paths if paths is not None else self.paths,
            fallbacks=fallbacks or {},
            default_language=default,
        )

        speaker = Speaker(
            registry=registry,
            voice_loader=loader or self.fake_loader,
            player=player or self.played.append,
        )
        speaker.output_path = self.folder / "out.wav"

        return speaker

    def fake_loader(self, path):
        self.loaded.append(path)

        return FakeVoice()

    def test_english_speaks(self):
        speaker = self.make_speaker()

        self.assertTrue(speaker.speak("Hello, I am JARVIS.", language="en"))
        self.assertEqual(self.loaded, [str(self.paths["en"])])
        self.assertEqual(len(self.played), 1)
        self.assertTrue(self.played[0].exists())

    def test_hindi_speaks(self):
        speaker = self.make_speaker()

        self.assertTrue(
            speaker.speak("नमस्ते, मैं जार्विस हूँ।", language="hi")
        )
        self.assertEqual(self.loaded, [str(self.paths["hi"])])

    def test_marathi_speaks(self):
        speaker = self.make_speaker()

        self.assertTrue(
            speaker.speak("नमस्कार, मी जार्विस आहे.", language="mr")
        )
        self.assertEqual(self.loaded, [str(self.paths["mr"])])

    def test_language_can_be_a_name(self):
        speaker = self.make_speaker()

        speaker.speak("hello", language="Hindi")

        self.assertEqual(self.loaded, [str(self.paths["hi"])])

    def test_voice_is_chosen_from_the_text(self):
        speaker = self.make_speaker()

        speaker.speak("What do you need?")

        self.assertEqual(self.loaded, [str(self.paths["en"])])

    def test_devanagari_text_uses_a_devanagari_voice(self):
        speaker = self.make_speaker()

        speaker.speak("मला Python बद्दल सांगा")

        self.assertEqual(self.loaded, [str(self.paths["mr"])])

    def test_switch_between_consecutive_responses(self):
        speaker = self.make_speaker()

        speaker.speak("Hello.", language="en")
        speaker.speak("नमस्ते।", language="hi")
        speaker.speak("नमस्कार.", language="mr")

        self.assertEqual(
            self.loaded,
            [str(self.paths["en"]), str(self.paths["hi"]),
             str(self.paths["mr"])],
        )
        self.assertEqual(speaker.last_language, "mr")

    def test_each_voice_is_loaded_once(self):
        speaker = self.make_speaker()

        speaker.speak("one", language="en")
        speaker.speak("two", language="en")
        speaker.speak("तीन", language="hi")
        speaker.speak("चार", language="hi")

        self.assertEqual(len(self.loaded), 2)

    def test_missing_hindi_model_falls_back(self):
        paths = dict(self.paths)
        del paths["hi"]
        speaker = self.make_speaker(
            paths={**paths, "hi": self.folder / "missing.onnx"},
            fallbacks={"hi": ("en",)},
        )

        buffer = io.StringIO()

        with redirect_stdout(buffer):
            result = speaker.speak("नमस्ते", language="hi")

        self.assertTrue(result)
        self.assertIn("No Hindi voice", buffer.getvalue())
        self.assertEqual(self.loaded, [str(self.paths["en"])])

    def test_missing_marathi_model_uses_hindi(self):
        speaker = self.make_speaker(
            paths={
                "en": self.paths["en"],
                "hi": self.paths["hi"],
                "mr": self.folder / "missing.onnx",
            },
            fallbacks={"mr": ("hi", "en")},
        )

        self.assertTrue(speaker.speak("नमस्कार", language="mr"))
        self.assertEqual(self.loaded, [str(self.paths["hi"])])

    def test_unknown_language_uses_the_default_voice(self):
        speaker = self.make_speaker()

        self.assertTrue(speaker.speak("bonjour", language="fr"))
        self.assertEqual(self.loaded, [str(self.paths["en"])])

    def test_no_voice_at_all_is_reported(self):
        speaker = self.make_speaker(
            paths={"en": self.folder / "none-en.onnx"},
        )

        buffer = io.StringIO()

        with redirect_stdout(buffer):
            result = speaker.speak("hello", language="en")

        self.assertFalse(result)
        self.assertEqual(self.played, [])
        self.assertIn("cannot speak", buffer.getvalue())

    def test_playback_error_is_reported(self):
        def broken_player(_path):
            raise OSError("no audio device")

        speaker = self.make_speaker(player=broken_player)

        buffer = io.StringIO()

        with redirect_stdout(buffer):
            result = speaker.speak("hello", language="en")

        self.assertFalse(result)
        self.assertIn("could not play", buffer.getvalue())

    def test_synthesis_error_is_reported(self):
        speaker = self.make_speaker(loader=lambda path: FakeVoice(fail=True))

        buffer = io.StringIO()

        with redirect_stdout(buffer):
            result = speaker.speak("hello", language="en")

        self.assertFalse(result)
        self.assertIn("could not make the speech", buffer.getvalue())

    def test_voice_load_error_is_reported(self):
        def broken_loader(_path):
            raise RuntimeError("bad model file")

        speaker = self.make_speaker(loader=broken_loader)

        buffer = io.StringIO()

        with redirect_stdout(buffer):
            result = speaker.speak("hello", language="en")

        self.assertFalse(result)
        self.assertIn("could not load", buffer.getvalue())

    def test_empty_text_plays_nothing(self):
        speaker = self.make_speaker()

        self.assertFalse(speaker.speak("", language="en"))
        self.assertFalse(speaker.speak("   ", language="en"))
        self.assertEqual(self.played, [])

    def test_missing_file_on_disk_is_not_used(self):
        speaker = self.make_speaker(
            paths={"en": self.folder / "gone.onnx"},
        )

        self.assertFalse(speaker.speak("hello", language="en"))
        self.assertEqual(self.loaded, [])

    def test_default_language_follows_settings(self):
        speaker = self.make_speaker(default="hi")

        self.assertTrue(speaker.speak("नमस्ते"))
        self.assertEqual(speaker.last_language, "hi")


class RegistryTests(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.folder = Path(self._folder.name)

        self.en = self.folder / "en.onnx"
        self.hi = self.folder / "hi.onnx"
        self.en.write_bytes(b"model")
        self.hi.write_bytes(b"model")

    def tearDown(self):
        self._folder.cleanup()

    def test_available_languages(self):
        registry = VoiceRegistry(
            voices={"en": self.en, "hi": self.hi,
                    "mr": self.folder / "gone.onnx"},
            fallbacks={},
        )

        self.assertEqual(sorted(registry.available()), ["en", "hi"])
        self.assertEqual(sorted(registry.languages()), ["English", "Hindi"])
        self.assertTrue(registry.exists("en"))
        self.assertFalse(registry.exists("mr"))

    def test_resolve_exact_language(self):
        registry = VoiceRegistry(voices={"hi": self.hi}, fallbacks={})

        self.assertEqual(registry.resolve("hi"), ("hi", self.hi))

    def test_resolve_uses_the_fallback_chain(self):
        registry = VoiceRegistry(
            voices={"en": self.en, "hi": self.hi},
            fallbacks={"mr": ("hi", "en")},
        )

        self.assertEqual(registry.resolve("mr"), ("hi", self.hi))

    def test_resolve_raises_when_nothing_exists(self):
        registry = VoiceRegistry(
            voices={"en": self.folder / "gone.onnx"}, fallbacks={}
        )

        with self.assertRaises(VoiceSelectionError) as raised:
            registry.resolve("en")

        self.assertIn("no voice models", str(raised.exception))

    def test_path_for_unknown_language(self):
        registry = VoiceRegistry(voices={"en": self.en}, fallbacks={})

        self.assertIsNone(registry.path_for("klingon"))


class SettingsTests(unittest.TestCase):

    def test_three_voices_are_configured(self):
        for code in ("en", "hi", "mr"):
            self.assertIn(code, Settings.PIPER_VOICE_PATHS)

    def test_models_are_inside_the_project(self):
        for path in Settings.PIPER_VOICE_PATHS.values():
            self.assertIn("models", str(path).lower())

        self.assertTrue(str(Settings.PIPER_VOICE_PATHS["en"]).endswith(".onnx"))

    def test_text_language_detection(self):
        self.assertEqual(detect_text_language("Hello there"), "en")
        self.assertEqual(detect_text_language("यह क्या है और कैसे करें"), "hi")
        self.assertEqual(detect_text_language("मला हवामान सांगा"), "mr")
        self.assertEqual(detect_text_language("नमस्ते", fallback="hi"), "hi")


if __name__ == "__main__":
    unittest.main()

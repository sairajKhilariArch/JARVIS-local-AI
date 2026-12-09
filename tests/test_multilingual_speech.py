"""
Multilingual speech-recognition tests.

These are automated tests with a mocked Whisper model. They check the
language table, the text cleanup and the result that JARVIS builds. They do
not use the microphone; the microphone test is manual and is listed in the
final report.
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import Settings
from speech.languages import (
    SUPPORTED_LANGUAGES,
    build_result,
    collapse_repeats,
    confidence_label,
    is_auto,
    is_supported,
    language_name,
    resolve_language,
    supported_languages,
)
from speech.recognizer import (
    SpeechRecognizer,
    describe_result,
    load_audio,
)


class FakeSegment:
    def __init__(self, text, avg_logprob=-0.2, no_speech_prob=0.05):
        self.text = text
        self.avg_logprob = avg_logprob
        self.no_speech_prob = no_speech_prob


class FakeInfo:
    def __init__(self, language="en", language_probability=0.98):
        self.language = language
        self.language_probability = language_probability


class FakeModel:
    def __init__(self, segments, info=None):
        self.segments = segments
        self.info = info if info is not None else FakeInfo()
        self.kwargs = None
        self.path = None

    def transcribe(self, path, **kwargs):
        self.path = path
        self.kwargs = kwargs

        return iter(self.segments), self.info


def make_recognizer(segments, info=None):
    model = FakeModel(segments, info)

    return SpeechRecognizer(model=model), model


class LanguageTableTests(unittest.TestCase):

    def test_supported_languages(self):
        self.assertEqual(SUPPORTED_LANGUAGES["en"], "English")
        self.assertEqual(SUPPORTED_LANGUAGES["hi"], "Hindi")
        self.assertEqual(SUPPORTED_LANGUAGES["mr"], "Marathi")
        self.assertEqual(
            supported_languages(), "English, Hindi and Marathi"
        )

    def test_resolve_names_and_codes(self):
        for value, code in (
            ("en", "en"),
            ("English", "en"),
            ("EN-US", "en"),
            ("हिंदी", "hi"),
            ("Hindi", "hi"),
            ("mr", "mr"),
            ("मराठी", "mr"),
        ):
            self.assertEqual(resolve_language(value), code, value)

    def test_auto_words(self):
        for value in (None, "", "auto", "Automatic"):
            self.assertTrue(is_auto(value), value)

        self.assertFalse(is_auto("hi"))

    def test_unknown_language(self):
        self.assertIsNone(resolve_language("klingon"))
        self.assertFalse(is_supported("fr"))
        self.assertEqual(language_name("xx"), "xx")

    def test_confidence_labels(self):
        self.assertEqual(confidence_label(-0.2, 0.05), "high")
        self.assertEqual(confidence_label(-0.7, 0.05), "medium")
        self.assertEqual(confidence_label(-1.5, 0.05), "low")
        self.assertEqual(confidence_label(-0.2, 0.9), "low")
        self.assertEqual(confidence_label(None, None), "unknown")


class TextCleanupTests(unittest.TestCase):

    def test_repeated_word(self):
        self.assertEqual(collapse_repeats("the the weather"), "the weather")
        self.assertEqual(
            collapse_repeats("what is the the weather"), "what is the weather"
        )

    def test_repeated_stack(self):
        self.assertEqual(
            collapse_repeats("the the the weather"), "the weather"
        )

    def test_repeated_phrase(self):
        self.assertEqual(
            collapse_repeats("okay thank you thank you"), "okay thank you"
        )

    def test_normal_sentence_is_not_changed(self):
        for text in (
            "What is the weather today?",
            "मुझे आज का मौसम बताओ",
            "मला आजचे हवामान सांगा",
            "open notepad",
        ):
            self.assertEqual(collapse_repeats(text), text)

    def test_build_result(self):
        result = build_result(
            text="नमस्ते",
            language="hi",
            probability=0.93,
            confidence="high",
        )

        self.assertEqual(result["text"], "नमस्ते")
        self.assertEqual(result["language"], "hi")
        self.assertEqual(result["language_name"], "Hindi")
        self.assertTrue(result["supported"])
        self.assertEqual(result["warning"], "")


class RecognizerTests(unittest.TestCase):

    def test_english(self):
        recognizer, _model = make_recognizer(
            [FakeSegment("What is the weather today?")],
            FakeInfo("en", 0.99),
        )

        result = recognizer.transcribe("english.wav")

        self.assertEqual(result["text"], "What is the weather today?")
        self.assertEqual(result["language"], "en")
        self.assertEqual(result["language_name"], "English")
        self.assertEqual(result["confidence"], "high")
        self.assertFalse(result["low_confidence"])

    def test_hindi_keeps_devanagari(self):
        recognizer, _model = make_recognizer(
            [FakeSegment(" आज का मौसम कैसा है? ")],
            FakeInfo("hi", 0.97),
        )

        result = recognizer.transcribe("hindi.wav")

        self.assertEqual(result["text"], "आज का मौसम कैसा है?")
        self.assertEqual(result["language"], "hi")
        self.assertEqual(result["language_name"], "Hindi")
        self.assertTrue(result["supported"])

    def test_marathi_keeps_devanagari(self):
        recognizer, _model = make_recognizer(
            [FakeSegment(" मला आजचे हवामान सांगा ")],
            FakeInfo("mr", 0.91),
        )

        result = recognizer.transcribe("marathi.wav")

        self.assertEqual(result["text"], "मला आजचे हवामान सांगा")
        self.assertEqual(result["language"], "mr")
        self.assertEqual(result["language_name"], "Marathi")

    def test_auto_detection_sends_no_language(self):
        recognizer, model = make_recognizer(
            [FakeSegment("नमस्कार")], FakeInfo("hi", 0.88)
        )

        result = recognizer.transcribe("auto.wav")

        self.assertNotIn("language", model.kwargs)
        self.assertEqual(model.kwargs["vad_filter"], True)
        self.assertEqual(result["language"], "hi")
        self.assertIsNone(result["requested_language"])

    def test_auto_also_accepts_the_word_auto(self):
        recognizer, model = make_recognizer([FakeSegment("hello")])

        recognizer.transcribe("auto.wav", language="auto")

        self.assertNotIn("language", model.kwargs)

    def test_forced_language(self):
        recognizer, model = make_recognizer(
            [FakeSegment("मौसम कैसा है")], FakeInfo("hi", 0.99)
        )

        recognizer.transcribe("hindi.wav", language="Hindi")

        self.assertEqual(model.kwargs["language"], "hi")

    def test_mixed_language_is_kept_as_spoken(self):
        recognizer, _model = make_recognizer(
            [FakeSegment("मुझे weather और news बताओ")],
            FakeInfo("hi", 0.8),
        )

        result = recognizer.transcribe("mixed.wav")

        self.assertEqual(result["text"], "मुझे weather और news बताओ")
        self.assertEqual(result["language"], "hi")

    def test_multiple_segments_are_joined(self):
        recognizer, _model = make_recognizer(
            [
                FakeSegment("please open"),
                FakeSegment("notepad"),
            ]
        )

        result = recognizer.transcribe("two.wav")

        self.assertEqual(result["text"], "please open notepad")
        self.assertEqual(result["segment_count"], 2)

    def test_empty_audio(self):
        recognizer, _model = make_recognizer([], FakeInfo("en", 0.4))

        result = recognizer.transcribe("empty.wav")

        self.assertEqual(result["text"], "")
        self.assertIn("did not hear", result["warning"])

    def test_unclear_speech_is_marked(self):
        recognizer, _model = make_recognizer(
            [FakeSegment("something", avg_logprob=-1.8, no_speech_prob=0.7)],
            FakeInfo("hi", 0.4),
        )

        result = recognizer.transcribe("unclear.wav")

        self.assertTrue(result["low_confidence"])
        self.assertEqual(result["confidence"], "low")
        self.assertIn("unclear", result["warning"])
        # The words are still returned, so the user can see them.
        self.assertEqual(result["text"], "something")

    def test_quiet_audio_is_marked_by_no_speech_probability(self):
        recognizer, _model = make_recognizer(
            [FakeSegment("maybe", avg_logprob=-0.1, no_speech_prob=0.95)]
        )

        self.assertEqual(
            recognizer.transcribe("quiet.wav")["confidence"], "low"
        )

    def test_missing_language_metadata(self):
        recognizer, _model = make_recognizer(
            [FakeSegment("hello there")], FakeInfo(None, None)
        )

        result = recognizer.transcribe("unknown.wav")

        self.assertEqual(result["language"], "en")
        self.assertFalse(result["language_known"])
        self.assertEqual(result["language_probability"], None)

    def test_missing_info_object(self):
        recognizer, _model = make_recognizer([FakeSegment("hello")], info=None)
        recognizer.model.info = None

        result = recognizer.transcribe("none.wav")

        self.assertEqual(result["language"], "en")
        self.assertEqual(result["text"], "hello")

    def test_unsupported_language_is_reported(self):
        recognizer, _model = make_recognizer(
            [FakeSegment("bonjour")], FakeInfo("fr", 0.9)
        )

        result = recognizer.transcribe("french.wav")

        self.assertFalse(result["supported"])
        self.assertIn("not one of my languages", result["warning"])

    def test_repeated_words_are_removed(self):
        recognizer, _model = make_recognizer(
            [FakeSegment("open open notepad notepad")]
        )

        result = recognizer.transcribe("repeat.wav")

        self.assertEqual(result["text"], "open notepad")

    def test_dedupe_can_be_turned_off(self):
        recognizer, _model = make_recognizer(
            [FakeSegment("open open notepad")]
        )

        with patch.object(Settings, "SPEECH_DEDUPE_REPEATS", False):
            result = recognizer.transcribe("repeat.wav")

        self.assertEqual(result["text"], "open open notepad")

    def test_auto_detect_can_be_turned_off(self):
        recognizer, model = make_recognizer(
            [FakeSegment("hello")], FakeInfo("en", 0.9)
        )

        with patch.object(Settings, "SPEECH_AUTO_DETECT", False):
            recognizer.transcribe("hello.wav")

        self.assertEqual(model.kwargs["language"], "en")

    def test_initial_prompt_is_used_when_set(self):
        recognizer, model = make_recognizer([FakeSegment("hello")])

        with patch.object(Settings, "SPEECH_INITIAL_PROMPT", "JARVIS, weather"):
            recognizer.transcribe("hello.wav")

        self.assertEqual(model.kwargs["initial_prompt"], "JARVIS, weather")

    def test_result_has_the_old_keys(self):
        recognizer, _model = make_recognizer([FakeSegment("hello")])

        result = recognizer.transcribe("hello.wav")

        # app/voice_assistant.py reads these two keys.
        self.assertIn("text", result)
        self.assertIn("language", result)
        self.assertIsInstance(result["text"], str)
        self.assertIsInstance(result["language"], str)

    def test_recording_is_read_as_16k_mono(self):
        import tempfile

        import numpy as np
        import soundfile as sf

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "stereo44.wav"
            rate = 44100
            tone = 0.2 * np.sin(
                2 * np.pi * 440 * np.arange(rate) / rate
            )
            sf.write(path, np.column_stack([tone, tone]), rate)

            audio = load_audio(path)

        self.assertIsInstance(audio, np.ndarray)
        self.assertEqual(audio.ndim, 1)
        self.assertEqual(audio.dtype, np.float32)
        self.assertAlmostEqual(audio.shape[0] / 16000, 1.0, delta=0.05)

    def test_unreadable_recording_falls_back_to_the_path(self):
        audio = load_audio("no-such-file.wav")

        self.assertEqual(audio, "no-such-file.wav")

    def test_sixteen_khz_recording_is_passed_as_samples(self):
        import tempfile

        import numpy as np
        import soundfile as sf

        recognizer, model = make_recognizer([FakeSegment("hello")])

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mic.wav"
            sf.write(path, np.zeros(16000, dtype="float32"), 16000)
            recognizer.transcribe(path)

        self.assertIsInstance(model.path, np.ndarray)
        self.assertEqual(model.path.shape[0], 16000)

    def test_model_error_is_reported(self):
        class BrokenModel:
            def transcribe(self, path, **kwargs):
                raise OSError("file missing")

        recognizer = SpeechRecognizer(model=BrokenModel())

        with self.assertRaises(RuntimeError) as raised:
            recognizer.transcribe("missing.wav")

        self.assertIn("could not read that recording", str(raised.exception))

    def test_describe_result(self):
        result = build_result("hello", language="en", confidence="high")

        self.assertEqual(describe_result(result), "English (high confidence)")

    def test_settings_block(self):
        self.assertIn("hi", Settings.SPEECH_LANGUAGES)
        self.assertIn("mr", Settings.SPEECH_LANGUAGES)
        self.assertIsInstance(Settings.SPEECH_AUTO_DETECT, bool)
        self.assertIn(Settings.SPEECH_DEFAULT_LANGUAGE, ("en", "hi", "mr"))


if __name__ == "__main__":
    unittest.main()

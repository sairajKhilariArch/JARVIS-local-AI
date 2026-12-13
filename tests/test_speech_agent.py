"""Speech Agent Phase 1: one agent, Piper behind it, no duplicates."""

import unittest

from app.ui.services import VoiceService
from voice.speech_agent import PiperEngine, SpeechAgent, SpeechEngine, SpeechStream


class FakeEngine(SpeechEngine):
    def __init__(self, engine_id="fake", fail=False, raise_error=False):
        self.engine_id = engine_id
        self.fail = fail
        self.raise_error = raise_error
        self.loaded_now = False
        self.spoken = []
        self.stopped = 0
        self.load_calls = 0

    @property
    def loaded(self):
        return self.loaded_now

    def languages(self):
        return ["en", "hi"]

    def load(self):
        self.load_calls += 1
        self.loaded_now = True
        return True

    def unload(self):
        self.loaded_now = False
        return True

    def speak(self, text, language=None):
        if self.raise_error:
            raise RuntimeError("engine exploded")
        self.spoken.append((text, language))
        return not self.fail

    def stop(self):
        self.stopped += 1

    def set_voice(self, language, voice_id):
        return voice_id == "good"

    def preview_voice(self, language, voice_id):
        return voice_id == "good"


class FakeSpeaker:
    """Old-style speaker shape, as tests inject today."""

    def __init__(self):
        self.spoken = []
        self.stopped = 0

    def speak(self, text, language=None):
        self.spoken.append((text, language))
        return True

    def stop(self):
        self.stopped += 1

    def set_voice(self, language, voice_id):
        return True

    def preview_voice(self, language, voice_id):
        return True


class SpeechAgentTests(unittest.TestCase):

    def test_lazy_until_first_speak(self):
        engine = FakeEngine()
        agent = SpeechAgent(engine=engine, active_engine="fake")
        self.assertEqual(engine.load_calls, 0)
        self.assertFalse(agent.loaded)
        self.assertTrue(agent.speak("Hello there."))
        self.assertEqual(engine.load_calls, 1)
        self.assertTrue(agent.loaded)

    def test_speak_cleans_text_before_engine(self):
        engine = FakeEngine()
        agent = SpeechAgent(engine=engine, active_engine="fake")
        self.assertTrue(agent.speak("**Hello** 😊 [docs](https://x.com)."))
        self.assertEqual(engine.spoken, [("Hello docs.", None)])

    def test_empty_after_cleaning_stays_silent(self):
        engine = FakeEngine()
        agent = SpeechAgent(engine=engine, active_engine="fake")
        self.assertFalse(agent.speak("😊"))
        self.assertEqual(engine.spoken, [])
        self.assertEqual(engine.load_calls, 0)

    def test_failure_falls_back_to_piper(self):
        fake = FakeEngine(engine_id="fake", fail=True)
        piper = FakeEngine(engine_id="piper")
        agent = SpeechAgent(
            engines={"fake": fake, "piper": piper}, active_engine="fake"
        )
        self.assertTrue(agent.speak("Hello."))
        self.assertEqual(len(piper.spoken), 1)
        self.assertEqual(agent.last_error, "")

    def test_failure_without_fallback_reports_error(self):
        fake = FakeEngine(engine_id="fake", fail=True)
        agent = SpeechAgent(
            engines={"fake": fake, "piper": FakeEngine()},
            active_engine="fake",
            auto_fallback=False,
        )
        self.assertFalse(agent.speak("Hello."))
        self.assertIn("made no sound", agent.last_error)

    def test_engine_exception_is_reported_not_raised(self):
        agent = SpeechAgent(
            engines={
                "fake": FakeEngine(raise_error=True),
                "piper": FakeEngine(engine_id="piper", raise_error=True),
            },
            active_engine="fake",
        )
        self.assertFalse(agent.speak("Hello."))
        self.assertIn("failed", agent.last_error)

    def test_disabled_speech_refuses_and_says_why(self):
        engine = FakeEngine()
        agent = SpeechAgent(engine=engine, active_engine="fake")
        agent.enabled = False
        self.assertFalse(agent.speak("Hello."))
        self.assertIn("turned off", agent.last_error)
        self.assertEqual(engine.spoken, [])

    def test_stop_and_unload(self):
        engine = FakeEngine()
        agent = SpeechAgent(engine=engine, active_engine="fake")
        engine.load()
        self.assertTrue(agent.unload())
        self.assertFalse(engine.loaded)
        self.assertGreaterEqual(engine.stopped, 1)

    def test_unknown_engine_is_not_faked(self):
        agent = SpeechAgent(engine=FakeEngine())
        self.assertFalse(agent.set_engine("voxcpm2"))
        self.assertIn("voxcpm2", agent.last_error)
        self.assertIn("fake", agent.available_engines())
        self.assertIn("piper", agent.available_engines())
        self.assertNotIn("voxcpm2", agent.available_engines())
        self.assertEqual(agent.active_engine_id, "piper")

    def test_set_engine_to_registered_engine(self):
        agent = SpeechAgent(engine=FakeEngine(engine_id="other"))
        self.assertTrue(agent.set_engine("other"))
        self.assertEqual(agent.active_engine_id, "other")

    def test_voice_and_preview_delegate(self):
        agent = SpeechAgent(engine=FakeEngine(engine_id="fake"), active_engine="fake")
        self.assertTrue(agent.set_voice("en", "good"))
        self.assertFalse(agent.set_voice("en", "bad"))
        self.assertTrue(agent.preview_voice("en", "good"))
        self.assertFalse(agent.preview_voice("en", "bad"))

    def test_status_reports_facts(self):
        agent = SpeechAgent(engine=FakeEngine(engine_id="fake"))
        status = agent.status()
        self.assertEqual(status["engine"], "piper")
        self.assertIn("fake", status["engines"])
        self.assertIn("piper", status["engines"])
        self.assertFalse(status["loaded"])
        self.assertTrue(status["enabled"])


class PiperEngineTests(unittest.TestCase):

    def test_wraps_existing_speaker_without_new_instance(self):
        speaker = FakeSpeaker()
        engine = PiperEngine(speaker=speaker)
        self.assertIs(engine.speaker, speaker)
        self.assertTrue(engine.speak("Hello."))
        self.assertEqual(speaker.spoken, [("Hello.", None)])
        self.assertTrue(engine.set_voice("en", "v1"))

    def test_unload_clears_loaded_voices(self):
        speaker = FakeSpeaker()
        speaker._voices = {"en.onnx": object()}
        engine = PiperEngine(speaker=speaker)
        self.assertTrue(engine.loaded)
        self.assertTrue(engine.unload())
        self.assertEqual(speaker._voices, {})
        self.assertEqual(speaker.stopped, 1)

    def test_no_speaker_created_until_needed(self):
        made = []

        def factory():
            made.append(1)
            return FakeSpeaker()

        engine = PiperEngine(speaker_factory=factory)
        self.assertIsNone(engine.speaker)
        self.assertEqual(made, [])
        engine.load()
        self.assertEqual(made, [1])
        self.assertIsNotNone(engine.speaker)


class SpeechStreamTests(unittest.TestCase):

    def test_emits_only_complete_sentences(self):
        stream = SpeechStream()
        self.assertEqual(stream.feed("Hello wor"), [])
        self.assertEqual(stream.feed("ld. Next par"), ["Hello world."])
        # A full stop exactly at the chunk edge is held until more
        # text proves the sentence really ended there. One trailing
        # space is not proof: the next chunk may continue the words.
        self.assertEqual(stream.feed("t here. "), [])
        self.assertEqual(stream.feed(" And more."), ["Next part here."])
        self.assertEqual(stream.flush(), ["And more."])

    def test_flush_returns_the_tail_cleaned(self):
        stream = SpeechStream()
        stream.feed("**Done** now")
        self.assertEqual(stream.flush(), ["Done now"])
        self.assertEqual(stream.flush(), [])

    def test_nothing_spoken_twice(self):
        stream = SpeechStream()
        self.assertEqual(stream.feed("One. Two. "), ["One."])
        self.assertEqual(stream.flush(), ["Two."])
        self.assertEqual(stream.feed(""), [])
        self.assertEqual(stream.flush(), [])

    def test_open_code_fence_held_until_flush(self):
        stream = SpeechStream()
        self.assertEqual(stream.feed("Intro.\n```python\nprint(1)"), ["Intro."])
        self.assertEqual(
            stream.flush(), ["I've included a Python code example on screen."]
        )

    def test_holds_numbers_abbreviations_and_initials(self):
        stream = SpeechStream()
        self.assertEqual(stream.feed("The price is 3."), [])
        self.assertEqual(stream.feed("14 dollars now. Next bit"), [
            "The price is 3.14 dollars now.",
        ])
        self.assertEqual(stream.flush(), ["Next bit"])

        stream = SpeechStream()
        self.assertEqual(stream.feed("Ask Dr. Smith now. Done soon"), [
            "Ask Dr. Smith now.",
        ])
        self.assertEqual(stream.flush(), ["Done soon"])

        stream = SpeechStream()
        self.assertEqual(stream.feed("Mr. A. Khan left early. Bye now"), [
            "Mr. A. Khan left early.",
        ])
        self.assertEqual(stream.flush(), ["Bye now"])

    def test_never_cuts_inside_code_fence(self):
        stream = SpeechStream()
        text = "Intro here.\n```python\nx = 1.5\nprint(x.y)\n```\nAfter code."
        self.assertEqual(stream.feed(text), ["Intro here."])
        self.assertEqual(stream.flush(), [
            "I've included a Python code example on screen. After code.",
        ])

    def test_hindi_and_marathi_boundaries(self):
        stream = SpeechStream()
        out = stream.feed("नमस्ते! मैं जार्विस हूँ। आज मैं मदद करूँगा। अगला वाक्य")
        self.assertEqual(out, ["नमस्ते!", "मैं जार्विस हूँ।", "आज मैं मदद करूँगा।"])
        self.assertEqual(stream.flush(), ["अगला वाक्य"])

        stream = SpeechStream()
        out = stream.feed("नमस्कार! मी जार्विस आहे. आज मी तुमच्या कामात मदत करीन. पुढील ओळ")
        self.assertEqual(out, ["नमस्कार!", "मी जार्विस आहे.", "आज मी तुमच्या कामात मदत करीन."])
        self.assertEqual(stream.flush(), ["पुढील ओळ"])


class VoiceServiceAgentTests(unittest.TestCase):

    def test_one_agent_and_one_speaker_for_chat_and_hud(self):
        speaker = FakeSpeaker()
        voice = VoiceService(speaker=speaker)
        agent = voice.speech_agent()
        self.assertIs(agent, voice.agent)
        self.assertIs(agent.engine.speaker, speaker)
        self.assertIs(voice.speaker, speaker)
        self.assertEqual(
            voice.status()["speech_engines"], agent.available_engines()
        )

    def test_service_speak_reaches_the_same_speaker(self):
        speaker = FakeSpeaker()
        voice = VoiceService(speaker=speaker)
        self.assertTrue(voice.speak("**Hello.**"))
        import time

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not speaker.spoken:
            time.sleep(0.02)
        self.assertEqual(len(speaker.spoken), 1)
        self.assertNotIn("*", speaker.spoken[0][0])

    def test_stop_speaking_stops_the_agent_engine(self):
        speaker = FakeSpeaker()
        voice = VoiceService(speaker=speaker)
        voice._speaking = True
        self.assertTrue(voice.stop_speaking())
        self.assertEqual(speaker.stopped, 1)
        self.assertFalse(voice.speaking)


if __name__ == "__main__":
    unittest.main()

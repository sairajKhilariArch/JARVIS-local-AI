"""Maya 2 Native engine: client contract, honest failure, fallback."""

import io
import unittest
import wave
from unittest.mock import patch

from voice.maya_engine import MayaEngine, _play_wav_bytes, engine_ready
from voice.speech_agent import SpeechAgent


def _wav_bytes():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        out.writeframes(b"\x00\x00" * 240)
    return buffer.getvalue()


class FakeProcess:
    def __init__(self, running=True):
        self._running = running
        self.terminated = False

    def poll(self):
        return None if self._running else 1

    def terminate(self):
        self.terminated = True
        self._running = False

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self._running = False


class MayaEngineTests(unittest.TestCase):

    def test_refuses_unsupported_language_without_calling(self):
        calls = []
        engine = MayaEngine(http_post=lambda u, b: calls.append(u) or (_wav_bytes(), 200))
        with patch.object(MayaEngine, "loaded", True):
            self.assertFalse(engine.speak("Bonjour.", language="fr"))
        self.assertEqual(calls, [])
        self.assertIn("does not support", engine._last_error)

    def test_speaks_en_hi_mr_through_service(self):
        seen = []

        def post(url, body):
            seen.append((url, body))
            return _wav_bytes(), 200

        engine = MayaEngine(http_post=post)
        with patch.object(MayaEngine, "loaded", True), \
                patch("voice.maya_engine._play_wav_bytes", return_value=True):
            for code in ("en", "hi", "mr"):
                self.assertTrue(engine.speak("Hello.", language=code))
        self.assertEqual(len(seen), 3)
        import json

        for _url, body in seen:
            payload = json.loads(body.decode("utf-8"))
            self.assertEqual(payload["model"], "maya3")
            self.assertEqual(payload["input"], "Hello.")
            self.assertEqual(payload["response_format"], "wav")
            self.assertEqual(payload["voice"], "Ahana")

    def test_service_error_is_honest_false(self):
        def post(url, body):
            raise RuntimeError("Maya service error 503: busy")

        engine = MayaEngine(http_post=post)
        with patch.object(MayaEngine, "loaded", True):
            self.assertFalse(engine.speak("Hello.", language="en"))
        self.assertIn("busy", engine._last_error.lower())

    def test_load_reports_missing_files(self):
        engine = MayaEngine()
        with patch("voice.maya_engine.engine_ready", return_value=False), \
                patch.object(MayaEngine, "_service_up_fast", return_value=False):
            self.assertFalse(engine.load())
        self.assertIn("install_maya", engine._last_error)

    def test_unload_stops_spawned_process(self):
        proc = FakeProcess()
        engine = MayaEngine(process_factory=lambda: proc)
        engine._process = proc
        self.assertTrue(engine.unload())
        self.assertTrue(proc.terminated)
        self.assertIsNone(engine._process)

    def test_set_voice_only_supported_languages(self):
        engine = MayaEngine()
        self.assertTrue(engine.set_voice("mr", "Ahana"))
        self.assertEqual(engine.voice_for("mr"), "Ahana")
        self.assertFalse(engine.set_voice("fr", "Ahana"))

    def test_voice_ids_from_piper_are_refused(self):
        # Settings used to send "en:hfc_female" to Maya. The service
        # answered 400 and Piper spoke instead. The client must keep
        # a real Maya default and refuse a foreign id.
        engine = MayaEngine()
        self.assertFalse(engine.set_voice("en", "en:hfc_female"))
        self.assertIn("does not have voice", engine._last_error)
        self.assertEqual(engine.voice_for("en"), "Ahana")
        self.assertTrue(engine.set_voice("hi", "vaidehi"))
        self.assertEqual(engine.voice_for("hi"), "Vaidehi")

    def test_streamed_wav_header_is_repaired(self):
        # maya3.server streams WAV with 0xFFFFFFFF sizes. Playback must
        # not trust that header.
        from voice.maya_engine import _fixed_wav_bytes

        data = bytearray(_wav_bytes())
        data[4:8] = b"\xff\xff\xff\xff"
        data[40:44] = b"\xff\xff\xff\xff"
        fixed = _fixed_wav_bytes(bytes(data))
        with wave.open(io.BytesIO(fixed), "rb") as wav:
            self.assertEqual(wav.getnframes(), 240)

    def test_agent_falls_back_to_piper_when_maya_fails(self):
        class DeadMaya:
            engine_id = "maya"

            def load(self):
                return False

            def speak(self, text, language=None):
                return False

            def stop(self):
                pass

            def unload(self):
                return True

        class GoodPiper:
            engine_id = "piper"
            spoken = []

            def load(self):
                return True

            def speak(self, text, language=None):
                self.spoken.append(text)
                return True

            def stop(self):
                pass

            def unload(self):
                return True

        piper = GoodPiper()
        agent = SpeechAgent(
            engines={"maya": DeadMaya(), "piper": piper},
            active_engine="maya",
        )
        self.assertTrue(agent.speak("**Hello.**"))
        self.assertEqual(piper.spoken, ["Hello."])

    def test_play_wav_bytes_plays(self):
        with patch("sounddevice.play") as play, patch("sounddevice.wait"):
            self.assertTrue(_play_wav_bytes(_wav_bytes()))
        play.assert_called_once()

    def test_engine_ready_matches_disk(self):
        # Whatever the install state is right now, the flag must
        # match the files on disk. No fake readiness.
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent / "maya_engine"
        expect = (root / "maya_service.py").is_file() and (
            root / ".venv" / "Scripts" / "python.exe"
        ).is_file()
        self.assertEqual(engine_ready(), expect)


if __name__ == "__main__":
    unittest.main()

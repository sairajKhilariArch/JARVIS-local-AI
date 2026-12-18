"""Window wiring: stream chunks reach speech, stop cancels cleanly."""

import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.ui.qt_window import QtJarvisWindow  # noqa: E402
from app.ui.services import VoiceService  # noqa: E402


class WindowStreamVoice:
    def __init__(self):
        self.calls = []
        self._speaking = False
        self._active = False

    @property
    def speaking(self):
        return self._speaking

    def stream_active(self):
        return self._active

    def stream_begin(self, language=None):
        self.calls.append(("begin", language))
        self._active = True
        self._speaking = True
        return True

    def stream_feed(self, chunk):
        self.calls.append(("feed", chunk))
        return []

    def stream_finish(self):
        self.calls.append(("finish",))
        self._active = False
        del self.calls[:]  # keep only the marker below
        self.calls.append(("finished",))
        return True

    def stream_cancel(self):
        self.calls.append(("cancel",))
        self._active = False
        self._speaking = False
        return True

    def speak(self, text, language=None):
        self.calls.append(("speak", text))
        self._speaking = True
        return True

    def stream_status(self):
        return {"active": self._active, "state": "speaking"}

    def stop_all(self):
        pass

    def recording(self):
        return False

    def sync_stream_state(self):
        return False


class StreamWindowTests(unittest.TestCase):

    def make_window(self, voice):
        import tempfile

        from PySide6.QtWidgets import QApplication
        from app.ui.prefs import Preferences

        app = QApplication.instance() or QApplication([])
        # A temp prefs file keeps the local user's saved language and
        # settings from leaking into global Settings for later tests.
        tmp = Path(tempfile.mkdtemp())
        prefs = Preferences(path=tmp / "p.json")
        window = QtJarvisWindow(voice=voice, prefs=prefs)
        window.hide()
        return app, window

    def test_first_chunk_opens_session_and_feeds_deltas(self):
        voice = WindowStreamVoice()
        app, window = self.make_window(voice)
        try:
            window._stream_source = "text"
            with patch.object(window.prefs, "speaks", return_value=True):
                window._handle_event({"type": "stream_chunk", "text": "Hello "})
                window._handle_event({"type": "stream_chunk", "text": "Hello world. Next"})
            kinds = [call[0] for call in voice.calls]
            self.assertEqual(kinds[0], "begin")
            feeds = [call[1] for call in voice.calls if call[0] == "feed"]
            self.assertEqual(feeds, ["Hello ", "world. Next"])
        finally:
            window.close()
            app.processEvents()

    def test_reply_finishes_stream_not_double_speak(self):
        voice = WindowStreamVoice()
        app, window = self.make_window(voice)
        try:
            window._stream_source = "text"
            with patch.object(window.prefs, "speaks", return_value=True):
                window._handle_event({"type": "stream_chunk", "text": "Hello world. "})
            window._on_reply({
                "type": "reply", "role": "assistant",
                "text": "Hello world.", "source": "text",
            })
            kinds = [call[0] for call in voice.calls]
            self.assertIn("finished", kinds)
            self.assertNotIn("speak", kinds)
        finally:
            window.close()
            app.processEvents()

    def test_stream_stopped_cancels_queued_speech(self):
        voice = WindowStreamVoice()
        app, window = self.make_window(voice)
        try:
            window._stream_source = "text"
            with patch.object(window.prefs, "speaks", return_value=True):
                window._handle_event({"type": "stream_chunk", "text": "Hello "})
            window._handle_event({"type": "stream_stopped"})
            kinds = [call[0] for call in voice.calls]
            self.assertIn("cancel", kinds)
            self.assertIsNone(getattr(window, "_stream_fed", "missing"))
        finally:
            window.close()
            app.processEvents()

    def test_voice_mode_keeps_old_final_speak(self):
        voice = WindowStreamVoice()
        app, window = self.make_window(voice)
        try:
            # Voice-only replies are not spoken while streaming.
            # The finished reply speaks once through the old path.
            window._stream_source = "voice"
            with patch.object(window.prefs, "speaks", return_value=False):
                window._handle_event({"type": "stream_chunk", "text": "Hello "})
            with patch.object(window.prefs, "speaks", return_value=True):
                window._on_reply({
                    "type": "reply", "role": "assistant",
                    "text": "Hello world.", "source": "voice",
                })
            kinds = [call[0] for call in voice.calls]
            self.assertNotIn("begin", kinds)
            self.assertEqual(kinds.count("speak"), 1)
        finally:
            window.close()
            app.processEvents()


class VoiceServiceStreamTests(unittest.TestCase):

    def test_begin_feed_finish_round_trip(self):
        voice = VoiceService()
        agent = voice.speech_agent()
        seen = []

        class FakeEngine:
            engine_id = "piper"

            def load(self):
                return True

            @property
            def loaded(self):
                return True

            def unload(self):
                return True

            def speak(self, text, language=None):
                seen.append(text)
                return True

            def stop(self):
                pass

        from voice.speech_agent import SpeechAgent

        voice.agent = SpeechAgent(engines={"piper": FakeEngine()})
        agent = voice.agent
        self.assertTrue(voice.stream_begin("en"))
        voice.stream_feed("Hello there. ")
        voice.stream_feed("Next bit now")
        self.assertTrue(voice.stream_finish())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and agent.stream_active():
            time.sleep(0.02)
        self.assertEqual(seen, ["Hello there.", "Next bit now"])
        self.assertTrue(voice.stream_status()["spoken"] >= 2)

    def test_stream_cancel_posts_speaking_off(self):
        voice = VoiceService()
        self.assertTrue(voice.stream_begin("en"))
        self.assertTrue(voice.stream_cancel())
        events = []
        while not voice.events.empty():
            events.append(voice.events.get_nowait())
        types = [event.get("type") for event in events]
        self.assertIn("speech_state", types)
        self.assertIn("speaking", types)
        self.assertFalse(voice.speaking)


if __name__ == "__main__":
    unittest.main()

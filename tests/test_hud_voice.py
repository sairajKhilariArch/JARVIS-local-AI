"""
Phase 7 HUD voice tests.

Fake recorder/recogniser/speaker for logic (push-to-talk, dedupe,
interrupt, mute, hands-free consent, one stream). Real microphone and
speaker proof is in the audit script, not faked here.
"""

import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.ui.services import VoiceService


def wait_for(events, kind, timeout=3.0):
    end = time.monotonic() + timeout
    seen = []
    while time.monotonic() < end:
        try:
            ev = events.get(timeout=0.1)
        except queue.Empty:
            continue
        seen.append(ev)
        if ev.get("type") == kind:
            return ev
    return None


class FakeRecorder:
    """Reports speech, then waits for finish or stop."""

    def __init__(self, heard=True):
        self.calls = 0
        self.heard = heard
        self.streams = 0

    def record(self, path=None, stop_event=None, finish_event=None,
               on_speech=None):
        self.calls += 1
        self.streams += 1
        if self.heard and on_speech is not None:
            on_speech()
        # Wait until finish or stop, max 2 s.
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if stop_event is not None and stop_event.is_set() and not (
                finish_event is not None and finish_event.is_set()
            ):
                return False
            if finish_event is not None and finish_event.is_set():
                return True
            time.sleep(0.01)
        return self.heard


class FakeRecognizer:
    def __init__(self, text="hello jarvis", language="en", error=None):
        self.text = text
        self.language = language
        self.error = error
        self.calls = 0

    def transcribe(self, path=None):
        self.calls += 1
        if self.error:
            raise self.error
        return {"text": self.text, "language": self.language,
                "confidence": "high"}


class FakeSpeaker:
    def __init__(self):
        self.spoken = []
        self.stopped = 0
        self.block = threading.Event()

    def speak(self, text, language=None):
        self.spoken.append((text, language))
        self.block.wait(1.5)
        return True

    def stop(self):
        self.stopped += 1
        self.block.set()


class VoiceServicePhase7Tests(unittest.TestCase):
    def _voice(self, recognizer_text="hello jarvis", recognizer_lang="en",
               recorder=None):
        events = queue.Queue()
        rec = recorder or FakeRecorder()
        recog = FakeRecognizer(recognizer_text, recognizer_lang)
        spk = FakeSpeaker()
        voice = VoiceService(events=events, recorder=rec,
                             recognizer=recog, speaker=spk)
        return voice, events, rec, recog, spk

    def test_push_to_talk_start_and_send(self):
        voice, events, rec, recog, _spk = self._voice("open the notes please")
        self.assertTrue(voice.start_recording())
        self.assertTrue(voice.recording)
        self.assertTrue(voice.send_recording())
        ev = wait_for(events, "speech")
        self.assertIsNotNone(ev)
        self.assertEqual(ev["text"], "open the notes please")
        self.assertFalse(voice.recording)
        self.assertEqual(rec.calls, 1)

    def test_speech_detected_event(self):
        voice, events, _r, _g, _s = self._voice()
        voice.start_recording()
        ev = wait_for(events, "speech_detected")
        self.assertIsNotNone(ev)
        voice.stop_recording()

    def test_second_start_refused_one_stream(self):
        voice, events, rec, _g, _s = self._voice()
        self.assertTrue(voice.start_recording())
        self.assertFalse(voice.start_recording())
        self.assertEqual(rec.calls, 1)
        voice.stop_recording()

    def test_same_words_not_sent_twice(self):
        voice, events, _r, _g, _s = self._voice("hello jarvis")
        voice.start_recording()
        voice.send_recording()
        first = wait_for(events, "speech")
        self.assertIsNotNone(first)
        # Same words again right away: must come back as duplicate.
        voice.start_recording()
        voice.send_recording()
        dup = wait_for(events, "speech_duplicate")
        self.assertIsNotNone(dup)

    def test_interrupt_speech_clears_flag(self):
        voice, events, _r, _g, spk = self._voice()
        self.assertTrue(voice.speak("This is a long answer.", language="en"))
        ev = wait_for(events, "speaking")
        self.assertIsNotNone(ev)
        self.assertTrue(voice.speaking)
        self.assertTrue(voice.interrupt_speech())
        self.assertEqual(spk.stopped, 1)
        self.assertFalse(voice.speaking)

    def test_mic_error_reported(self):
        class BrokenRecorder:
            def record(self, path=None, stop_event=None, finish_event=None,
                       on_speech=None):
                raise OSError("no microphone")

        events = queue.Queue()
        voice = VoiceService(events=events, recorder=BrokenRecorder(),
                             recognizer=FakeRecognizer(),
                             speaker=FakeSpeaker())
        voice.start_recording()
        ev = wait_for(events, "voice_error")
        self.assertIsNotNone(ev)
        self.assertIn("microphone", ev["message"].lower())
        self.assertFalse(voice.recording)

    def test_languages_pass_through(self):
        for text, lang in (
            ("hello jarvis", "en"),
            ("नमस्ते जार्विस", "hi"),
            ("नमस्कार जार्विस", "mr"),
        ):
            voice, events, _r, _g, _s = self._voice(text, lang)
            voice.start_recording()
            voice.send_recording()
            ev = wait_for(events, "speech")
            self.assertIsNotNone(ev, lang)
            self.assertEqual(ev["language"], lang)


class HudVoiceTests(unittest.TestCase):
    def _window(self):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        tmp = Path(tempfile.mkdtemp())
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService
        from app.ui.store import ConversationStore

        prefs = Preferences(path=tmp / "p.json")
        events = queue.Queue()
        svc = DesktopService(
            events=events, store=ConversationStore(path=tmp / "chat.json")
        )
        svc.open_conversation(svc.store.all()[0]["id"])
        voice = VoiceService(
            events=events, recorder=FakeRecorder(),
            recognizer=FakeRecognizer("voice hello from hud"),
            speaker=FakeSpeaker(),
        )
        from app.ui.qt_window import QtJarvisWindow

        win = QtJarvisWindow(service=svc, voice=voice, prefs=prefs)
        svc.events = win.events
        voice.events = win.events
        win.show_hud()
        app.processEvents()
        return app, win, svc, voice

    def _drain(self, app, win, seconds=3.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            win._poll()
            time.sleep(0.02)

    def test_hud_mic_starts_and_stops(self):
        app, win, svc, voice = self._window()
        hud = win.hud
        hud.toggle_mic()
        app.processEvents()
        self.assertTrue(voice.recording, "first click must start recording")
        self.assertEqual(hud.voice_state_text(),
                         hud.voice_state_text())  # stable read
        self.assertIn(hud.voice_state_text(),
                      ("Listening", "Speech detected"))
        # Second click sends.
        hud.toggle_mic()
        self._drain(app, win, 4.0)
        self.assertFalse(voice.recording)
        self.assertIn("voice hello from hud", hud.messages_label.text())
        win.close()

    def test_hud_never_shows_listening_when_off(self):
        app, win, svc, voice = self._window()
        hud = win.hud
        app.processEvents()
        self.assertFalse(voice.recording)
        self.assertNotIn("Listening", hud.voice_state_text())
        self.assertEqual(hud.voice_state_text(), "Mic off")
        win.close()

    def test_mute_blocks_and_unmute_allows(self):
        app, win, svc, voice = self._window()
        hud = win.hud
        hud.toggle_mute()
        app.processEvents()
        win._poll()
        self.assertEqual(hud.voice_state_text(), "Mic muted")
        # Clicking the mic while muted must not start recording.
        hud.toggle_mic()
        app.processEvents()
        self.assertFalse(voice.recording)
        hud.toggle_mute()
        self.assertNotEqual(hud.voice_state_text(), "Mic muted")
        win.close()

    def test_stop_speaking_button_when_speaking(self):
        app, win, svc, voice = self._window()
        hud = win.hud
        voice.speak("Speaking now for the HUD test.", language="en")
        self._drain(app, win, 1.0)
        self.assertTrue(voice.speaking)
        self.assertTrue(hud.stop_speaking_btn.isVisible())
        self.assertEqual(hud.voice_state_text(), "Speaking")
        hud.stop_speaking_btn.click()
        app.processEvents()
        self.assertFalse(voice.speaking)
        win.close()

    def test_handsfree_needs_explicit_on(self):
        app, win, svc, voice = self._window()
        hud = win.hud
        # Default off: switch unchecked, continuous off.
        self.assertFalse(win._continuous_active)
        self.assertFalse(hud.handsfree_switch.isChecked())
        # Turn on through the HUD switch.
        hud.handsfree_switch.setChecked(True)
        app.processEvents()
        win._poll()
        self.assertTrue(win._continuous_active)
        # Turn off again.
        hud.handsfree_switch.setChecked(False)
        app.processEvents()
        win._poll()
        self.assertFalse(win._continuous_active)
        win.close()

    def test_main_and_hud_state_sync(self):
        app, win, svc, voice = self._window()
        hud = win.hud
        voice.start_recording()
        app.processEvents()
        win._poll()
        self.assertIn(hud.voice_state_text(),
                      ("Listening", "Speech detected"))
        self.assertTrue(hud.mic_dot.toolTip() in ("Listening",))
        voice.stop_recording()
        self._drain(app, win, 1.0)
        self.assertNotIn("Listening", hud.voice_state_text())
        win.close()

    def test_mic_error_state(self):
        app, win, svc, voice = self._window()
        hud = win.hud
        hud.on_main_event({
            "type": "voice_state", "state": "unavailable",
            "text": "Microphone unavailable",
        })
        app.processEvents()
        self.assertEqual(hud.voice_state_text(), "Mic error")
        win.close()

    def test_interrupt_speaking_takes_new_input(self):
        app, win, svc, voice = self._window()
        hud = win.hud
        voice.speak("Old speech that must stop now.", language="en")
        self._drain(app, win, 0.8)
        self.assertTrue(voice.speaking)
        hud.toggle_mic()
        app.processEvents()
        # Speech stopped by the interrupt path (not busy thinking).
        self.assertFalse(voice.speaking)
        win.close()


if __name__ == "__main__":
    unittest.main()

"""
Voice reliability and diagnostics tests.

Microphones, audio files and transcription are faked. No real recording
happens. Diagnostics must stay safe: no raw audio and no transcript text.
"""

import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ui.services import VoiceService
from speech.recorder import VoiceRecorder

SAFE_KEYS = {
    "recording_id",
    "microphone_device",
    "state_transition",
    "speech_detected",
    "failure",
    "recording_duration",
    "audio_rms_peak",
    "transcription_duration",
    "transcription_empty",
}


class FakeSpeaker:
    def __init__(self):
        self.spoken = []

    def speak(self, text, language=None):
        return True

    def stop(self):
        return True


class FakeRecognizer:
    def __init__(self, text="open notepad", error=None):
        self.text = text
        self.error = error
        self.calls = 0

    def transcribe(self, path):
        self.calls += 1

        if self.error is not None:
            raise self.error

        return {"text": self.text, "language": "en", "confidence": "high"}


class DiagnosticsRecorder:
    def __init__(self, saved=True, failure="", speech=True):
        self.saved = saved
        self.failure = failure
        self.speech = speech
        self.received_diagnostics = False

    def record(
        self,
        path=None,
        stop_event=None,
        finish_event=None,
        on_speech=None,
        diagnostics=None,
    ):
        if diagnostics is not None:
            self.received_diagnostics = True
            diagnostics.update({
                "microphone_device": None,
                "recording_duration": 1.25,
                "audio_rms_peak": 0.5,
                "speech_detected": bool(self.speech),
                "failure": self.failure,
            })
        if self.saved and self.speech and on_speech is not None:
            on_speech()
        return self.saved


def wait_for(events, kind, timeout=2.0):
    end = time.monotonic() + timeout

    while time.monotonic() < end:
        try:
            event = events.get(timeout=0.05)
        except queue.Empty:
            continue

        if event.get("type") == kind:
            return event

    return None


class VoiceDiagnosticsTests(unittest.TestCase):

    def make_voice(self, recorder, recognizer=None):
        events = queue.Queue()
        voice = VoiceService(
            events=events,
            recorder=recorder,
            recognizer=recognizer or FakeRecognizer("open notepad"),
            speaker=FakeSpeaker(),
        )
        return voice, events

    def test_normal_speech_has_safe_diagnostics(self):
        recorder = DiagnosticsRecorder()
        voice, events = self.make_voice(recorder)

        self.assertTrue(voice.start_recording())
        speech = wait_for(events, "speech")

        self.assertIsNotNone(speech)
        self.assertTrue(recorder.received_diagnostics)
        diagnostics = speech["diagnostics"]
        self.assertTrue(set(diagnostics).issubset(SAFE_KEYS))
        self.assertEqual(diagnostics["recording_duration"], 1.25)
        self.assertEqual(diagnostics["audio_rms_peak"], 0.5)
        self.assertTrue(diagnostics["speech_detected"])
        self.assertFalse(diagnostics["transcription_empty"])
        self.assertIn("transcription_duration", diagnostics)
        self.assertEqual(
            diagnostics["state_transition"][0], "recording_started"
        )
        self.assertIn("speech_detected", diagnostics["state_transition"])
        self.assertIn("transcribing", diagnostics["state_transition"])
        self.assertEqual(diagnostics["state_transition"][-1], "finished")
        # The transcript text is not part of the diagnostics.
        self.assertNotIn("open notepad", str(diagnostics))
        self.assertFalse(voice.recording)

    def test_no_speech_is_categorised_and_next_turn_works(self):
        recorder = DiagnosticsRecorder(saved=False, failure="no_speech", speech=False)
        voice, events = self.make_voice(recorder)

        voice.start_recording()
        error = wait_for(events, "voice_error")

        self.assertIsNotNone(error)
        self.assertEqual(error["category"], "no_speech")
        self.assertIn("did not hear any speech", error["message"])
        self.assertEqual(error["diagnostics"]["failure"], "no_speech")
        self.assertFalse(error["diagnostics"]["speech_detected"])
        self.assertFalse(voice.recording)

        # The next turn must not stay locked or reuse old state.
        voice._recorder = DiagnosticsRecorder()
        self.assertTrue(voice.start_recording())
        speech = wait_for(events, "speech")
        self.assertIsNotNone(speech)
        self.assertEqual(speech["text"], "open notepad")
        self.assertEqual(speech["diagnostics"]["recording_id"], 2)
        self.assertFalse(voice.recording)

    def test_empty_audio_and_cancelled_categories(self):
        voice, events = self.make_voice(
            DiagnosticsRecorder(saved=False, failure="empty_audio")
        )
        voice.start_recording()
        error = wait_for(events, "voice_error")
        self.assertEqual(error["category"], "empty_audio")

        voice2, events2 = self.make_voice(
            DiagnosticsRecorder(saved=False, failure="cancelled")
        )
        voice2.start_recording()
        error2 = wait_for(events2, "voice_error")
        self.assertEqual(error2["category"], "cancelled")

    def test_recorder_failure_is_microphone_unavailable(self):
        class Broken:
            def record(self, path=None, stop_event=None, finish_event=None):
                raise OSError("no microphone")

        voice, events = self.make_voice(Broken())

        voice.start_recording()
        error = wait_for(events, "voice_error")

        self.assertEqual(error["category"], "microphone_unavailable")
        self.assertIn("microphone", error["message"].lower())
        self.assertFalse(voice.recording)

    def test_transcription_failure_and_empty_transcription(self):
        voice, events = self.make_voice(
            DiagnosticsRecorder(),
            FakeRecognizer(error=RuntimeError("whisper failed")),
        )
        voice.start_recording()
        error = wait_for(events, "voice_error")
        self.assertEqual(error["category"], "transcription_failed")
        self.assertIn("understand", error["message"].lower())
        self.assertFalse(voice.recording)

        voice2, events2 = self.make_voice(
            DiagnosticsRecorder(), FakeRecognizer(text="   ")
        )
        voice2.start_recording()
        error2 = wait_for(events2, "voice_error")
        self.assertEqual(error2["category"], "empty_transcription")
        self.assertTrue(error2["diagnostics"]["transcription_empty"])
        self.assertFalse(voice2.recording)

    def test_old_recorder_without_new_keywords_still_works(self):
        class OldRecorder:
            def record(self, path=None, stop_event=None, finish_event=None):
                return True

        events = queue.Queue()
        voice = VoiceService(
            events=events,
            recorder=OldRecorder(),
            recognizer=FakeRecognizer("open notepad"),
            speaker=FakeSpeaker(),
        )

        self.assertTrue(voice.start_recording())
        speech = wait_for(events, "speech")

        self.assertIsNotNone(speech)
        self.assertEqual(speech["text"], "open notepad")
        self.assertEqual(speech["diagnostics"]["recording_id"], 1)
        self.assertFalse(voice.recording)


class SyntheticStream:
    def __init__(self, reader):
        self._reader = reader

    def read(self, size):
        return self._reader(size)


class RecorderDiagnosticsTests(unittest.TestCase):

    def test_silence_fills_no_speech_diagnostics(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "command.wav"
            diagnostics = {}

            def reader(size):
                return np.zeros((size, 1), dtype=np.int16), False

            recorder = VoiceRecorder()
            recorder.start_timeout = 0.0
            recorded = recorder.record_from_stream(
                SyntheticStream(reader),
                output,
                read_size=512,
                diagnostics=diagnostics,
            )

            self.assertFalse(recorded)
            self.assertEqual(diagnostics["failure"], "no_speech")
            self.assertIs(diagnostics["speech_detected"], False)
            self.assertTrue(set(diagnostics).issubset(SAFE_KEYS))
            self.assertEqual(diagnostics["recording_duration"], 0.0)
            self.assertGreaterEqual(diagnostics["audio_rms_peak"], 0.0)

    def test_speech_fills_duration_peak_and_clean_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "command.wav"
            diagnostics = {}
            finish = threading.Event()
            reads = 0

            def reader(size):
                nonlocal reads
                reads += 1

                if reads >= 8:
                    finish.set()

                return np.full((size, 1), 1200, dtype=np.int16), False

            recorder = VoiceRecorder()
            recorded = recorder.record_from_stream(
                SyntheticStream(reader),
                output,
                finish_event=finish,
                read_size=512,
                diagnostics=diagnostics,
            )

            self.assertTrue(recorded)
            self.assertTrue(output.exists())
            self.assertEqual(diagnostics["failure"], "")
            self.assertIs(diagnostics["speech_detected"], True)
            self.assertGreater(diagnostics["recording_duration"], 0.0)
            self.assertGreater(diagnostics["audio_rms_peak"], 0.0)
            self.assertTrue(set(diagnostics).issubset(SAFE_KEYS))


if __name__ == "__main__":
    unittest.main()

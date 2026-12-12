"""Tests for the continuous microphone listener.

No real microphone, wake-word model or speaker is used. The tests check that
one stream is opened, that a command is emitted, that continuous follow-ups
need no wake word, and that a time limit and microphone errors are handled.
"""

import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np

from config.settings import Settings
from speech.continuous_listener import ContinuousVoiceListener
from speech.recorder import VoiceRecorder


class FakeStream:
    def __init__(self, reader=None):
        self.reader = reader or (
            lambda size: (
                np.zeros((size, 1), dtype=np.int16),
                False,
            )
        )
        self.closed = False
        self.stopped = False
        self.starts = 0
        self.stops = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def read(self, size):
        time.sleep(0.001)
        return self.reader(size)

    def stop(self):
        self.stopped = True
        self.stops += 1

    def start(self):
        self.stopped = False
        self.starts += 1


class FakeModel:
    def __init__(self, scores=None):
        self.scores = list(scores or [])
        self.calls = 0
        self.resets = 0

    def predict(self, audio):
        self.calls += 1
        score = self.scores.pop(0) if self.scores else 0.0
        return {"hey_jarvis": score}

    def reset(self):
        self.resets += 1


class FakeRecorder:
    def __init__(self, results=None):
        self.results = list(results or [True])
        self.calls = 0
        self.paths = []

    def record_from_stream(
        self,
        stream,
        output_path,
        stop_event=None,
        finish_event=None,
        read_size=None,
    ):
        self.calls += 1
        self.paths.append(str(output_path))
        return self.results.pop(0) if self.results else False


def wait_for(events, kind, timeout=3.0):
    end = time.monotonic() + timeout

    while time.monotonic() < end:
        try:
            event = events.get(timeout=0.05)
        except queue.Empty:
            continue

        if event.get("type") == kind:
            return event

    return None


class ListenerTests(unittest.TestCase):
    def make_listener(self, **kwargs):
        events = queue.Queue()
        stream = FakeStream()
        model = FakeModel([0.95])
        recorder = kwargs.pop("recorder", FakeRecorder())
        listener = ContinuousVoiceListener(
            events=events,
            recorder=recorder,
            model_factory=lambda: model,
            stream_factory=lambda: stream,
            **kwargs,
        )
        return listener, events, stream, model, recorder

    def test_wake_word_records_on_the_same_stream(self):
        listener, events, stream, model, recorder = self.make_listener()

        self.assertTrue(listener.start("wake"))
        command = wait_for(events, "voice_command")

        self.assertIsNotNone(command)
        self.assertEqual(recorder.calls, 1)
        self.assertEqual(stream.starts, 0)
        self.assertTrue(stream.stopped)
        self.assertEqual(model.calls, 1)

        listener.stop()
        self.assertTrue(stream.closed)

    def test_wake_word_can_trigger_again_after_a_reply(self):
        listener, events, stream, model, recorder = self.make_listener(
            recorder=FakeRecorder([True, True]),
            cooldown=0.0,
        )
        model.scores = [0.95, 0.0, 0.95]

        self.assertTrue(listener.start("wake"))
        first = wait_for(events, "voice_command")
        self.assertIsNotNone(first)

        listener.resume()
        second = wait_for(events, "voice_command")

        self.assertIsNotNone(second)
        self.assertEqual(recorder.calls, 2)

        listener.stop()

    def test_wake_cooldown_blocks_a_second_trigger(self):
        listener, events, stream, model, recorder = self.make_listener()
        listener._last_detection = time.monotonic()
        model.scores = [0.95]

        self.assertFalse(
            listener._is_wake_word(
                np.zeros(1280, dtype=np.int16), model
            )
        )

    def test_threshold_is_configurable(self):
        listener, events, stream, model, recorder = self.make_listener(
            threshold=0.9,
        )
        listener._last_detection = 0.0
        model.scores = [0.5]

        self.assertFalse(
            listener._is_wake_word(
                np.zeros(1280, dtype=np.int16), model
            )
        )

    def test_continuous_mode_accepts_two_commands_without_the_wake_word(self):
        listener, events, stream, model, recorder = self.make_listener(
            recorder=FakeRecorder([True, True]),
        )

        self.assertTrue(listener.start("continuous"))
        first = wait_for(events, "voice_command")
        self.assertIsNotNone(first)
        self.assertEqual(first["mode"], "continuous")

        listener.resume()
        second = wait_for(events, "voice_command")
        self.assertIsNotNone(second)
        self.assertEqual(recorder.calls, 2)
        self.assertEqual(model.calls, 0)

        listener.stop()

    def test_send_finishes_the_current_command(self):
        events = queue.Queue()

        class FinishRecorder:
            def record_from_stream(
                self,
                stream,
                output_path,
                stop_event=None,
                finish_event=None,
                read_size=None,
            ):
                finish_event.wait(2)
                return True

        listener = ContinuousVoiceListener(
            events=events,
            recorder=FinishRecorder(),
            model_factory=lambda: FakeModel(),
            stream_factory=lambda: FakeStream(),
        )

        self.assertTrue(listener.start("continuous"))
        time.sleep(0.05)
        self.assertTrue(listener.finish_recording())

        command = wait_for(events, "voice_command")

        self.assertIsNotNone(command)
        self.assertEqual(command["mode"], "continuous")

        listener.stop()

    def test_continuous_mode_returns_to_wake_after_timeout(self):
        listener, events, stream, model, recorder = self.make_listener(
            recorder=FakeRecorder([False]),
            conversation_timeout=0.12,
        )

        self.assertTrue(listener.start("continuous"))
        timeout = wait_for(events, "conversation_timeout")

        self.assertIsNotNone(timeout)
        self.assertEqual(listener.mode, "wake")
        self.assertFalse(listener.continuous)

        listener.stop()

    def test_microphone_failure_is_reported_and_bounded(self):
        events = queue.Queue()

        def broken_stream():
            raise OSError("device removed")

        listener = ContinuousVoiceListener(
            events=events,
            recorder=FakeRecorder(),
            model_factory=lambda: FakeModel(),
            stream_factory=broken_stream,
            recovery_attempts=1,
            recovery_delay=0.01,
        )

        self.assertTrue(listener.start("wake"))

        error = None
        states = []
        end = time.monotonic() + 3.0

        while time.monotonic() < end and error is None:
            try:
                event = events.get(timeout=0.1)
            except queue.Empty:
                continue

            if event.get("type") == "voice_state":
                states.append(event.get("state"))
            elif event.get("type") == "voice_error":
                error = event

        self.assertIsNotNone(error)
        self.assertIn("microphone", error["message"].lower())
        self.assertIn("unavailable", states)

        listener.stop()


class RecorderTests(unittest.TestCase):
    def test_finish_event_keeps_the_recorded_speech(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "command.wav"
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
                FakeStream(reader),
                output,
                finish_event=finish,
                read_size=512,
            )

            self.assertTrue(recorded)
            self.assertTrue(output.exists())
            self.assertGreater(output.stat().st_size, 44)

    def test_record_from_stream_keeps_preroll_and_stops_after_silence(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "command.wav"
            audio = [0] * 5 + [1200] * 5 + [0] * 20
            index = 0

            def reader(size):
                nonlocal index
                value = audio[index] if index < len(audio) else 0
                index += 1
                return (
                    np.full((size, 1), value, dtype=np.int16),
                    False,
                )

            recorder = VoiceRecorder()
            stream = FakeStream(reader)

            recorded = recorder.record_from_stream(
                stream,
                output,
                read_size=Settings.WAKE_CHUNK_SIZE,
            )

            self.assertTrue(recorded)
            self.assertTrue(output.is_file())
            self.assertGreater(output.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()

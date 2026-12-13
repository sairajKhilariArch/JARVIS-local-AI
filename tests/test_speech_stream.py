"""Live sentence streaming: queue, order, stop, fallback, states."""

import threading
import time
import unittest

from voice.speech_agent import SpeechAgent


class FakeEngine:
    """Speaks fast or slow, records every sentence, can fail.

    speak() waits on a stop flag, like sd.wait() does: stop() wakes it
    at once and it returns False for the cut sentence, so a cancelled
    sentence is never recorded as spoken.
    """

    engine_id = "piper"

    def __init__(self, delay=0.0, fail=False):
        self.delay = delay
        self.fail = fail
        self.spoken = []
        self.stopped = False
        self.loaded_count = 0
        self._spoken_at = []
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._wake.set()
        self._stop = threading.Event()

    def load(self):
        if self.loaded_count == 0:
            self.loaded_count = 1
        return True

    @property
    def loaded(self):
        return self.loaded_count > 0

    def unload(self):
        return True

    def speak(self, text, language=None):
        if self.fail:
            return False
        self._stop.clear()
        self._wake.wait(timeout=2.0)
        if self._stop.is_set():
            return False
        started = time.monotonic()
        if self.delay:
            self._stop.wait(timeout=self.delay)
        if self._stop.is_set():
            return False
        with self._lock:
            self.spoken.append(text)
            self._spoken_at.append((started, time.monotonic()))
        return True

    def stop(self):
        self.stopped = True
        self._stop.set()
        self._wake.set()


def wait_for(predicate, timeout=5.0):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class StreamSessionTests(unittest.TestCase):

    def make_agent(self, engine):
        return SpeechAgent(engines={"piper": engine})

    def test_sentences_spoken_in_order_from_chunks(self):
        engine = FakeEngine()
        agent = self.make_agent(engine)
        agent.stream_begin(language="en")
        agent.stream_feed("Hello wor")
        agent.stream_feed("ld! Next part")
        agent.stream_feed(" here. One more bit")
        agent.stream_finish()
        self.assertTrue(wait_for(lambda: not agent.stream_active()))
        self.assertEqual(
            engine.spoken,
            ["Hello world!", "Next part here.", "One more bit"],
        )
        status = agent.stream_status()
        self.assertEqual(status["state"], "completed")
        self.assertEqual(status["spoken"], 3)
        self.assertEqual(status["failed"], 0)
        self.assertIsNotNone(status["first_audio_s"])
        self.assertIsNotNone(status["avg_sentence_s"])

    def test_no_overlap_and_single_load(self):
        engine = FakeEngine(delay=0.08)
        agent = self.make_agent(engine)
        agent.stream_begin(language="en")
        agent.stream_feed("One here. Two here. Three here. Four tail")
        agent.stream_finish()
        self.assertTrue(wait_for(lambda: not agent.stream_active()))
        self.assertEqual(len(engine.spoken), 4)
        self.assertEqual(engine.loaded_count, 1)
        # Each sentence starts only after the previous one ended.
        for (_, prev_end), (next_start, _) in zip(
            engine._spoken_at, engine._spoken_at[1:]
        ):
            self.assertGreaterEqual(next_start, prev_end - 0.001)

    def test_stop_drops_queued_sentences(self):
        engine = FakeEngine(delay=0.5)
        agent = self.make_agent(engine)
        agent.stream_begin(language="en")
        agent.stream_feed("First sentence here. Second queued. Third queued tail")
        agent.stream_finish()
        time.sleep(0.15)
        self.assertTrue(agent.stop())
        self.assertTrue(wait_for(lambda: not agent.stream_active()))
        status = agent.stream_status()
        self.assertEqual(status["state"], "interrupted")
        self.assertLess(status["spoken"], 3)
        self.assertTrue(engine.stopped)

    def test_new_session_kills_old_one(self):
        engine = FakeEngine(delay=0.4)
        agent = self.make_agent(engine)
        agent.stream_begin(language="en")
        agent.stream_feed("Old first. Old second. Old third tail")
        agent.stream_finish()
        time.sleep(0.05)
        agent.stream_begin(language="en")
        agent.stream_feed("New only sentence here. New tail bit")
        agent.stream_finish()
        self.assertTrue(wait_for(lambda: not agent.stream_active()))
        joined = " ".join(engine.spoken)
        self.assertIn("New only sentence here.", joined)
        self.assertNotIn("Old third", joined)

    def test_markdown_never_reaches_engine(self):
        engine = FakeEngine()
        agent = self.make_agent(engine)
        agent.stream_begin(language="en")
        agent.stream_feed("**Bold** word here 🎉. Next `code` bit")
        agent.stream_finish()
        self.assertTrue(wait_for(lambda: not agent.stream_active()))
        for sentence in engine.spoken:
            self.assertNotIn("**", sentence)
            self.assertNotIn("`", sentence)
            self.assertNotIn("🎉", sentence)
        self.assertIn("Bold word here.", engine.spoken)

    def test_failed_engine_falls_back_to_piper_per_sentence(self):
        dead = FakeEngine(fail=True)
        dead.engine_id = "maya"
        good = FakeEngine()
        agent = SpeechAgent(
            engines={"maya": dead, "piper": good}, active_engine="maya"
        )
        agent.stream_begin(language="hi")
        agent.stream_feed("नमस्ते दुनिया। दूसरा वाक्य यहाँ")
        agent.stream_finish()
        self.assertTrue(wait_for(lambda: not agent.stream_active()))
        self.assertEqual(len(good.spoken), 2)
        self.assertEqual(agent.stream_status()["spoken"], 2)

    def test_all_engines_fail_gives_error_state(self):
        engine = FakeEngine(fail=True)
        agent = self.make_agent(engine)
        agent.stream_begin(language="en")
        agent.stream_feed("Hello there now. Goodbye tail bit")
        agent.stream_finish()
        self.assertTrue(wait_for(lambda: not agent.stream_active()))
        status = agent.stream_status()
        self.assertEqual(status["state"], "error")
        self.assertEqual(status["failed"], 2)
        self.assertTrue(agent.last_error)

    def test_begin_loads_nothing_and_cancel_is_safe(self):
        engine = FakeEngine()
        agent = self.make_agent(engine)
        agent.stream_begin(language="en")
        self.assertEqual(engine.loaded_count, 0)
        self.assertFalse(agent.stream_cancel() is False)
        self.assertTrue(wait_for(lambda: not agent.stream_active()))
        self.assertEqual(engine.spoken, [])


if __name__ == "__main__":
    unittest.main()

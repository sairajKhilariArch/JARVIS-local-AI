"""Diagnostics tests: rotating log, redaction, failure safety, UI independence."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app.saarthi.store import RunMonitorStore
from app.saarthi.worker import SaarthiConnectionWorker
from tests.test_saarthi_monitoring import (
    RUN_ID,
    TEST_TOKEN,
    FakeMonitorClient,
    MonitorWorkerTestCase,
    enabled_config,
    make_detail,
    queue as test_queue,
)


class ExplodingClient:
    def __init__(self, message=None):
        self.message = message or "Unexpected error for diagnostics test"

    def check_connection(self):
        raise ValueError(self.message)

    def get_run(self, run_id):
        return make_detail("running")

    def close(self):
        pass


class DiagnosticsTests(MonitorWorkerTestCase):
    def setUp(self):
        super().setUp()
        self.log_path = Path(self.temp.name) / "logs" / "saarthi_diagnostics.log"

    def make_worker(self, client=None, events=None, store=None):
        worker = SaarthiConnectionWorker(
            enabled_config(poll_interval=0.2),
            client=client if client is not None else ExplodingClient(),
            events=events if events is not None else test_queue.Queue(),
            run_store=store if store is not None else self._fresh_store(),
            diag_log_path=self.log_path,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        return worker

    def wait_for_text(self, text, timeout=3.0):
        deadline = time.monotonic() + timeout
        content = ""
        while time.monotonic() < deadline:
            if self.log_path.exists():
                content = self.log_path.read_text(encoding="utf-8")
                if text in content:
                    return content
            time.sleep(0.05)
        return content

    def test_worker_writes_redacted_diagnostics(self):
        worker = self.make_worker(
            client=ExplodingClient(f"boom Bearer {TEST_TOKEN} in message")
        )
        self.assertTrue(worker.start())
        content = self.wait_for_text("connection check raised")
        self.assertIn("connection check raised ValueError", content)
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertNotIn(TEST_TOKEN, self.log_path.read_text(encoding="utf-8"))

    def test_rotating_handler_limits(self):
        worker = self.make_worker()
        handler = worker._diag_handler
        self.assertIsNotNone(handler)
        self.assertEqual(handler.maxBytes, 1_048_576)
        self.assertEqual(handler.backupCount, 3)
        self.assertEqual(Path(handler.baseFilename), self.log_path)

    def test_logging_failure_does_not_crash_worker(self):
        """A broken logger must not raise into the worker."""
        worker = self.make_worker()
        broken = mock.Mock()
        broken.info.side_effect = RuntimeError("disk full")
        worker._diag_log = broken
        # Must not raise.
        worker._log_diagnostic("message")
        self.assertTrue(worker._diag_log is broken)

        # And a log path that cannot be opened must not stop the worker.
        blocker = Path(self.temp.name) / "not_a_file"
        blocker.mkdir(parents=True, exist_ok=True)
        bad = SaarthiConnectionWorker(
            enabled_config(),
            client=ExplodingClient(),
            events=test_queue.Queue(),
            run_store=self._fresh_store(),
            diag_log_path=blocker,  # a directory, so the handler fails
        )
        self.addCleanup(lambda: bad.stop(timeout=3.0))
        self.assertTrue(bad.start())
        time.sleep(0.2)
        self.assertTrue(bad.stop(timeout=3.0))

    def test_logging_continues_without_ui_events(self):
        """The log works when no UI consumes events."""
        tiny = test_queue.Queue(maxsize=1)
        worker = self.make_worker(
            client=FakeMonitorClient({RUN_ID: [make_detail("running")]}),
            events=tiny,
        )
        self.assertTrue(worker.start())
        content = self.wait_for_text("connection check reachable")
        self.assertIn("connection check reachable", content)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_log_continues_after_ui_closes(self):
        """Closing the UI (no more polls) does not stop the log."""
        events = test_queue.Queue(maxsize=1)
        worker = self.make_worker(
            client=FakeMonitorClient({}), events=events
        )
        self.assertTrue(worker.start())
        # The UI never polls; the queue fills and events are dropped.
        content = self.wait_for_text("connection check reachable")
        self.assertNotEqual(content, "")
        self.assertTrue(worker.stop(timeout=3.0))
        # A log written after the "UI closed" is still on disk.
        content = self.log_path.read_text(encoding="utf-8")
        self.assertIn("stop finished=True", content)

    def test_stopping_one_worker_keeps_another_workers_log(self):
        first = self.make_worker()
        second = self.make_worker()
        self.assertTrue(first.start())
        self.assertTrue(second.start())
        self.wait_for_text("connection check reachable", timeout=3.0)
        self.assertTrue(first.stop(timeout=3.0))
        second._log_diagnostic("second worker still logging")
        content = self.wait_for_text("second worker still logging")
        self.assertIn("second worker still logging", content)
        self.assertTrue(second.stop(timeout=3.0))


if __name__ == "__main__":
    unittest.main()

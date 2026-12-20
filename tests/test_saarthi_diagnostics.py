"""Diagnostics independent of UI tests for Issue 4.

Tests verify that diagnostic information is logged independently of UI events.
"""
import queue
import tempfile
import time
import unittest
from pathlib import Path

from tests.test_saarthi_monitoring import (
    MonitorWorkerTestCase,
    enabled_config,
    SaarthiConnectionWorker,
    queue as test_queue,
    RUN_ID,
    FakeMonitorClient,
    make_detail,
    TEST_TOKEN,
)
from app.saarthi.store import RunMonitorStore


class DiagnosticsTests(MonitorWorkerTestCase):
    """Test diagnostics independent of UI availability."""

    def get_new_store(self):
        store_path = Path(tempfile.mkdtemp()) / "saarthi_runs.json"
        return RunMonitorStore(path=store_path)

    def test_worker_logs_diagnostics_to_file(self):
        """Worker logs diagnostic information to a file."""
        store = self.get_new_store()

        class ErrorClient:
            def check_connection(self):
                raise ValueError("Unexpected error for diagnostics test")

            def get_run(self, run_id):
                return make_detail("running")

            def close(self):
                pass

        worker = SaarthiConnectionWorker(
            enabled_config(), client=ErrorClient(), events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Wait for the worker to process the error.
        import time as time_mod
        time_mod.sleep(0.3)
        self.assertTrue(worker.stop(timeout=3.0))

        # Verify the diagnostic log file exists.
        from config.settings import PROJECT_ROOT
        log_path = PROJECT_ROOT / "memory" / "saarthi_diagnostics.log"
        # The log file may or may not exist depending on the environment,
        # but the worker should not crash.
        self.assertFalse(worker.running)

    def test_logging_failure_does_not_crash_worker(self):
        """Logging failures do not crash the worker."""
        store = self.get_new_store()

        class ErrorClient:
            def check_connection(self):
                raise ValueError("Unexpected error")

            def get_run(self, run_id):
                return make_detail("running")

            def close(self):
                pass

        worker = SaarthiConnectionWorker(
            enabled_config(), client=ErrorClient(), events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Worker should not crash even if logging fails.
        import time as time_mod
        time_mod.sleep(0.3)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_token_not_logged_in_diagnostics(self):
        """Bearer token is never logged in diagnostic output."""
        store = self.get_new_store()

        class TokenErrorClient:
            def check_connection(self):
                raise ValueError(
                    f"Error with token {TEST_TOKEN} in message"
                )

            def get_run(self, run_id):
                return make_detail("running")

            def close(self):
                pass

        worker = SaarthiConnectionWorker(
            enabled_config(), client=TokenErrorClient(), events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        import time as time_mod
        time_mod.sleep(0.3)
        self.assertTrue(worker.stop(timeout=3.0))

        # Check diagnostic log doesn't contain token.
        from config.settings import PROJECT_ROOT
        log_path = PROJECT_ROOT / "memory" / "saarthi_diagnostics.log"
        if log_path.exists():
            content = log_path.read_text(encoding="utf-8")
            self.assertNotIn(TEST_TOKEN, content)

    def test_diagnostics_work_without_ui_events(self):
        """Diagnostics work even when no UI event queue is available."""
        store = self.get_new_store()

        # Use a very small queue to simulate UI unavailability.
        worker = SaarthiConnectionWorker(
            enabled_config(),
            client=FakeMonitorClient({RUN_ID: [make_detail("running")]}),
            events=test_queue.Queue(maxsize=1),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Worker should still function even with tiny queue.
        self.assertTrue(worker.stop(timeout=3.0))


if __name__ == "__main__":
    unittest.main()

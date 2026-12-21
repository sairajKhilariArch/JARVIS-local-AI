"""Worker shutdown concurrency tests for Issue 2.

Tests verify that closing the HTTP session from the shutdown thread
while another thread is using it is safe.
"""
import threading
import time
import unittest

from tests.test_saarthi_monitoring import (
    MonitorWorkerTestCase,
    enabled_config,
    SaarthiConnectionWorker,
    queue as test_queue,
    wait_for_event,
    make_detail,
    TEST_TOKEN,
    RUN_ID,
    FakeMonitorClient,
)
from app.saarthi.client import SaarthiClient, SaarthiConfigurationError, SaarthiTimeoutError


class ShutdownConcurrencyTests(MonitorWorkerTestCase):
    """Test safe shutdown with HTTP session management."""

    def test_shutdown_during_blocked_request_succeeds(self):
        """Worker stop closes session, interrupting blocked get_run call."""
        # Create a client that blocks on get_run until session.close() is called.
        class BlockingClient:
            def __init__(self):
                self.closed = False
                self.get_run_lock = threading.Lock()
                self.get_run_condition = threading.Condition(self.get_run_lock)

            def check_connection(self):
                from tests.test_saarthi_monitoring import (
                    ConnectionStatus,
                )
                return ConnectionStatus(
                    reachable=True,
                    authenticated=True,
                    api_version="1",
                    host_id="00000000-0000-4000-8000-000000000000",
                    product="Saarthi Studio",
                )

            def get_run(self, run_id):
                """Block until session.close() is called or timeout."""
                with self.get_run_lock:
                    # Wait for close signal or timeout.
                    waited = self.get_run_condition.wait_for(
                        lambda: self.closed,
                        timeout=60.0,
                    )
                if not self.closed:
                    raise SaarthiTimeoutError("get_run timeout without close")
                # After close, return a detail.
                from tests.test_saarthi_monitoring import (
                    make_detail,
                    RUN_STATUSES,
                    RunDetail,
                )
                return make_detail("succeeded")

            def close(self):
                """Signal shutdown and close session."""
                with self.get_run_lock:
                    self.closed = True
                    self.get_run_condition.notify_all()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        client = BlockingClient()
        worker = SaarthiConnectionWorker(
            enabled_config(),
            client=client,
            events=test_queue.Queue(),
            run_store=self._fresh_store(),
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())

        # Wait for the first poll cycle to start a blocked get_run.
        import time as time_mod
        time_mod.sleep(0.5)

        # Now request shutdown. The session close should interrupt get_run.
        shutdown_result = worker.stop(timeout=5.0)

        # Shutdown should succeed (the session close interrupted get_run).
        self.assertTrue(shutdown_result)
        # Worker should not be running after shutdown.
        self.assertFalse(worker.running)

    def test_repeated_stop_calls_are_safe(self):
        """Multiple stop() calls must not crash."""
        worker = self.start_worker(enabled_config())
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)
        # Second stop.
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)
        # Third stop.
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)

    def test_restart_after_shutdown(self):
        """A new worker can be started after a previous one is shut down."""
        worker = self.start_worker(enabled_config())
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)
        # Restart with a new worker.
        new_worker = self.start_worker(enabled_config())
        self.assertTrue(new_worker.running)
        # Stop again.
        self.assertTrue(new_worker.stop(timeout=3.0))
        self.assertFalse(new_worker.running)

    def test_shutdown_session_close_idempotent(self):
        """Session close can be called multiple times safely."""
        class SafeCloseClient:
            def __init__(self):
                self._close_calls = 0

            def check_connection(self):
                from tests.test_saarthi_monitoring import ConnectionStatus
                return ConnectionStatus(
                    reachable=True,
                    authenticated=True,
                    api_version="1",
                    host_id="00000000-0000-4000-8000-000000000000",
                    product="Saarthi Studio",
                )

            def get_run(self, run_id):
                raise SaarthiTimeoutError("blocked")

            def close(self):
                self._close_calls += 1
                # Calling close multiple times is safe.

        client = SafeCloseClient()
        worker = SaarthiConnectionWorker(
            enabled_config(), client=client, run_store=self._fresh_store()
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Call stop twice.
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)


if __name__ == "__main__":
    unittest.main()

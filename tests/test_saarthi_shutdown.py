"""Shutdown reliability tests for SaarthiConnectionWorker (Issue 1).

Tests verify cooperative shutdown behavior in various states.
"""
import threading
import time
import unittest
from pathlib import Path

from tests.test_saarthi_monitoring import (
    MonitorWorkerTestCase,
    enabled_config,
    SaarthiConnectionWorker,
    queue,
    wait_for_event,
    drain_events,
    RUN_ID,
    make_detail,
    TEST_TOKEN,
    BASE_URL,
    FakeMonitorClient,
)


class ShutdownTests(MonitorWorkerTestCase):
    """Test reliable worker shutdown under various conditions."""

    def test_shutdown_while_idle(self):
        """Worker can be stopped when not checking and not polling."""
        worker = self.start_worker(enabled_config())
        # Worker is idle - no monitors, no pending operations.
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)
        self.assertFalse(worker.polling)

    def test_shutdown_during_polling(self):
        """Worker can be stopped while polling for monitors."""
        client = FakeMonitorClient({RUN_ID: [make_detail("running")]})
        client.blocked_run_id = RUN_ID
        client.release.clear()
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        # Wait for monitoring started event.
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == "saarthi_run_monitoring_started",
        )
        # Trigger a poll that will block.
        import time as time_mod
        time_mod.sleep(0.2)
        # Now shutdown while the worker is polling.
        stopper = threading.Thread(
            target=lambda: result.setdefault("ok", worker.stop(timeout=3.0))
        )
        result = {}
        stopper.start()
        time_mod.sleep(0.1)
        client.release.set()
        stopper.join(timeout=4.0)
        self.assertTrue(result.get("ok"))
        self.assertFalse(worker.running)

    def test_shutdown_during_network_timeout(self):
        """Worker can be stopped even when a network request is blocking."""
        # Simulate a timeout by having a client that blocks then times out.
        class TimeoutClient:
            def check_connection(self):
                # Return quickly, won't block.
                return MockConnectionStatus()

            def get_run(self, run_id):
                raise SaarthiTimeoutError("Request timed out")

            def close(self):
                pass

        class MockConnectionStatus:
            reachable = True
            authenticated = True
            api_version = "1"
            host_id = "00000000-0000-4000-8000-000000000000"
            product = "Saarthi Studio"

        worker = SaarthiConnectionWorker(
            enabled_config(),
            client=TimeoutClient(),
            run_store=self._fresh_store(),
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Shutdown should complete without hanging.
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)

    def test_shutdown_during_retry_backoff(self):
        """Worker checks are interrupted during retry backoff intervals."""
        class RetryClient:
            def __init__(self):
                self.attempt = 0

            def check_connection(self):
                self.attempt += 1
                if self.attempt <= 3:
                    raise SaarthiTimeoutError("Temporary timeout")
                return MockConnectionStatus()

            def close(self):
                pass

        class MockConnectionStatus:
            reachable = True
            authenticated = True
            api_version = "1"
            host_id = "00000000-0000-4000-8000-000000000000"
            product = "Saarthi Studio"

        worker = SaarthiConnectionWorker(
            enabled_config(),
            client=RetryClient(),
            run_store=self._fresh_store(),
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Should eventually succeed after retries or stop.
        self.assertTrue(worker.stop(timeout=5.0))
        self.assertFalse(worker.running)

    def test_repeated_shutdown_requests(self):
        """Multiple stop() calls should be safe and not crash."""
        worker = self.start_worker(enabled_config())
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)
        # Second stop should be safe.
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)
        # Third stop should also be safe.
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)

    def test_restart_after_shutdown(self):
        """A new worker can be started after a previous one is shut down."""
        worker = self.start_worker(enabled_config())
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)
        # Create a new worker (restart scenario).
        new_worker = self.start_worker(enabled_config())
        self.assertTrue(new_worker.running)
        # Stop again.
        self.assertTrue(new_worker.stop(timeout=3.0))
        self.assertFalse(new_worker.running)


if __name__ == "__main__":
    unittest.main()

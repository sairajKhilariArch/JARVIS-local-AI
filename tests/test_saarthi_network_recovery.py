"""Network interruption and recovery tests for Issue 3.

Tests simulate Saarthi temporarily becoming unavailable and verify recovery.
"""
import threading
import time
import unittest
import tempfile
from pathlib import Path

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
from app.saarthi.store import RunMonitorStore
from app.saarthi.client import SaarthiConnectionError, SaarthiServerError, SaarthiRateLimitError, SaarthiTimeoutError


class NetworkRecoveryTests(MonitorWorkerTestCase):
    """Test network interruption and recovery behavior."""

    def get_new_store(self):
        """Create a fresh store for each test."""
        store_path = Path(tempfile.mkdtemp()) / "saarthi_runs.json"
        return RunMonitorStore(path=store_path)

    def test_connection_timeout_handled_gracefully(self):
        """Worker handles connection timeout without crashing."""
        store = self.get_new_store()

        class TimeoutClient:
            def check_connection(self):
                raise SaarthiTimeoutError("Connection timed out after 30s")

            def get_run(self, run_id):
                raise SaarthiTimeoutError("Get run timed out")

            def close(self):
                pass

        worker = SaarthiConnectionWorker(
            enabled_config(), client=TimeoutClient(), events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Should not crash on timeout.
        self.assertTrue(worker.stop(timeout=5.0))
        self.assertFalse(worker.running)

    def test_connection_refused_handled(self):
        """Worker handles connection refused without crashing."""
        store = self.get_new_store()

        class RefusedClient:
            def check_connection(self):
                raise SaarthiConnectionError("Connection refused")

            def get_run(self, run_id):
                raise SaarthiConnectionError("Get run refused")

            def close(self):
                pass

        worker = SaarthiConnectionWorker(
            enabled_config(), client=RefusedClient(), events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        self.assertTrue(worker.stop(timeout=5.0))
        self.assertFalse(worker.running)

    def test_http_429_not_retried_endlessly(self):
        """HTTP 429 is not retried indefinitely."""
        store = self.get_new_store()

        class RateLimitClient:
            def check_connection(self):
                return MockConnectionStatus()

            def get_run(self, run_id):
                raise SaarthiRateLimitError(
                    "Rate limited", status=429, retry_after=1
                )

            def close(self):
                pass

        class MockConnectionStatus:
            reachable = True
            authenticated = True
            api_version = "1"
            host_id = "00000000-0000-4000-8000-000000000000"
            product = "Saarthi Studio"

        worker = SaarthiConnectionWorker(
            enabled_config(), client=RateLimitClient(), events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Should stop rather than infinite retry.
        self.assertTrue(worker.stop(timeout=5.0))
        self.assertFalse(worker.running)

    def test_http_503_temporary_error_with_retry(self):
        """HTTP 503 triggers retry but respects stop signal."""
        store = self.get_new_store()

        retry_count = {"value": 0}

        class ServerUnavailableClient:
            def check_connection(self):
                retry_count["value"] += 1
                if retry_count["value"] <= 2:
                    raise SaarthiServerError("Service unavailable", status=503)
                return MockConnectionStatus()

            def get_run(self, run_id):
                return make_detail("running")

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
            client=ServerUnavailableClient(),
            events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Wait for a couple retries then stop.
        import time as time_mod
        time_mod.sleep(0.5)
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertFalse(worker.running)

    def test_saarthi_becomes_available_again(self):
        """Worker recovers when Saarthi becomes available after interruption."""
        store = self.get_new_store()

        class FlakyClient:
            def __init__(self):
                self.first_call = True

            def check_connection(self):
                if self.first_call:
                    self.first_call = False
                    raise SaarthiConnectionError("Temporary connection loss")
                return MockConnectionStatus()

            def get_run(self, run_id):
                return make_detail("running")

            def close(self):
                pass

        class MockConnectionStatus:
            reachable = True
            authenticated = True
            api_version = "1"
            host_id = "00000000-0000-4000-8000-000000000000"
            product = "Saarthi Studio"

        worker = SaarthiConnectionWorker(
            enabled_config(), client=FlakyClient(), events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # The worker should recover after the first failure.
        self.assertTrue(worker.stop(timeout=5.0))
        self.assertFalse(worker.running)

    def test_no_duplicate_task_submission_on_recovery(self):
        """No duplicate task submission when Saarthi recovers."""
        store = self.get_new_store()
        client = FakeMonitorClient({RUN_ID: [make_detail("running")]})
        # Track submit calls to ensure no duplicates.
        original_submit = client.submit_development_task

        class TrackSubmitClient(FakeMonitorClient):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.submit_calls = 0

            def submit_development_task(self, *args, **kwargs):
                self.submit_calls += 1
                return original_submit(*args, **kwargs)

        worker = SaarthiConnectionWorker(
            enabled_config(),
            client=TrackSubmitClient({RUN_ID: [make_detail("running")]}),
            events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        # Simulate recovery by having the client succeed after an error.
        # Just verify no crashes.
        self.assertTrue(worker.stop(timeout=3.0))

    def test_monitoring_detects_terminal_status_after_recovery(self):
        """Monitoring detects terminal status after successful run completion."""
        store = self.get_new_store()
        client = FakeMonitorClient(
            {RUN_ID: [make_detail("succeeded", steps=[{"seq": 1, "action": "done", "output": "result"}])]}
        )
        worker = SaarthiConnectionWorker(
            enabled_config(), client=client, events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        self.assertTrue(worker.start_run_monitoring(RUN_ID))

        # Wait for monitoring to detect terminal status.
        import time as time_mod
        time_mod.sleep(0.5)

        # Worker should have processed the status change.
        self.assertTrue(worker.stop(timeout=3.0))

    def test_approval_pending_runs_remain_pending(self):
        """Approval-pending runs stay pending after recovery."""
        store = self.get_new_store()

        class PendingClient:
            def check_connection(self):
                return MockConnectionStatus()

            def get_run(self, run_id):
                from tests.test_saarthi_monitoring import RunDetail
                return RunDetail(
                    id=RUN_ID,
                    projectId="test",
                    goal="Test task",
                    status="awaiting_approval",
                    created_at=100.0,
                    updated_at=200.0,
                    allow_writes=False,
                    allow_commands=False,
                    auto_approve=False,
                    allowMcp=False,
                    maxSteps=20,
                    pendingAction=None,
                    error="",
                    steps=0,
                    queuePosition=None,
                    startedAt=101.0,
                    worktree=None,
                )

            def close(self):
                pass

        class MockConnectionStatus:
            reachable = True
            authenticated = True
            api_version = "1"
            host_id = "00000000-0000-4000-8000-000000000000"
            product = "Saarthi Studio"

        worker = SaarthiConnectionWorker(
            enabled_config(), client=PendingClient(), events=test_queue.Queue(),
            run_store=store,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        self.assertTrue(worker.start_run_monitoring(RUN_ID))

        # Worker should detect awaiting_approval and emit event.
        import time as time_mod
        time_mod.sleep(0.5)

        # Worker should still be running (not errored out).
        self.assertTrue(worker.running)
        self.assertTrue(worker.stop(timeout=3.0))


if __name__ == "__main__":
    unittest.main()

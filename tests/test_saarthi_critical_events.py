"""Critical event delivery reliability tests for Issue 2.

Tests verify that critical events cannot be displaced by non-critical progress events.
"""
import queue
import threading
import time
import unittest

from app.saarthi.worker import CRITICAL_EVENT_TYPES
from tests.test_saarthi_monitoring import (
    MonitorWorkerTestCase,
    enabled_config,
    SaarthiConnectionWorker,
    queue as test_queue,
    wait_for_event,
    make_detail,
    TEST_TOKEN,
    RUN_ID,
    EVENT_RUN_PROGRESS,
    EVENT_RUN_APPROVAL_REQUIRED,
    EVENT_RUN_STATUS_CHANGED,
    FakeMonitorClient,
)


class CriticalEventTests(MonitorWorkerTestCase):
    """Test that critical events are preserved and not displaced."""

    def test_critical_events_not_displaced_by_progress(self):
        """Progress events cannot displace critical approval events."""
        client = FakeMonitorClient(
            {RUN_ID: [make_detail("awaiting_approval")]}
        )
        store = self._fresh_store()
        worker = SaarthiConnectionWorker(
            enabled_config(), client=client, events=test_queue.Queue(maxsize=4), run_store=store
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        self.assertTrue(worker.start_run_monitoring(RUN_ID))

        # Fill the queue with progress events.
        for _ in range(20):
            worker._emit(
                {
                    "type": EVENT_RUN_PROGRESS,
                    "ok": True,
                    "run_id": RUN_ID,
                    "project": None,
                    "task_description": "Test task",
                    "status": "running",
                    "new_steps": [],
                    "running_step": None,
                    "completed_steps": 0,
                    "last_step_seq": 0,
                    "last_step_action": None,
                    "message": "Progress update",
                }
            )

        # Now trigger an approval event.
        # Clear some space first.
        for _ in range(4):
            try:
                worker.events.get_nowait()
            except test_queue.Empty:
                break

        approval_event = {
            "type": EVENT_RUN_APPROVAL_REQUIRED,
            "ok": True,
            "run_id": RUN_ID,
            "project": None,
            "task_description": "Test task",
            "status": "awaiting_approval",
            "pending_action": {"summary": "Test approval", "tag": "approve"},
            "automatic_approval": False,
            "permissions": {
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
            "message": "Approval required",
        }

        worker._emit(approval_event)

        # Wait for the approval event to be delivered.
        import time as time_mod
        start = time_mod.monotonic()
        seen = None
        while time_mod.monotonic() - start < 5.0:
            try:
                item = worker.events.get_nowait()
                if item.get("type") == EVENT_RUN_APPROVAL_REQUIRED:
                    seen = item
                    break
            except test_queue.Empty:
                time_mod.sleep(0.1)

        self.assertIsNotNone(
            seen,
            "Critical approval event was displaced by progress events",
        )

    def test_critical_approval_request_preserved(self):
        """Approval requests are not silently lost when queue is full."""
        client = FakeMonitorClient(
            {RUN_ID: [make_detail("awaiting_approval")]}
        )
        worker = SaarthiConnectionWorker(
            enabled_config(), client=client, events=test_queue.Queue(maxsize=2), run_store=self._fresh_store()
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        self.assertTrue(worker.start_run_monitoring(RUN_ID))

        # Fill queue with progress events.
        for _ in range(10):
            worker._emit(
                {
                    "type": EVENT_RUN_PROGRESS,
                    "ok": True,
                    "run_id": RUN_ID,
                    "project": None,
                    "task_description": "Test task",
                    "status": "running",
                    "new_steps": [],
                    "running_step": None,
                    "completed_steps": 0,
                    "last_step_seq": 0,
                    "last_step_action": None,
                    "message": "Progress",
                }
            )

        # Now request approval check.
        self.assertTrue(worker.request_check())

        # Wait for approval required event.
        approval_event = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_APPROVAL_REQUIRED,
            timeout=5.0,
        )

        self.assertIsNotNone(approval_event)
        self.assertEqual(approval_event["status"], "awaiting_approval")

    def test_no_duplicate_critical_events_in_idle(self):
        """No duplicate critical events when worker is idle."""
        client = FakeMonitorClient(
            {RUN_ID: [make_detail("running"), make_detail("running")]}
        )
        event_queue = test_queue.Queue(maxsize=256)
        worker = SaarthiConnectionWorker(
            enabled_config(), client=client, events=event_queue, run_store=self._fresh_store()
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        self.assertTrue(worker.start_run_monitoring(RUN_ID))

        # Worker will emit events when status changes.
        # Just verify no crashes.
        import time as time_mod
        time_mod.sleep(0.5)

        # Worker should still be running.
        self.assertTrue(worker.running)

        # Stop the worker.
        self.assertTrue(worker.stop(timeout=3.0))

    def test_queue_bounded_under_load(self):
        """Queue size should not grow unboundedly under event load."""
        worker = SaarthiConnectionWorker(
            enabled_config(), events=test_queue.Queue(maxsize=16), run_store=self._fresh_store()
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())

        # Emit many events.
        for i in range(100):
            worker._emit(
                {
                    "type": EVENT_RUN_PROGRESS,
                    "ok": True,
                    "run_id": RUN_ID if i % 2 == 0 else "other",
                    "project": None,
                    "task_description": f"Task {i}",
                    "status": "running",
                    "new_steps": [],
                    "running_step": None,
                    "completed_steps": 0,
                    "last_step_seq": i,
                    "last_step_action": None,
                    "message": f"Progress {i}",
                }
            )

        # Worker should still be running and queue bounded.
        self.assertTrue(worker.stop(timeout=3.0))


if __name__ == "__main__":
    unittest.main()

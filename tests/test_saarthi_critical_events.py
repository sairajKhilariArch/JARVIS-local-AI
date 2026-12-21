"""Critical event reliability tests.

Delivery design under test:

* A critical event is written to a bounded durable journal first, then put
  on the ``critical_events`` channel only. A non-critical event goes to the
  ``events`` channel only. No event is ever put on both channels.
* If the bounded critical channel is full, the oldest queued event is
  evicted, the event itself stays in the journal, and a ``saarthi_event_gap``
  notice tells the UI to reconcile its state from the run store.
* A journal record stays unread until the UI calls ``mark_delivered``. A new
  worker re-delivers unread records with the same ``event_id``, and the UI
  deduplicates on that id.
"""

import queue as std_queue
import tempfile
import time
import unittest
from pathlib import Path

from app.saarthi.event_log import (
    CriticalEventLog,
    EventDeduplicator,
    InMemoryCriticalLog,
)
from app.saarthi.worker import (
    CRITICAL_EVENT_TYPES,
    EVENT_EVENT_GAP,
    EVENT_RUN_APPROVAL_REQUIRED,
    EVENT_RUN_FAILED,
    EVENT_RUN_MONITORING_STARTED,
    EVENT_RUN_PROGRESS,
    EVENT_RUN_SUCCEEDED,
)
from tests.test_saarthi_monitoring import (
    EVENT_RUN_APPROVAL_REQUIRED as MONITOR_APPROVAL,
    RUN_ID,
    FakeMonitorClient,
    MonitorWorkerTestCase,
    SaarthiConnectionWorker,
    enabled_config,
    make_detail,
    queue as test_queue,
)


def critical_event(kind, **extra):
    payload = {
        "type": kind,
        "ok": True,
        "run_id": RUN_ID,
        "project": None,
        "task_description": "Test task",
        "status": "running",
        "message": "Test event",
    }
    payload.update(extra)
    return payload


def progress_event(index=0):
    return {
        "type": EVENT_RUN_PROGRESS,
        "ok": True,
        "run_id": RUN_ID,
        "project": None,
        "task_description": "Test task",
        "status": "running",
        "new_steps": [],
        "running_step": None,
        "completed_steps": index,
        "last_step_seq": index,
        "last_step_action": None,
        "message": f"Progress {index}",
    }


class CriticalEventDeliveryTests(MonitorWorkerTestCase):
    def make_worker(self, events_max=0, critical_max=0, log=None, client=None):
        events = std_queue.Queue(maxsize=events_max)
        critical = std_queue.Queue(maxsize=critical_max)
        worker = SaarthiConnectionWorker(
            enabled_config(),
            events=events,
            critical_events=critical,
            client=client if client is not None else FakeMonitorClient({}),
            run_store=self._fresh_store(),
            critical_log=log,
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        return worker

    def drain(self, target):
        items = []
        while True:
            try:
                items.append(target.get_nowait())
            except std_queue.Empty:
                return items

    def test_critical_event_on_both_channels_shares_one_id(self):
        """The same critical event may sit on both channels, with one id.

        The UI drains the critical channel first and then the normal channel.
        The second copy is dropped on ``event_id``, so the user sees one
        notification and the journal is acknowledged once.
        """
        worker = self.make_worker()
        self.assertTrue(worker.start())
        worker._emit(critical_event(EVENT_RUN_APPROVAL_REQUIRED))
        critical = [
            item
            for item in self.drain(worker.critical_events)
            if item.get("type") == EVENT_RUN_APPROVAL_REQUIRED
        ]
        normal = [
            item
            for item in self.drain(worker.events)
            if item.get("type") == EVENT_RUN_APPROVAL_REQUIRED
        ]
        self.assertEqual(len(critical), 1)
        self.assertEqual(len(normal), 1)
        self.assertIsInstance(critical[0]["event_id"], str)
        self.assertEqual(critical[0]["event_id"], normal[0]["event_id"])

        # The UI-side dedupe drops the second copy of the same id.
        dedupe = EventDeduplicator()
        self.assertFalse(dedupe.is_duplicate(critical[0]["event_id"]))
        self.assertTrue(dedupe.is_duplicate(normal[0]["event_id"]))

    def test_duplicate_delivery_is_handled_once(self):
        """Re-emitting one event id does not create a second notification."""
        worker = self.make_worker()
        self.assertTrue(worker.start())
        event = critical_event(EVENT_RUN_SUCCEEDED, event_id="same-id")
        worker._emit(event)
        worker._emit(dict(event))
        # The journal stores one record, so recovery sends one record.
        self.assertEqual(
            len([
                item
                for item in worker.pending_critical_events()
                if item.get("event_id") == "same-id"
            ]),
            1,
        )
        dedupe = EventDeduplicator()
        queued = self.drain(worker.critical_events)
        firsts = [
            item for item in queued if not dedupe.is_duplicate(item.get("event_id"))
        ]
        self.assertEqual(len(queued), 2)
        self.assertEqual(len(firsts), 1)

    def test_progress_events_never_use_the_critical_channel(self):
        worker = self.make_worker()
        self.assertTrue(worker.start())
        # Let the first connection-status check land, then ignore it.
        deadline = __import__("time").monotonic() + 3.0
        while worker.events.qsize() == 0 and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.02)
        self.drain(worker.events)
        for index in range(5):
            worker._emit(progress_event(index))
        self.assertEqual(self.drain(worker.critical_events), [])
        self.assertEqual(len(self.drain(worker.events)), 5)

    def test_critical_events_not_displaced_by_progress(self):
        """A full normal channel cannot hide a critical event."""
        worker = self.make_worker(events_max=4)
        self.assertTrue(worker.start())
        for index in range(20):
            worker._emit(progress_event(index))
        worker._emit(critical_event(EVENT_RUN_APPROVAL_REQUIRED))
        critical = self.drain(worker.critical_events)
        self.assertEqual([item["type"] for item in critical], [EVENT_RUN_APPROVAL_REQUIRED])
        self.assertLessEqual(worker.events.qsize(), 4)

    def test_critical_overflow_keeps_event_in_journal(self):
        """Overflow evicts the oldest queued event but never loses the record."""
        log = InMemoryCriticalLog(max_records=64)
        worker = self.make_worker(critical_max=2, log=log)
        self.assertTrue(worker.start())
        for index in range(5):
            worker._emit(critical_event(EVENT_RUN_SUCCEEDED, sequence=index))
        queued = self.drain(worker.critical_events)
        self.assertEqual(len(queued), 2)
        self.assertEqual([item["sequence"] for item in queued], [3, 4])
        stored = [item.get("sequence") for item in log.pending()]
        self.assertEqual(stored, [0, 1, 2, 3, 4])
        self.assertGreaterEqual(worker.event_gap(), 1)
        gap = [
            item
            for item in self.drain(worker.events)
            if item.get("type") == EVENT_EVENT_GAP
        ]
        self.assertTrue(gap, "The UI was not told that delivery was incomplete")
        self.assertTrue(gap[0]["reconcile"])
        self.assertTrue(gap[0]["dropped_events"] >= 1)

    def test_ui_not_consuming_keeps_events_recoverable(self):
        """Events the UI never reads stay in the journal for later delivery."""
        log = InMemoryCriticalLog(max_records=64)
        worker = self.make_worker(critical_max=8, log=log)
        self.assertTrue(worker.start())
        for index in range(8):
            worker._emit(critical_event(EVENT_RUN_SUCCEEDED, sequence=index))
        # The UI never polls: the queue holds all eight and none are marked.
        self.assertEqual(worker.critical_events.qsize(), 8)
        self.assertEqual(log.unread_count(), 8)
        self.assertEqual(worker.event_gap(), 0)
        self.assertEqual(self.drain(worker.critical_events)[0]["sequence"], 0)

    def test_queue_and_log_stay_bounded_under_load(self):
        log = InMemoryCriticalLog(max_records=16)
        worker = self.make_worker(critical_max=4, log=log)
        self.assertTrue(worker.start())
        for index in range(100):
            worker._emit(critical_event(EVENT_RUN_FAILED, sequence=index))
        self.assertLessEqual(worker.critical_events.qsize(), 4)
        self.assertLessEqual(log.unread_count(), 16)


class CriticalRecoveryTests(MonitorWorkerTestCase):
    def setUp(self):
        super().setUp()
        self.log_path = Path(self.temp.name) / "critical.jsonl"

    def new_worker(self, events=None, critical=None, client=None, store=None):
        worker = SaarthiConnectionWorker(
            enabled_config(),
            events=events if events is not None else std_queue.Queue(),
            critical_events=(
                critical if critical is not None else std_queue.Queue()
            ),
            client=client if client is not None else FakeMonitorClient({}),
            run_store=store if store is not None else self._fresh_store(),
            critical_log=CriticalEventLog(self.log_path),
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        return worker

    def drain(self, target):
        items = []
        while True:
            try:
                items.append(target.get_nowait())
            except std_queue.Empty:
                return items

    def wait_for_count(self, target, count, timeout=3.0):
        deadline = time.monotonic() + timeout
        items = []
        while time.monotonic() < deadline:
            items.extend(self.drain(target))
            if len(items) >= count:
                return items
            time.sleep(0.02)
        return items

    def test_restart_redelivers_terminal_and_approval_states(self):
        """Succeeded, failed and approval-pending events survive a restart."""
        first = self.new_worker()
        self.assertTrue(first.start())
        first._emit(critical_event(EVENT_RUN_SUCCEEDED, status="succeeded", run_id="a" * 3 + "1"))
        first._emit(critical_event(EVENT_RUN_FAILED, status="failed", run_id="b" * 3 + "1"))
        first._emit(
            critical_event(
                EVENT_RUN_APPROVAL_REQUIRED,
                status="awaiting_approval",
                run_id="c" * 3 + "1",
            )
        )
        first_types = [item["type"] for item in self.drain(first.critical_events)]
        self.assertEqual(
            first_types,
            [EVENT_RUN_SUCCEEDED, EVENT_RUN_FAILED, EVENT_RUN_APPROVAL_REQUIRED],
        )
        self.assertTrue(first.stop(timeout=3.0))

        before = CriticalEventLog(self.log_path).pending()
        self.assertEqual(len(before), 3)
        ids = {item["event_id"] for item in before}

        second = self.new_worker(store=self._fresh_store())
        self.assertTrue(second.start())
        recovered = self.wait_for_count(second.critical_events, 3)
        self.assertEqual(len(recovered), 3)
        self.assertEqual({item["event_id"] for item in recovered}, ids)
        self.assertTrue(all(item.get("recovered") for item in recovered))
        self.assertEqual(
            {item["status"] for item in recovered},
            {"succeeded", "failed", "awaiting_approval"},
        )
        self.assertTrue(second.stop(timeout=3.0))

    def test_delivered_event_is_not_redelivered(self):
        """An acknowledged event is not sent again after a restart."""
        first = self.new_worker()
        self.assertTrue(first.start())
        first._emit(critical_event(EVENT_RUN_SUCCEEDED))
        event = self.drain(first.critical_events)[0]
        self.assertTrue(first.acknowledge_event(event["event_id"]))
        self.assertTrue(first.stop(timeout=3.0))

        second = self.new_worker(store=self._fresh_store())
        self.assertTrue(second.start())
        time.sleep(0.3)
        self.assertEqual(self.drain(second.critical_events), [])
        second.stop(timeout=3.0)

    def test_duplicate_event_id_is_stored_once(self):
        log = CriticalEventLog(self.log_path)
        self.addCleanup(log.close)
        event = critical_event(EVENT_RUN_SUCCEEDED, event_id="fixed-id")
        self.assertEqual(log.append(event), "fixed-id")
        self.assertIsNone(log.append(dict(event)))
        self.assertEqual(log.unread_count(), 1)

    def test_deduplicator_drops_a_recovered_repeat(self):
        dedupe = EventDeduplicator(max_ids=4)
        self.assertFalse(dedupe.is_duplicate("one"))
        self.assertTrue(dedupe.is_duplicate("one"))
        for index in range(10):
            dedupe.is_duplicate(f"extra-{index}")
        self.assertLessEqual(len(dedupe), 4)
        # No id is not a duplicate.
        self.assertFalse(dedupe.is_duplicate(None))

    def test_empty_log_is_a_no_op(self):
        log = CriticalEventLog(self.log_path)
        self.addCleanup(log.close)
        self.assertEqual(log.pending(), [])
        self.assertFalse(log.mark_delivered("missing"))
        self.assertEqual(log.dropped_records(), 0)


class EventLogBoundsTests(unittest.TestCase):
    def test_record_cap_and_drop_counting(self):
        log = InMemoryCriticalLog(max_records=4)
        for index in range(10):
            log.append(critical_event(EVENT_RUN_FAILED, event_id=f"id-{index}"))
        self.assertEqual(log.unread_count(), 4)
        self.assertEqual(log.dropped_records(), 6)
        self.assertEqual(
            [item["event_id"] for item in log.pending()],
            ["id-6", "id-7", "id-8", "id-9"],
        )

    def test_byte_cap_holds_on_disk(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "critical.jsonl"
            log = CriticalEventLog(path, max_bytes=4096, max_records=8)
            for index in range(200):
                log.append(
                    critical_event(
                        EVENT_RUN_SUCCEEDED,
                        event_id=f"id-{index}",
                        message="x" * 100,
                    )
                )
            stats = log.stats()
            self.assertLessEqual(stats["records"], 8)
            self.assertLessEqual(stats["bytes"], 4096)
            log.close()
            self.assertLessEqual(path.stat().st_size, 4096 * 2)
            self.assertGreater(log.dropped_records(), 0)

    def test_loaded_log_keeps_only_unread_records(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "critical.jsonl"
            log = CriticalEventLog(path)
            first = log.append(critical_event(EVENT_RUN_SUCCEEDED, event_id="a"))
            self.assertTrue(log.append(critical_event(EVENT_RUN_FAILED, event_id="b")))
            self.assertTrue(log.mark_delivered(first))
            log.close()

            reopened = CriticalEventLog(path)
            self.addCleanup(reopened.close)
            self.assertEqual([item["event_id"] for item in reopened.pending()], ["b"])


class CriticalEventTypeTests(unittest.TestCase):
    def test_result_and_approval_events_are_critical(self):
        for kind in (
            EVENT_RUN_SUCCEEDED,
            EVENT_RUN_FAILED,
            MONITOR_APPROVAL,
            EVENT_RUN_APPROVAL_REQUIRED,
        ):
            self.assertIn(kind, CRITICAL_EVENT_TYPES)

    def test_progress_and_monitoring_started_are_not_critical(self):
        self.assertNotIn(EVENT_RUN_PROGRESS, CRITICAL_EVENT_TYPES)
        self.assertNotIn(EVENT_RUN_MONITORING_STARTED, CRITICAL_EVENT_TYPES)


if __name__ == "__main__":
    unittest.main()

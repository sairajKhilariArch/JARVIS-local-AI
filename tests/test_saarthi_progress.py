"""Phase 5: progress, approval, notification and history tests.

All network work uses fake clients or fake HTTP sessions. All stores are
temporary. Nothing contacts Saarthi Studio and no real user data is touched.
"""

import os
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.saarthi.client import (
    PendingAction,
    RunApprovalProposal,
    RunCancellationProposal,
    RunControlResult,
    TASK_PERMISSIONS,
)
from app.saarthi.store import RunMonitorStore
from app.saarthi.ui_model import (
    RUN_STATUSES,
    SaarthiUiModel,
    run_status_answer,
)
from app.saarthi.worker import SaarthiConnectionWorker
from tests.test_saarthi_ui import (
    PROJECT_ID,
    RUN_ID,
    FakeWorker,
    run_detail_payload,
    status_payload,
)

RUN_ID_2 = "55555555-5555-4555-8555-555555555555"
PROJECT = {
    "id": PROJECT_ID,
    "name": "Alpha",
    "folder": "/work/alpha",
    "folder_path": "/work/alpha",
}
TASK = "Build a task tracker in Python."
PERMISSIONS = {
    "allowWrites": False,
    "allowCommands": False,
    "autoApprove": False,
    "allowMcp": False,
}


def connected_model():
    model = SaarthiUiModel(enabled=True)
    model.apply_event({"type": "saarthi_status", "status": status_payload()})
    model.apply_event(
        {
            "type": "saarthi_projects",
            "active": PROJECT_ID,
            "projects": [dict(PROJECT)],
        }
    )
    return model


def apply_status(model, status, run_id=RUN_ID, **extra):
    event = {
        "type": "saarthi_run_status_changed",
        "ok": True,
        "run_id": run_id,
        "project": dict(PROJECT),
        "task_description": TASK,
        "status": status,
    }
    event.update(extra)
    return model.apply_event(event)


def apply_terminal(model, status, run_id=RUN_ID, **extra):
    kind = {
        "succeeded": "saarthi_run_succeeded",
        "failed": "saarthi_run_failed",
        "cancelled": "saarthi_run_cancelled",
        "interrupted": "saarthi_run_interrupted",
    }[status]
    event = {
        "type": kind,
        "ok": status == "succeeded",
        "run_id": run_id,
        "project": dict(PROJECT),
        "task_description": TASK,
        "status": status,
    }
    event.update(extra)
    return model.apply_event(event)


class StatusAnswerTests(unittest.TestCase):
    def test_answers_for_every_supported_status(self):
        for status in sorted(RUN_STATUSES):
            model = connected_model()
            if status in ("succeeded", "failed", "cancelled", "interrupted"):
                apply_terminal(model, status)
            else:
                apply_status(model, status)
            answer = run_status_answer("What is the status of Saarthi?", model)
            self.assertIsNotNone(answer, status)
            self.assertIn("Alpha", answer, status)
            if status != "succeeded":
                self.assertNotIn("succeeded", answer.lower(), status)

    def test_queued_is_not_reported_as_running(self):
        model = connected_model()
        apply_status(model, "queued", queue_position=3)
        answer = run_status_answer("What is Saarthi working on?", model)
        self.assertIn("queued", answer.lower())
        self.assertIn("not started", answer.lower())
        self.assertIn("queue position 3", answer)
        self.assertNotIn("is working on", answer)

    def test_progress_reports_real_step_only(self):
        model = connected_model()
        apply_status(model, "running")
        model.apply_event(
            {
                "type": "saarthi_run_progress",
                "ok": True,
                "run_id": RUN_ID,
                "project": dict(PROJECT),
                "task_description": TASK,
                "status": "running",
                "new_steps": [],
                "running_step": {"seq": 3, "action": "edit", "summary": "Writing app.py"},
                "completed_steps": 2,
                "last_step_seq": 3,
                "last_step_action": "edit",
            }
        )
        answer = run_status_answer("What's the progress?", model)
        self.assertIn("Writing app.py", answer)
        self.assertNotIn("%", answer)
        self.assertIn("Last update:", answer)

    def test_no_data_is_reported_honestly(self):
        model = connected_model()
        answer = run_status_answer("What is Saarthi working on?", model)
        self.assertIn("no saarthi run information", answer.lower())

    def test_not_connected_uses_last_known_state(self):
        model = connected_model()
        apply_status(model, "running")
        model.apply_event(
            {
                "type": "saarthi_status",
                "status": status_payload(reachable=False, ready=False, error_category="connection_refused"),
            }
        )
        answer = run_status_answer("What's the progress?", model)
        self.assertIn("not connected", answer.lower())
        self.assertIn("Alpha", answer)
        self.assertIn("running", answer.lower())

    def test_approval_question_and_no_automatic_approval(self):
        model = connected_model()
        apply_status(
            model,
            "awaiting_approval",
            pending_action={"summary": "Write app.py", "tag": "approve"},
            permissions=PERMISSIONS,
        )
        answer = run_status_answer("Is Saarthi waiting for my approval?", model)
        self.assertIn("waiting for your approval", answer)
        self.assertIn("Write app.py", answer)
        self.assertIn("did not approve", answer)

    def test_approval_question_with_nothing_waiting(self):
        model = connected_model()
        apply_status(model, "running")
        answer = run_status_answer("Is Saarthi waiting for approval?", model)
        self.assertIn("not waiting", answer)

    def test_project_question(self):
        model = connected_model()
        apply_status(model, "running")
        answer = run_status_answer("Which project is being developed?", model)
        self.assertIn("Alpha", answer)

    def test_failed_question_reports_reason(self):
        model = connected_model()
        apply_terminal(model, "failed", error="Tests failed: 2 errors")
        answer = run_status_answer("Why did the task fail?", model)
        self.assertIn("failed", answer.lower())
        self.assertIn("Tests failed: 2 errors", answer)

    def test_failed_question_without_reason_does_not_guess(self):
        model = connected_model()
        apply_terminal(model, "failed")
        answer = run_status_answer("Why did the task fail?", model)
        self.assertIn("will not guess", answer)

    def test_completed_question_lists_reported_steps(self):
        model = connected_model()
        apply_status(model, "running")
        model.apply_event(
            {
                "type": "saarthi_run_progress",
                "ok": True,
                "run_id": RUN_ID,
                "project": dict(PROJECT),
                "task_description": TASK,
                "status": "running",
                "new_steps": [
                    {"seq": 1, "action": "write", "summary": "Created app.py"},
                    {"seq": 2, "action": "test", "summary": "Tests passed"},
                ],
                "running_step": None,
                "completed_steps": 2,
                "last_step_seq": 2,
                "last_step_action": "test",
            }
        )
        model.apply_event(
            {
                "type": "saarthi_run_final_output",
                "ok": True,
                "run_id": RUN_ID,
                "project": dict(PROJECT),
                "task_description": TASK,
                "status": "succeeded",
                "received": True,
                "available": True,
                "output": "The tracker is ready.",
            }
        )
        answer = run_status_answer("What did it complete?", model)
        self.assertIn("Created app.py", answer)
        self.assertIn("Tests passed", answer)
        self.assertIn("succeeded", answer.lower())

    def test_result_question_with_output(self):
        model = connected_model()
        apply_status(model, "succeeded")
        model.apply_event(
            {
                "type": "saarthi_run_final_output",
                "ok": True,
                "run_id": RUN_ID,
                "project": dict(PROJECT),
                "task_description": TASK,
                "status": "succeeded",
                "received": True,
                "available": True,
                "output": "The tracker is ready.",
            }
        )
        answer = run_status_answer("Show me the latest development result.", model)
        self.assertIn("The tracker is ready.", answer)

    def test_result_question_without_output_is_not_invented(self):
        model = connected_model()
        apply_status(model, "succeeded")
        apply_terminal(model, "succeeded")
        answer = run_status_answer("Show me the latest result.", model)
        self.assertIn("not available", answer)
        self.assertNotIn("ready", answer)

    def test_history_question(self):
        model = connected_model()
        apply_terminal(model, "succeeded", run_id=RUN_ID)
        apply_terminal(model, "failed", run_id=RUN_ID_2)
        answer = run_status_answer("Show my previous runs history.", model)
        self.assertIn("1 succeeded", answer)
        self.assertIn("1 failed", answer)

    def test_finish_request_explains_notifications(self):
        model = connected_model()
        apply_status(model, "running")
        answer = run_status_answer("Tell me when the task finishes.", model)
        self.assertIn("tell you when", answer.lower())
        self.assertIn("notification", answer.lower())

    def test_missed_notifications_and_dedupe(self):
        model = connected_model()
        event = {
            "type": "saarthi_run_status_changed",
            "ok": True,
            "run_id": RUN_ID,
            "project": dict(PROJECT),
            "task_description": TASK,
            "status": "running",
        }
        model.apply_event(dict(event))
        model.apply_event(dict(event))
        self.assertEqual(len(model.recent_notifications), 1)
        answer = run_status_answer("What did I miss?", model)
        self.assertIn("started", answer.lower())
        self.assertEqual(answer.count("Saarthi Studio started"), 1)

    def test_missed_notifications_when_empty(self):
        model = connected_model()
        answer = run_status_answer("Show missed notifications.", model)
        self.assertIn("no new saarthi notifications", answer.lower())

    def test_normal_questions_are_not_answered_from_runs(self):
        model = connected_model()
        apply_status(model, "running")
        for text in (
            "Explain Python classes.",
            "What's the weather today?",
            "Build a task tracker in Python.",
            "Hello JARVIS",
            "",
        ):
            self.assertIsNone(run_status_answer(text, model), text)

    def test_no_answer_without_a_worker(self):
        model = connected_model()
        apply_status(model, "running")
        self.assertIsNone(
            run_status_answer("What's the progress?", model, worker_available=False)
        )

    def test_repeated_progress_events_do_not_flood(self):
        model = connected_model()
        apply_status(model, "running")
        for _ in range(5):
            out = model.apply_event(
                {
                    "type": "saarthi_run_progress",
                    "ok": True,
                    "run_id": RUN_ID,
                    "project": dict(PROJECT),
                    "task_description": TASK,
                    "status": "running",
                    "new_steps": [],
                    "running_step": {
                        "seq": 1,
                        "action": "edit",
                        "summary": "Writing app.py",
                    },
                    "completed_steps": 0,
                    "last_step_seq": 1,
                    "last_step_action": "edit",
                }
            )
        self.assertEqual(out["notify"], [])
        self.assertEqual(out["chat"], [])


class HistoryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_saved_history_arrives_after_restart(self):
        store = RunMonitorStore(path=self.root / "runs.json")
        store.upsert(
            {
                "run_id": RUN_ID,
                "project": dict(PROJECT),
                "task_description": TASK,
                "last_status": "succeeded",
                "last_step_seq": 4,
                "last_step_action": "done",
                "monitoring_state": "terminal",
                "last_update": 100.0,
            }
        )
        store.upsert(
            {
                "run_id": RUN_ID_2,
                "project": dict(PROJECT),
                "task_description": "Fix the login bug.",
                "last_status": "cancelled",
                "last_step_seq": 1,
                "last_step_action": "think",
                "monitoring_state": "terminal",
                "last_update": 200.0,
            }
        )

        class QuietClient:
            def check_connection(self):
                from app.saarthi.client import ConnectionStatus

                return ConnectionStatus(reachable=False)

            def close(self):
                pass

        worker = SaarthiConnectionWorker(
            self.config(),
            events=queue.Queue(),
            critical_events=queue.Queue(),
            client=QuietClient(),
            run_store=store,
            diag_log_path=self.root / "diag.log",
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        event = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and event is None:
            for source in (worker.critical_events, worker.events):
                while True:
                    try:
                        item = source.get_nowait()
                    except queue.Empty:
                        break
                    if item.get("type") == "saarthi_run_history":
                        event = item
            time.sleep(0.02)
        self.assertIsNotNone(event, "no saarthi_run_history event")
        self.assertEqual(len(event["runs"]), 2)
        self.assertEqual(event["runs"][0]["run_id"], RUN_ID)
        self.assertEqual(event["runs"][1]["status"], "cancelled")
        self.assertNotIn("token", str(event).lower())

        model = connected_model()
        out = model.apply_event(event)
        self.assertTrue(out["changed"])
        self.assertEqual(len(model.runs), 2)
        self.assertTrue(model.runs[RUN_ID]["terminal"])
        self.assertTrue(model.runs[RUN_ID]["restored"])
        self.assertEqual(model.runs[RUN_ID]["status"], "succeeded")
        self.assertEqual(
            [item["run_id"] for item in model.sorted_runs()],
            [RUN_ID_2, RUN_ID],
        )
        # Restored history does not raise notifications.
        self.assertEqual(out["notify"], [])
        # A live event still updates the restored record.
        model.apply_event(
            {
                "type": "saarthi_run_cancelled",
                "ok": True,
                "run_id": RUN_ID_2,
                "status": "cancelled",
                "project": dict(PROJECT),
                "task_description": "Fix the login bug.",
            }
        )
        self.assertEqual(model.runs[RUN_ID_2]["status"], "cancelled")

    def test_corrupted_history_is_ignored(self):
        path = self.root / "runs.json"
        path.write_text('{"version": 1, "runs": [{"run_id": 5}, "x"]}', encoding="utf-8")
        store = RunMonitorStore(path=path)
        self.assertEqual(store.records(), [])
        model = connected_model()
        model.apply_event(
            {
                "type": "saarthi_run_history",
                "ok": True,
                "runs": [
                    {"run_id": ""},
                    "bad",
                    {"run_id": RUN_ID, "status": "not-a-status"},
                ],
            }
        )
        self.assertIn(RUN_ID, model.runs)
        self.assertEqual(model.runs[RUN_ID]["status"], "")
        self.assertEqual(len(model.runs), 1)

    def config(self):
        from app.saarthi.config import SaarthiConfig

        return SaarthiConfig(
            enabled=True,
            base_url="https://127.0.0.1:8766",
            host_token="unit-test-host-token-not-a-real-secret",
            poll_interval=60.0,
        )


class ControlClient:
    """Fake approval/cancellation client with call counting."""

    def __init__(self, fail_approvals=0):
        self.calls = []
        self.fail_approvals = fail_approvals
        self.lock = threading.Lock()

    def check_connection(self):
        from app.saarthi.client import ConnectionStatus

        return ConnectionStatus(reachable=False)

    def prepare_run_approval(self, run_id):
        with self.lock:
            self.calls.append(("prepare_approval", run_id))
            index = len([c for c in self.calls if c[0] == "prepare_approval"])
        return RunApprovalProposal(
            confirmation_id=f"ap-{index}",
            run_id=run_id,
            project_id=PROJECT_ID,
            goal=TASK,
            status="awaiting_approval",
            pending_action=PendingAction(tag="approve", summary="Write app.py"),
            allow_writes=False,
            allow_commands=False,
            auto_approve=False,
            allow_mcp=False,
            prompt="Approve?",
        )

    def decide_run_approval(self, run_id, *, confirmation):
        with self.lock:
            self.calls.append(("approve", run_id, confirmation.approved))
        if self.fail_approvals > 0:
            self.fail_approvals -= 1
            from app.saarthi.client import SaarthiHttpError

            raise SaarthiHttpError("Saarthi rejected the decision.", status=409)
        return RunControlResult(
            run_id=run_id,
            action="approve" if confirmation.approved else "reject",
            status="running" if confirmation.approved else "failed",
            approved=confirmation.approved,
        )

    def prepare_run_cancellation(self, run_id):
        with self.lock:
            self.calls.append(("prepare_cancel", run_id))
        return RunCancellationProposal(
            confirmation_id="ca-1",
            run_id=run_id,
            project_id=PROJECT_ID,
            goal=TASK,
            status="running",
            prompt="Cancel?",
        )

    def cancel_run(self, run_id, *, confirmation):
        with self.lock:
            self.calls.append(("cancel", run_id))
        return RunControlResult(run_id=run_id, action="cancel", status="cancelled")

    def get_run(self, run_id):
        from app.saarthi.client import RunDetail

        return RunDetail(
            id=run_id,
            project_id=PROJECT_ID,
            goal=TASK,
            status="running",
            created_at=1.0,
            updated_at=2.0,
            allow_writes=False,
            allow_commands=False,
            auto_approve=False,
            allow_mcp=False,
            steps_count=0,
            queue_position=None,
            started_at=None,
            pending_action=None,
            error=None,
            steps=(),
        )

    def close(self):
        pass


class ControlWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def make_worker(self, client):
        from app.saarthi.config import SaarthiConfig

        config = SaarthiConfig(
            enabled=True,
            base_url="https://127.0.0.1:8766",
            host_token="unit-test-host-token-not-a-real-secret",
            poll_interval=60.0,
        )
        self.events = queue.Queue()
        self.critical = queue.Queue()
        worker = SaarthiConnectionWorker(
            config,
            events=self.events,
            critical_events=self.critical,
            client=client,
            run_store=RunMonitorStore(path=self.root / "runs.json"),
            diag_log_path=self.root / "diag.log",
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        return worker

    def drain(self):
        for source in (self.critical, self.events):
            while True:
                try:
                    source.get_nowait()
                except queue.Empty:
                    break

    def wait(self, kind, timeout=3.0):
        deadline = time.monotonic() + timeout
        seen = []
        while time.monotonic() < deadline:
            for source in (self.critical, self.events):
                while True:
                    try:
                        event = source.get_nowait()
                    except queue.Empty:
                        break
                    seen.append(event.get("type"))
                    if event.get("type") == kind:
                        return event
            time.sleep(0.02)
        self.fail(f"no {kind}; saw {seen}")

    def test_approval_requires_intent_and_is_sent_once(self):
        client = ControlClient()
        worker = self.make_worker(client)
        self.assertTrue(worker.request_run_approval(RUN_ID))
        prompt = self.wait("saarthi_approval_confirmation_required")
        self.assertEqual(
            [call for call in client.calls if call[0] == "approve"], []
        )
        self.assertTrue(
            worker.confirm_run_approval(prompt["confirmation_id"], True)
        )
        result = self.wait("saarthi_approval_result")
        self.assertTrue(result["ok"])
        self.assertTrue(result["approved"])
        self.assertEqual(result["status"], "running")
        self.assertEqual(
            [call for call in client.calls if call[0] == "approve"],
            [("approve", RUN_ID, True)],
        )

        # A second decision for the same confirmation is refused and sends
        # nothing more.
        self.drain()
        self.assertTrue(
            worker.confirm_run_approval(prompt["confirmation_id"], True)
        )
        refused = self.wait("saarthi_approval_result")
        self.assertFalse(refused["ok"])
        self.assertIn("No matching", refused["message"])
        self.assertEqual(
            len([call for call in client.calls if call[0] == "approve"]), 1,
            "a second approval decision reached the API",
        )

    def test_rejection_is_explicit_and_reported(self):
        client = ControlClient()
        worker = self.make_worker(client)
        self.assertTrue(worker.request_run_approval(RUN_ID))
        prompt = self.wait("saarthi_approval_confirmation_required")
        self.assertTrue(
            worker.confirm_run_approval(prompt["confirmation_id"], False)
        )
        result = self.wait("saarthi_approval_result")
        self.assertTrue(result["ok"])
        self.assertFalse(result["approved"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(
            [call for call in client.calls if call[0] == "approve"],
            [("approve", RUN_ID, False)],
        )

    def test_approval_failure_is_reported_and_can_be_retried(self):
        client = ControlClient(fail_approvals=1)
        worker = self.make_worker(client)
        self.assertTrue(worker.request_run_approval(RUN_ID))
        prompt = self.wait("saarthi_approval_confirmation_required")
        self.assertTrue(
            worker.confirm_run_approval(prompt["confirmation_id"], True)
        )
        failed = self.wait("saarthi_approval_result")
        self.assertFalse(failed["ok"])

        # The user can ask again; nothing is approved automatically.
        self.assertTrue(worker.request_run_approval(RUN_ID))
        second = self.wait("saarthi_approval_confirmation_required")
        self.assertTrue(
            worker.confirm_run_approval(second["confirmation_id"], True)
        )
        ok = self.wait("saarthi_approval_result")
        self.assertTrue(ok["ok"])
        self.assertTrue(ok["approved"])

    def test_cancellation_is_not_reported_before_saarthi_confirms(self):
        client = ControlClient()
        worker = self.make_worker(client)
        self.assertTrue(worker.request_run_cancellation(RUN_ID))
        prompt = self.wait("saarthi_cancellation_confirmation_required")
        self.assertEqual([call for call in client.calls if call[0] == "cancel"], [])
        self.assertTrue(worker.confirm_run_cancellation(prompt["confirmation_id"]))
        result = self.wait("saarthi_cancellation_result")
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(
            len([call for call in client.calls if call[0] == "cancel"]), 1
        )


class VoiceStatusTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService
        from app.ui.store import ConversationStore
        from app.ui.qt_window import QtJarvisWindow

        self.app = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.events = queue.Queue()
        self.assistant = SimpleNamespace(
            conversation=[],
            language="en",
            asks=[],
            ask=lambda message, *a, **k: self.assistant.asks.append(message) or "Answer.",
            reset=lambda: None,
            tool_system=SimpleNamespace(audit=SimpleNamespace(records=[])),
        )
        self.service = DesktopService(
            assistant=self.assistant,
            store=ConversationStore(path=Path(self.tmp.name) / "chats.json"),
            events=self.events,
        )
        self.worker = FakeWorker()
        self.service.saarthi = self.worker
        self.spoken = []
        self.voice = SimpleNamespace(
            recording=False,
            speaking=False,
            speak=lambda text, language=None: self.spoken.append(text) or True,
            status=lambda: {"whisper": True, "piper": True},
            stop_speaking=lambda: False,
            stop_all=lambda: None,
            start_recording=lambda: True,
            stop_recording=lambda: None,
        )
        self.listener = SimpleNamespace(
            running=False, mode="wake", paused=False, replies=0, finished=0,
            start=lambda mode="wake": True,
            stop=lambda wait=True: True,
            set_mode=lambda mode: None,
            pause=lambda wait=False: None,
            finish_recording=lambda: True,
            resume=lambda: None,
            after_reply=lambda: None,
        )
        self.window = QtJarvisWindow(
            service=self.service,
            voice=self.voice,
            wake=SimpleNamespace(start=lambda: True, stop=lambda: True),
            prefs=Preferences(path=Path(self.tmp.name) / "prefs.json"),
            voice_listener=self.listener,
        )
        self.window.events = self.events
        self.window._status_timer.stop()
        self.window.show()
        self.app.processEvents()
        self.window._handle_saarthi_event(
            {"type": "saarthi_status", "status": status_payload()}
        )
        self.window._handle_saarthi_event(
            {
                "type": "saarthi_projects",
                "active": PROJECT_ID,
                "projects": [dict(PROJECT)],
            }
        )
        self.window._handle_saarthi_event(
            {
                "type": "saarthi_run_status_changed",
                "ok": True,
                "run_id": RUN_ID,
                "project": dict(PROJECT),
                "task_description": TASK,
                "status": "running",
            }
        )

    def tearDown(self):
        try:
            self.window.close()
            self.app.processEvents()
        except Exception:
            pass

    def test_voice_progress_question_is_answered_and_spoken_briefly(self):
        self.window._start_message("Jarvis, what's the progress?", "voice")
        self.app.processEvents()
        log = "\n".join(self.window._saarthi_chat_log)
        self.assertIn("Alpha", log)
        self.assertIn("running", log.lower())
        self.assertTrue(self.spoken)
        self.assertLessEqual(len(self.spoken[-1]), 300)
        self.assertNotIn("{", self.spoken[-1])
        self.assertEqual(self.worker.calls, [])
        self.assertEqual(self.assistant.asks, [])

    def test_voice_approval_question_does_not_approve(self):
        self.window._handle_saarthi_event(
            {
                "type": "saarthi_run_status_changed",
                "ok": True,
                "run_id": RUN_ID,
                "project": dict(PROJECT),
                "task_description": TASK,
                "status": "awaiting_approval",
                "pending_action": {"summary": "Write app.py", "tag": "approve"},
                "permissions": dict(PERMISSIONS),
            }
        )
        self.window._start_message("Is Saarthi waiting for approval?", "voice")
        self.app.processEvents()
        log = "\n".join(self.window._saarthi_chat_log)
        self.assertIn("waiting for your approval", log)
        self.assertIn("did not approve", log)
        self.assertEqual(self.worker.calls, [])

    def test_text_status_question_is_not_spoken(self):
        self.window._start_message("What is Saarthi working on?", "text")
        self.app.processEvents()
        self.assertIn("Alpha", "\n".join(self.window._saarthi_chat_log))
        self.assertEqual(self.spoken, [])


if __name__ == "__main__":
    unittest.main()

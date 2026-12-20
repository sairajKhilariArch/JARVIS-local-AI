"""Phase 3.5 Saarthi Studio UI integration tests.

Qt tests use the offscreen platform and fake workers. No test contacts Saarthi
Studio, opens a microphone, or changes real user data.
"""

import os
import queue
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
TEST_TOKEN = "unit-test-host-token-not-a-real-secret"
RUN_ID = "44444444-4444-4444-8444-444444444444"
RUN_ID_2 = "55555555-5555-4555-8555-555555555555"
PROJECT_ID = "22222222-2222-4222-8222-222222222222"
BASE_URL = "https://127.0.0.1:8766"


def status_payload(**overrides):
    base = {
        "reachable": True,
        "authenticated": True,
        "api_version": "1.0",
        "host_id": "11111111-1111-4111-8111-111111111111",
        "product": "Saarthi Studio",
        "capabilities": {
            "api_version": "1.0",
            "features": {"agent_runs": True},
            "limits": {},
        },
        "development_tasks_available": True,
        "ready": True,
        "error_category": None,
        "error_message": None,
        "retry_after": None,
        "status_code": None,
    }
    base.update(overrides)
    return base


def project_payload(project_id=PROJECT_ID, name="Alpha"):
    return {
        "id": project_id,
        "name": name,
        "folder": "/work/alpha",
        "folder_path": "/work/alpha",
        "created_at": 100.0,
        "updated_at": 200.0,
        "archived": False,
        "archived_at": None,
        "thinking": "",
        "model": "",
        "token_budget": 0,
    }


def run_detail_payload(status="awaiting_approval", pending=None, **extra):
    payload = {
        "id": RUN_ID,
        "projectId": PROJECT_ID,
        "goal": "Build a student management system using Python and SQLite.",
        "status": status,
        "createdAt": 100.0,
        "updatedAt": 200.0,
        "allowWrites": False,
        "allowCommands": False,
        "autoApprove": False,
        "allowMcp": False,
        "steps": 0,
        "stepList": [],
        "pendingAction": pending,
        "error": "",
        "queuePosition": None,
        "startedAt": None,
        "worktree": None,
    }
    payload.update(extra)
    return payload


def enabled_config():
    from app.saarthi.config import SaarthiConfig

    return SaarthiConfig(
        enabled=True,
        base_url=BASE_URL,
        host_token=TEST_TOKEN,
        poll_interval=1.0,
    )


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.headers = {}

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.responses.pop(0)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.responses.pop(0)


class FakeWorker:
    def __init__(self, enabled=True):
        self.config = SimpleNamespace(enabled=enabled, base_url=BASE_URL)
        self.calls = []
        self.status = status_payload() if enabled else None
        self.polling = False
        self.events = queue.Queue()

    def last_status(self):
        return self.status

    def _record(self, name, *args):
        self.calls.append((name, args))
        return True

    def request_check(self):
        return self._record("request_check")

    def list_projects(self):
        return self._record("list_projects")

    def create_project(self, name, folder=""):
        return self._record("create_project", name, folder)

    def request_activation(self, project_id):
        return self._record("request_activation", project_id)

    def confirm_activation(self, confirmation_id, approved):
        return self._record("confirm_activation", confirmation_id, approved)

    def request_task_submission(self, project_id, task):
        return self._record("request_task_submission", project_id, task)

    def confirm_task_submission(self, confirmation_id, approved):
        return self._record("confirm_task_submission", confirmation_id, approved)

    def request_run_approval(self, run_id):
        return self._record("request_run_approval", run_id)

    def confirm_run_approval(self, confirmation_id, approved):
        return self._record("confirm_run_approval", confirmation_id, approved)

    def request_run_cancellation(self, run_id):
        return self._record("request_run_cancellation", run_id)

    def confirm_run_cancellation(self, confirmation_id):
        return self._record("confirm_run_cancellation", confirmation_id)


def make_page(worker=None):
    from app.ui import qt_theme
    from app.ui.prefs import Preferences
    from app.ui.saarthi_panel import SaarthiPage

    app = QApplication.instance() or QApplication([])
    tmp = tempfile.TemporaryDirectory()
    prefs = Preferences(path=Path(tmp.name) / "prefs.json")
    worker = worker if worker is not None else FakeWorker()
    colors = qt_theme.palette("opencode")
    fake_app = SimpleNamespace(
        colors=colors,
        fonts=qt_theme.fonts(),
        prefs=prefs,
        service=SimpleNamespace(saarthi=worker),
    )
    page = SaarthiPage(fake_app)
    return app, page, worker, tmp


class ConnectionAndProjectModelTests(unittest.TestCase):
    def test_connection_states_and_reconnect_notifications(self):
        from app.saarthi.ui_model import SaarthiUiModel, connection_view

        self.assertEqual(connection_view(False, None)["key"], "disabled")
        self.assertEqual(connection_view(True, None)["key"], "disconnected")
        self.assertEqual(
            connection_view(True, None, checking=True)["key"], "connecting"
        )
        self.assertEqual(
            connection_view(True, status_payload())["key"], "connected"
        )
        self.assertEqual(
            connection_view(
                True, {"error_category": "authentication"}
            )["key"],
            "auth_failed",
        )
        self.assertEqual(
            connection_view(True, {"error_category": "tls"})["key"],
            "tls_failed",
        )
        self.assertEqual(
            connection_view(True, {"error_category": "connection_refused"})["key"],
            "server_unavailable",
        )

        model = SaarthiUiModel(
            enabled=True, host_url=BASE_URL, tls_status="TLS verification on"
        )
        result = model.apply_event(
            {"type": "saarthi_status", "status": status_payload()}
        )
        self.assertTrue(model.connected)
        self.assertIsNotNone(model.last_connected_at)
        self.assertEqual(result["notify"], [])

        result = model.apply_event(
            {
                "type": "saarthi_status",
                "status": status_payload(
                    ready=False,
                    error_category="connection_refused",
                    error_message="Could not connect to Saarthi host.",
                ),
            }
        )
        self.assertEqual(model.connection["key"], "server_unavailable")
        self.assertEqual(result["notify"][0]["key"], "connection:lost:1")
        self.assertTrue(result["voice"])

        result = model.apply_event(
            {"type": "saarthi_status", "status": status_payload()}
        )
        self.assertEqual(model.connection["key"], "connected")
        self.assertEqual(result["notify"][0]["text"], "Saarthi Studio connection restored.")

    def test_token_is_not_in_ui_model_or_settings_source(self):
        from app.saarthi import ui_model
        from app.ui import saarthi_panel

        model = ui_model.SaarthiUiModel(enabled=True, host_url=BASE_URL)
        text = str(model.__dict__)
        self.assertNotIn(TEST_TOKEN, text)
        self.assertNotIn("host_token", text)
        self.assertNotIn(TEST_TOKEN, Path(saarthi_panel.__file__).read_text(encoding="utf-8"))

    def test_project_list_selection_and_activation_verification(self):
        from app.saarthi.ui_model import SaarthiUiModel

        model = SaarthiUiModel(enabled=True)
        model.apply_event(
            {
                "type": "saarthi_projects",
                "active": PROJECT_ID,
                "projects": [project_payload()],
            }
        )
        self.assertEqual(model.active_project_id, PROJECT_ID)
        self.assertEqual(model.selected_project_id, PROJECT_ID)
        self.assertEqual(model.project_name(), "Alpha")

        model.apply_event(
            {
                "type": "saarthi_activation_confirmation_required",
                "confirmation_id": "act-1",
                "project": project_payload(),
                "prompt": "Activate?",
            }
        )
        self.assertIsNotNone(model.activation_confirmation)
        self.assertEqual(model.activation_confirmation["confirmation_id"], "act-1")

        # A response without workspace.open=true must not mark it active.
        model.apply_event(
            {
                "type": "saarthi_activation",
                "ok": True,
                "project": project_payload(project_id="other", name="Other"),
                "workspace": {"open": False},
                "workspace_open": False,
            }
        )
        self.assertNotEqual(model.active_project_id, "other")
        self.assertIn("did not confirm", model.project_error)

        model.apply_event(
            {
                "type": "saarthi_activation",
                "ok": True,
                "project": project_payload(),
                "workspace": {"open": True, "name": "Alpha", "path": "/work/alpha"},
                "workspace_open": True,
            }
        )
        self.assertEqual(model.active_project_id, PROJECT_ID)
        self.assertIn("Active Saarthi workspace", model.project_message)

    def test_project_creation_does_not_activate(self):
        from app.saarthi.ui_model import SaarthiUiModel

        model = SaarthiUiModel(enabled=True)
        model.apply_event(
            {
                "type": "saarthi_project_created",
                "ok": True,
                "project": project_payload(),
                "activated": False,
            }
        )
        self.assertEqual(model.selected_project_id, PROJECT_ID)
        self.assertEqual(model.active_project_id, "")
        self.assertIn("not active until", model.project_message)


class SubmissionAndMonitoringModelTests(unittest.TestCase):
    def test_submission_confirmation_permissions_and_no_duplicate(self):
        from app.saarthi.ui_model import SaarthiUiModel

        model = SaarthiUiModel(enabled=True)
        result = model.apply_event(
            {
                "type": "saarthi_submission_confirmation_required",
                "confirmation_id": "sub-1",
                "project": project_payload(),
                "task_description": "Build a student management system.",
                "permissions": {
                    "allowWrites": False,
                    "allowCommands": False,
                    "autoApprove": False,
                    "allowMcp": False,
                },
                "prompt": "Submit?",
            }
        )
        self.assertTrue(result["changed"])
        confirmation = model.submission_confirmation
        self.assertEqual(confirmation["confirmation_id"], "sub-1")
        self.assertEqual(
            confirmation["permissions"],
            {
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )
        result = model.apply_event(
            {
                "type": "saarthi_submission_succeeded",
                "ok": True,
                "run_id": RUN_ID,
                "status": "queued",
                "project": project_payload(),
                "task_description": "Build a student management system.",
                "permissions": confirmation["permissions"],
                "confirmation_id": "sub-1",
            }
        )
        self.assertEqual(model.submission_state, "submitted")
        self.assertIsNone(model.submission_confirmation)
        self.assertEqual(len([n for n in result["notify"] if "submitted" in n["text"]]), 1)
        again = model.apply_event(
            {
                "type": "saarthi_submission_succeeded",
                "ok": True,
                "run_id": RUN_ID,
                "status": "queued",
                "project": project_payload(),
                "task_description": "Build a student management system.",
                "permissions": confirmation["permissions"],
                "confirmation_id": "sub-1",
            }
        )
        self.assertEqual(again["notify"], [])
        self.assertEqual(again["chat"], [])

    def test_ambiguous_submission_explains_no_resubmit(self):
        from app.saarthi.ui_model import SaarthiUiModel

        model = SaarthiUiModel(enabled=True)
        result = model.apply_event(
            {
                "type": "saarthi_submission_outcome_unknown",
                "confirmation_id": "sub-1",
                "reason": "inspection_failed",
                "matching_runs": [],
                "message": "Task submission status is unknown.",
            }
        )
        self.assertEqual(model.submission_state, "unknown")
        self.assertIn("will not resubmit", result["chat"][0][1])
        self.assertEqual(result["notify"][0]["kind"], "warning")

    def test_all_run_statuses_have_non_color_labels(self):
        from app.saarthi.ui_model import (
            RUN_STATUSES,
            run_status_label,
            run_status_symbol,
        )

        self.assertEqual(len(RUN_STATUSES), 8)
        for status in RUN_STATUSES:
            self.assertTrue(run_status_label(status))
            self.assertTrue(run_status_symbol(status))
            self.assertNotEqual(run_status_label(status), "Unknown")

    def test_progress_dedup_and_multiple_runs(self):
        from app.saarthi.ui_model import SaarthiUiModel

        model = SaarthiUiModel(enabled=True)
        model.apply_event(
            {
                "type": "saarthi_run_monitoring_started",
                "run_id": RUN_ID,
                "project": project_payload(),
                "task_description": "Task one",
            }
        )
        model.apply_event(
            {
                "type": "saarthi_run_monitoring_started",
                "run_id": RUN_ID_2,
                "project": project_payload(),
                "task_description": "Task two",
            }
        )
        self.assertEqual(len(model.runs), 2)
        event = {
            "type": "saarthi_run_progress",
            "run_id": RUN_ID,
            "status": "running",
            "new_steps": [
                {"seq": 1, "action": "think", "summary": "Checked files."}
            ],
            "running_step": {"seq": 2, "action": "edit", "summary": "Editing app."},
            "completed_steps": 1,
            "message": "Step 1 done",
        }
        first = model.apply_event(event)
        self.assertEqual(len(first["chat"]), 1)
        self.assertNotIn("voice", [n for n in first["notify"]])
        self.assertFalse(first["voice"])
        self.assertEqual(len(model.run(RUN_ID)["completed_steps"]), 1)
        second = model.apply_event(event)
        self.assertEqual(len(model.run(RUN_ID)["completed_steps"]), 1)
        self.assertEqual(second["chat"], [])
        self.assertEqual(second["notify"], [])

    def test_final_output_preserved_exactly_and_missing_output_explained(self):
        from app.saarthi.ui_model import SaarthiUiModel

        model = SaarthiUiModel(enabled=True)
        output = "Created app.py\n\nExact output: 100% ✓\n- no changes"
        model.apply_event(
            {
                "type": "saarthi_run_progress",
                "run_id": RUN_ID,
                "project": project_payload(),
                "task_description": "Build app",
            }
        )
        model.apply_event(
            {
                "type": "saarthi_run_final_output",
                "run_id": RUN_ID,
                "received": True,
                "available": True,
                "output": output,
            }
        )
        record = model.run(RUN_ID)
        self.assertEqual(record["final_output"]["output"], output)
        self.assertEqual(record["status"], "succeeded")
        result = model.apply_event(
            {
                "type": "saarthi_run_final_output",
                "run_id": RUN_ID_2,
                "received": False,
                "available": False,
                "reason": "no_done_step",
            }
        )
        missing = model.run(RUN_ID_2)["final_output"]
        self.assertFalse(missing["available"])
        self.assertIn("could not be retrieved", result["chat"][0][1])
        self.assertIn("no_done_step", result["chat"][0][1])

    def test_failed_and_interrupted_show_safe_error(self):
        from app.saarthi.ui_model import SaarthiUiModel

        model = SaarthiUiModel(enabled=True)
        failed = model.apply_event(
            {
                "type": "saarthi_run_failed",
                "run_id": RUN_ID,
                "status": "failed",
                "error_message": "Saarthi run failed. Build error.",
            }
        )
        self.assertEqual(model.run(RUN_ID)["status"], "failed")
        self.assertIn("Build error", failed["chat"][0][1])
        interrupted = model.apply_event(
            {
                "type": "saarthi_run_interrupted",
                "run_id": RUN_ID_2,
                "status": "interrupted",
                "error": "Host restarted.",
            }
        )
        self.assertEqual(model.run(RUN_ID_2)["status"], "interrupted")
        self.assertIn("did not restart it", interrupted["chat"][0][1])

    def test_approval_required_notifies_once_and_never_approves(self):
        from app.saarthi.ui_model import SaarthiUiModel

        model = SaarthiUiModel(enabled=True)
        event = {
            "type": "saarthi_run_approval_required",
            "run_id": RUN_ID,
            "project": project_payload(),
            "task_description": "Build app",
            "status": "awaiting_approval",
            "pending_action": {"tag": "write", "summary": "Write app.py"},
            "permissions": {
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        }
        first = model.apply_event(event)
        second = model.apply_event(event)
        self.assertEqual(len(first["notify"]), 1)
        self.assertTrue(first["voice"])
        self.assertEqual(second["notify"], [])
        self.assertEqual(second["chat"], [])
        self.assertIn("Write app.py", first["chat"][0][1])
        self.assertIn("did not approve or reject", first["chat"][0][1])
        self.assertIsNone(model.approval_confirmation)


class RunControlClientAndWorkerTests(unittest.TestCase):
    def make_client(self, responses):
        from app.saarthi.client import SaarthiClient

        session = FakeSession(responses)
        return SaarthiClient(enabled_config(), session=session), session

    def test_approval_requires_real_request_and_confirmation(self):
        from app.saarthi.client import (
            SaarthiConfirmationRequiredError,
            SaarthiValidationError,
        )

        client, session = self.make_client(
            [
                FakeResponse(run_detail_payload(status="running", pending=None)),
                FakeResponse(
                    run_detail_payload(
                        status="awaiting_approval",
                        pending={"tag": "write", "summary": "Write app.py"},
                    )
                ),
                FakeResponse({"ok": True, "status": "queued"}),
            ]
        )
        with self.assertRaises(SaarthiValidationError):
            client.prepare_run_approval(RUN_ID)
        self.assertEqual([c[0] for c in session.calls], ["GET"])

        proposal = client.prepare_run_approval(RUN_ID)
        self.assertEqual(proposal.pending_action.summary, "Write app.py")
        self.assertNotIn(TEST_TOKEN, proposal.prompt)
        self.assertFalse(proposal.auto_approve)
        self.assertEqual([c[0] for c in session.calls], ["GET", "GET"])
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.decide_run_approval(RUN_ID)
        confirmation = proposal.confirm(True)
        result = client.decide_run_approval(RUN_ID, confirmation=confirmation)
        self.assertEqual(result.status, "queued")
        self.assertTrue(result.approved)
        post = [c for c in session.calls if c[0] == "POST"]
        self.assertEqual(len(post), 1)
        self.assertEqual(post[0][1], f"{BASE_URL}/api/host/v1/runs/{RUN_ID}/approve")
        self.assertEqual(post[0][2]["json"], {"approve": True})
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.decide_run_approval(RUN_ID, confirmation=confirmation)
        self.assertEqual(len([c for c in session.calls if c[0] == "POST"]), 1)

    def test_reject_sends_approve_false_and_requires_confirmed_status(self):
        from app.saarthi.client import SaarthiInvalidResponseError

        client, session = self.make_client(
            [
                FakeResponse(
                    run_detail_payload(
                        status="awaiting_approval",
                        pending={"tag": "command", "summary": "Run tests"},
                    )
                ),
                FakeResponse({"ok": True, "status": "running"}),
            ]
        )
        proposal = client.prepare_run_approval(RUN_ID)
        with self.assertRaises(SaarthiInvalidResponseError):
            client.decide_run_approval(
                RUN_ID, confirmation=proposal.confirm(False)
            )
        post = [c for c in session.calls if c[0] == "POST"][0]
        self.assertEqual(post[2]["json"], {"approve": False})

    def test_cancel_rejects_terminal_and_requires_confirmation(self):
        from app.saarthi.client import (
            SaarthiConfirmationRequiredError,
            SaarthiValidationError,
        )

        client, session = self.make_client(
            [
                FakeResponse(run_detail_payload(status="succeeded", pending=None)),
                FakeResponse(run_detail_payload(status="running", pending=None)),
                FakeResponse({"ok": True, "status": "cancelled"}),
            ]
        )
        with self.assertRaises(SaarthiValidationError):
            client.prepare_run_cancellation(RUN_ID)
        proposal = client.prepare_run_cancellation(RUN_ID)
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.cancel_run(RUN_ID)
        result = client.cancel_run(RUN_ID, confirmation=proposal.confirm(True))
        self.assertEqual(result.status, "cancelled")
        post = [c for c in session.calls if c[0] == "POST"]
        self.assertEqual(len(post), 1)
        self.assertEqual(post[0][1], f"{BASE_URL}/api/host/v1/runs/{RUN_ID}/cancel")

    def test_cancel_does_not_claim_cancelled_without_status(self):
        from app.saarthi.client import SaarthiInvalidResponseError

        client, _session = self.make_client(
            [
                FakeResponse(run_detail_payload(status="running", pending=None)),
                FakeResponse({"ok": True, "status": "running"}),
            ]
        )
        proposal = client.prepare_run_cancellation(RUN_ID)
        with self.assertRaises(SaarthiInvalidResponseError):
            client.cancel_run(RUN_ID, confirmation=proposal.confirm(True))

    def test_worker_confirmation_flow_and_no_automatic_mutation(self):
        from app.saarthi.client import (
            RunApprovalProposal,
            RunCancellationProposal,
            PendingAction,
        )
        from app.saarthi.worker import SaarthiConnectionWorker
        from app.saarthi.store import RunMonitorStore

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)

        class ControlClient:
            def __init__(self):
                self.requests = []

            def prepare_run_approval(self, run_id):
                self.requests.append(("prepare_approval", run_id))
                return RunApprovalProposal(
                    confirmation_id="ap-1",
                    run_id=run_id,
                    project_id=PROJECT_ID,
                    goal="Build app",
                    status="awaiting_approval",
                    pending_action=PendingAction("write", "Write app.py"),
                    allow_writes=False,
                    allow_commands=False,
                    auto_approve=False,
                    allow_mcp=False,
                    prompt="Approve Write app.py?",
                )

            def decide_run_approval(self, run_id, *, confirmation):
                self.requests.append(
                    ("decide", run_id, confirmation.approved, confirmation.confirmation_id)
                )
                return SimpleNamespace(
                    status="running" if confirmation.approved else "failed",
                    approved=confirmation.approved,
                    action="approve" if confirmation.approved else "reject",
                    to_dict=lambda: {"status": "running"},
                )

            def prepare_run_cancellation(self, run_id):
                self.requests.append(("prepare_cancel", run_id))
                return RunCancellationProposal(
                    confirmation_id="ca-1",
                    run_id=run_id,
                    project_id=PROJECT_ID,
                    goal="Build app",
                    status="running",
                    prompt="Cancel?",
                )

            def cancel_run(self, run_id, *, confirmation):
                self.requests.append(("cancel", run_id, confirmation.confirmation_id))
                return SimpleNamespace(
                    status="cancelled",
                    to_dict=lambda: {"status": "cancelled"},
                )

            def close(self):
                pass

        client = ControlClient()
        events = queue.Queue()
        worker = SaarthiConnectionWorker(
            enabled_config(),
            events=events,
            client=client,
            run_store=RunMonitorStore(path=Path(folder.name) / "runs.json"),
        )
        self.addCleanup(lambda: worker.stop(timeout=2.0))
        self.assertTrue(worker.start())

        def wait(kind):
            deadline = time.monotonic() + 2.0
            seen = []
            while time.monotonic() < deadline:
                try:
                    event = events.get(timeout=0.05)
                except queue.Empty:
                    continue
                seen.append(event)
                if event.get("type") == kind:
                    return event
            self.fail(f"event {kind} not seen; got {seen}")

        self.assertTrue(worker.request_run_approval(RUN_ID))
        prompt = wait("saarthi_approval_confirmation_required")
        self.assertEqual(prompt["pending_action"]["summary"], "Write app.py")
        self.assertFalse(prompt["permissions"]["autoApprove"])
        self.assertEqual(client.requests, [("prepare_approval", RUN_ID)])
        self.assertTrue(worker.confirm_run_approval("ap-1", True))
        result = wait("saarthi_approval_result")
        self.assertTrue(result["ok"])
        self.assertTrue(result["approved"])
        self.assertEqual(result["status"], "running")

        self.assertTrue(worker.request_run_cancellation(RUN_ID))
        cancel_prompt = wait("saarthi_cancellation_confirmation_required")
        self.assertEqual(cancel_prompt["task_description"], "Build app")
        self.assertTrue(worker.confirm_run_cancellation("ca-1"))
        cancelled = wait("saarthi_cancellation_result")
        self.assertTrue(cancelled["cancelled"])
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIn(("cancel", RUN_ID, "ca-1"), client.requests)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_cancellation_race_is_not_reported_as_cancelled(self):
        from app.saarthi.client import (
            RunCancellationProposal,
            SaarthiHttpError,
        )
        from app.saarthi.worker import SaarthiConnectionWorker
        from app.saarthi.store import RunMonitorStore

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)

        class RaceClient:
            def prepare_run_cancellation(self, run_id):
                return RunCancellationProposal(
                    confirmation_id="ca-race",
                    run_id=run_id,
                    project_id=PROJECT_ID,
                    goal="Build app",
                    status="running",
                    prompt="Cancel?",
                )

            def cancel_run(self, run_id, *, confirmation):
                raise SaarthiHttpError("Run is not running.", status=400)

            def get_run(self, run_id):
                from app.saarthi.client import RunDetail

                return RunDetail(
                    id=run_id,
                    project_id=PROJECT_ID,
                    goal="Build app",
                    status="succeeded",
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

        events = queue.Queue()
        worker = SaarthiConnectionWorker(
            enabled_config(),
            events=events,
            client=RaceClient(),
            run_store=RunMonitorStore(path=Path(folder.name) / "runs.json"),
        )
        self.addCleanup(lambda: worker.stop(timeout=2.0))
        self.assertTrue(worker.start())
        self.assertTrue(worker.request_run_cancellation(RUN_ID))
        seen = []
        deadline = time.monotonic() + 2.0
        race = None
        while time.monotonic() < deadline and race is None:
            try:
                event = events.get(timeout=0.05)
            except queue.Empty:
                continue
            seen.append(event)
            if event.get("type") == "saarthi_cancellation_confirmation_required":
                worker.confirm_run_cancellation(event["confirmation_id"])
            elif event.get("type") == "saarthi_cancellation_race":
                race = event
        self.assertIsNotNone(race, seen)
        self.assertFalse(race["cancelled"])
        self.assertEqual(race["status"], "succeeded")
        self.assertTrue(race["terminal"])
        self.assertTrue(worker.stop(timeout=2.0))


class QtSaarthiPageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _tear_down_page(self, page):
        page.close()
        page.deleteLater()
        QApplication.processEvents()

    def test_connection_and_project_widgets_and_activation_confirmation(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.show()
        app.processEvents()
        page.apply_event({"type": "saarthi_status", "status": status_payload()})
        page.apply_event(
            {
                "type": "saarthi_projects",
                "active": "",
                "projects": [project_payload()],
            }
        )
        app.processEvents()
        self.assertEqual(page.connection_badge.text(), "Connected")
        self.assertEqual(page.project_list.count(), 1)
        self.assertIn("TLS verification", page.tls_label.text())
        self.assertNotIn(TEST_TOKEN, page.host_label.text())
        self.assertNotIn(TEST_TOKEN, page.tls_label.text())

        # Activation asks first and sends the user's answer.
        page.request_activation()
        self.assertIn(("request_activation", (PROJECT_ID,)), worker.calls)
        asked = []
        page.ask_confirm = lambda title, text, **kw: (
            asked.append((title, text)) or True
        )
        page.apply_event(
            {
                "type": "saarthi_activation_confirmation_required",
                "confirmation_id": "act-1",
                "project": project_payload(),
                "prompt": "Activate?",
            }
        )
        page._maybe_handle_confirmations()
        self.assertEqual(len(asked), 1)
        self.assertIn("Alpha", asked[0][1])
        self.assertIn("change Saarthi Studio's active workspace", asked[0][1])
        self.assertIn(
            ("confirm_activation", ("act-1", True)), worker.calls
        )
        self._tear_down_page(page)

    def test_activation_cancel_sends_false_and_no_activation(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.show()
        app.processEvents()
        page.ask_confirm = lambda *args, **kwargs: False
        page.apply_event(
            {
                "type": "saarthi_activation_confirmation_required",
                "confirmation_id": "act-2",
                "project": project_payload(),
                "prompt": "Activate?",
            }
        )
        page._maybe_handle_confirmations()
        self.assertIn(("confirm_activation", ("act-2", False)), worker.calls)
        self.assertNotIn("request_activation", [c[0] for c in worker.calls])
        self._tear_down_page(page)

    def test_create_project_validation_and_creation(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.show()
        app.processEvents()
        page.new_project_name.setText("")
        page.request_create_project()
        self.assertIn("project name", page.project_error.text().lower())
        self.assertEqual(worker.calls, [])
        page.new_project_name.setText("New App")
        page.new_project_folder.setText("/work/new")
        page.request_create_project()
        self.assertIn(
            ("create_project", ("New App", "/work/new")), worker.calls
        )
        self._tear_down_page(page)

    def test_task_validation_permissions_and_submission_confirmation(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.show()
        app.processEvents()
        page.apply_event(
            {
                "type": "saarthi_projects",
                "active": "",
                "projects": [project_payload()],
            }
        )
        page.task_edit.setPlainText("")
        page.request_task_submission()
        self.assertIn("task", page.task_message.text().lower())
        self.assertEqual(worker.calls, [])

        page.task_edit.setPlainText("Build a student management system.")
        page.request_task_submission()
        self.assertIn(
            (
                "request_task_submission",
                (PROJECT_ID, "Build a student management system."),
            ),
            worker.calls,
        )
        self.assertNotIn("confirm_task_submission", [c[0] for c in worker.calls])

        asked = []
        page.ask_confirm = lambda title, text, **kw: (
            asked.append((title, text)) or True
        )
        page.apply_event(
            {
                "type": "saarthi_submission_confirmation_required",
                "confirmation_id": "sub-1",
                "project": project_payload(),
                "task_description": "Build a student management system.",
                "permissions": {
                    "allowWrites": False,
                    "allowCommands": False,
                    "autoApprove": False,
                    "allowMcp": False,
                },
                "prompt": "Submit?",
            }
        )
        # Merely receiving the confirmation must not submit anything.
        self.assertEqual(
            [c for c in worker.calls if c[0] == "confirm_task_submission"], []
        )
        page._maybe_handle_confirmations()
        self.assertEqual(len(asked), 1)
        for expected in (
            "Alpha",
            "Build a student management system.",
            "File writes: not allowed",
            "Commands: not allowed",
            "Automatic approval: off",
            "MCP: not allowed",
        ):
            self.assertIn(expected, asked[0][1])
        self.assertIn(
            ("confirm_task_submission", ("sub-1", True)), worker.calls
        )
        self._tear_down_page(page)

    def test_submission_reject_does_not_send_task(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.show()
        app.processEvents()
        page.ask_confirm = lambda *args, **kwargs: False
        page.apply_event(
            {
                "type": "saarthi_submission_confirmation_required",
                "confirmation_id": "sub-2",
                "project": project_payload(),
                "task_description": "Do work",
                "permissions": {
                    "allowWrites": False,
                    "allowCommands": False,
                    "autoApprove": False,
                    "allowMcp": False,
                },
                "prompt": "Submit?",
            }
        )
        page._maybe_handle_confirmations()
        self.assertIn(
            ("confirm_task_submission", ("sub-2", False)), worker.calls
        )
        self.assertNotIn("request_task_submission", [c[0] for c in worker.calls])
        self._tear_down_page(page)

    def test_approval_and_rejection_confirmations_do_not_auto_act(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.show()
        app.processEvents()
        page.apply_event(
            {
                "type": "saarthi_run_approval_required",
                "run_id": RUN_ID,
                "project": project_payload(),
                "task_description": "Build app",
                "status": "awaiting_approval",
                "pending_action": {"tag": "write", "summary": "Write app.py"},
                "permissions": {
                    "allowWrites": False,
                    "allowCommands": False,
                    "autoApprove": False,
                    "allowMcp": False,
                },
            }
        )
        app.processEvents()
        self.assertEqual(
            [c for c in worker.calls if c[0] == "confirm_run_approval"], []
        )
        page.request_run_approval(RUN_ID)
        self.assertIn(("request_run_approval", (RUN_ID,)), worker.calls)
        page.apply_event(
            {
                "type": "saarthi_approval_confirmation_required",
                "confirmation_id": "ap-1",
                "run_id": RUN_ID,
                "task_description": "Build app",
                "status": "awaiting_approval",
                "pending_action": {"tag": "write", "summary": "Write app.py"},
                "permissions": {"autoApprove": False},
                "prompt": "Approve?",
            }
        )
        self.assertEqual(
            [c for c in worker.calls if c[0] == "confirm_run_approval"], []
        )
        page.ask_approval_choice = lambda text: "approve"
        page._maybe_handle_confirmations()
        self.assertIn(
            ("confirm_run_approval", ("ap-1", True)), worker.calls
        )

        page.request_run_approval(RUN_ID)
        page.apply_event(
            {
                "type": "saarthi_approval_confirmation_required",
                "confirmation_id": "ap-2",
                "run_id": RUN_ID,
                "task_description": "Build app",
                "pending_action": {"tag": "write", "summary": "Write app.py"},
                "permissions": {"autoApprove": False},
            }
        )
        page.ask_approval_choice = lambda text: "reject"
        rejections = []
        page.ask_confirm = lambda title, text, **kw: (
            rejections.append(text) or True
        )
        page._maybe_handle_confirmations()
        self.assertEqual(len(rejections), 1)
        self.assertIn("Reject this requested operation", rejections[0])
        self.assertIn(
            ("confirm_run_approval", ("ap-2", False)), worker.calls
        )
        self._tear_down_page(page)

    def test_cancellation_confirmation_and_terminal_restriction(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.show()
        app.processEvents()
        page.apply_event(
            {
                "type": "saarthi_run_progress",
                "run_id": RUN_ID,
                "project": project_payload(),
                "task_description": "Build app",
                "status": "running",
            }
        )
        page.request_run_cancellation(RUN_ID)
        self.assertIn(("request_run_cancellation", (RUN_ID,)), worker.calls)

        asked = []
        page.ask_confirm = lambda title, text, **kw: (
            asked.append((title, text, kw)) or True
        )
        page.apply_event(
            {
                "type": "saarthi_cancellation_confirmation_required",
                "confirmation_id": "ca-1",
                "run_id": RUN_ID,
                "project_id": PROJECT_ID,
                "task_description": "Build app",
                "status": "running",
                "prompt": "Cancel?",
            }
        )
        # Showing the prompt does not cancel by itself.
        self.assertEqual(
            [c for c in worker.calls if c[0] == "confirm_run_cancellation"], []
        )
        page._maybe_handle_confirmations()
        self.assertEqual(len(asked), 1)
        self.assertIn("Build app", asked[0][1])
        self.assertIn("Project: Alpha", asked[0][1])
        self.assertIn("Running", asked[0][1])
        self.assertIn("interrupt", asked[0][1].lower())
        self.assertTrue(asked[0][2].get("destructive"))
        self.assertIn(
            ("confirm_run_cancellation", ("ca-1",)), worker.calls
        )

        # A terminal run has no Cancel run button.
        worker.calls.clear()
        page.apply_event(
            {
                "type": "saarthi_run_cancelled",
                "run_id": RUN_ID,
                "status": "cancelled",
            }
        )
        page.apply_event(
            {
                "type": "saarthi_cancellation_confirmation_required",
                "confirmation_id": "ca-2",
                "run_id": RUN_ID,
                "task_description": "Build app",
                "status": "cancelled",
            }
        )
        page._maybe_handle_confirmations()
        self.assertEqual(
            [c for c in worker.calls if c[0] == "confirm_run_cancellation"], []
        )
        self._tear_down_page(page)

    def test_monitoring_and_final_output_widgets(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.show()
        app.processEvents()
        page.apply_event(
            {
                "type": "saarthi_run_progress",
                "run_id": RUN_ID,
                "project": project_payload(),
                "task_description": "Build app",
                "status": "running",
                "new_steps": [
                    {"seq": 1, "action": "think", "summary": "Checked files."}
                ],
                "running_step": {"seq": 2, "action": "edit", "summary": "Writing code."},
                "completed_steps": 1,
            }
        )
        page.apply_event(
            {
                "type": "saarthi_run_final_output",
                "run_id": RUN_ID,
                "received": True,
                "available": True,
                "output": "Exact result text",
            }
        )
        app.processEvents()
        texts = [w.text() for w in page.findChildren(type(page.active_workspace_label))]
        joined = "\n".join(texts)
        self.assertIn("Build app", joined)
        self.assertIn("Running", joined)
        self.assertIn("Checked files.", joined)
        self.assertIn("Final output: available", joined)
        self.assertNotIn("%", joined)
        record = page.model.run(RUN_ID)
        self.assertEqual(record["final_output"]["output"], "Exact result text")
        self._tear_down_page(page)

    def test_resize_theme_and_keyboard_focus(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.resize(520, 380)
        page.show()
        app.processEvents()
        self.assertTrue(page.isVisible())
        self.assertTrue(page.review_button.focusPolicy() != 0)
        page.review_button.setFocus()
        app.processEvents()
        self.assertTrue(page.review_button.hasFocus())
        from app.ui import qt_theme

        for theme in ("studio", "light"):
            page.apply_theme(qt_theme.palette(theme), qt_theme.fonts())
            app.processEvents()
        self._tear_down_page(page)

    def test_transient_submitting_message_clears_after_submission(self):
        app, page, worker, tmp = make_page()
        self.addCleanup(tmp.cleanup)
        page.show()
        app.processEvents()
        page.apply_event(
            {
                "type": "saarthi_projects",
                "active": "",
                "projects": [project_payload()],
            }
        )
        page.ask_confirm = lambda *args, **kwargs: True
        page.task_edit.setPlainText("Build app")
        page.request_task_submission()
        page.apply_event(
            {
                "type": "saarthi_submission_confirmation_required",
                "confirmation_id": "sub-clear",
                "project": project_payload(),
                "task_description": "Build app",
                "permissions": {
                    "allowWrites": False,
                    "allowCommands": False,
                    "autoApprove": False,
                    "allowMcp": False,
                },
                "prompt": "Submit?",
            }
        )
        page._maybe_handle_confirmations()
        self.assertIn("Submitting task", page.task_message.text())
        page.apply_event(
            {
                "type": "saarthi_submission_succeeded",
                "run_id": RUN_ID,
                "status": "queued",
                "project": project_payload(),
                "task_description": "Build app",
            }
        )
        self.assertEqual(page.task_message.text(), "")
        # Validation feedback that is not a transient progress message stays.
        page.task_message.setText("Enter a development task first.")
        page.apply_event(
            {
                "type": "saarthi_run_interrupted",
                "run_id": RUN_ID,
                "status": "interrupted",
            }
        )
        self.assertEqual(
            page.task_message.text(), "Enter a development task first."
        )
        self._tear_down_page(page)


class QtMainWindowChatIntegrationTests(unittest.TestCase):
    def setUp(self):
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService
        from app.ui.store import ConversationStore
        from app.ui.qt_window import QtJarvisWindow

        self.app = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ConversationStore(
            path=Path(self.tmp.name) / "chats.json"
        )
        self.assistant = SimpleNamespace(
            conversation=[],
            language="en",
            asks=[],
            ask=self._ask,
            reset=lambda: None,
            tool_system=SimpleNamespace(audit=SimpleNamespace(records=[])),
        )
        self.events = queue.Queue()
        self.service = DesktopService(
            assistant=self.assistant,
            store=self.store,
            events=self.events,
        )
        self.worker = FakeWorker()
        self.service.saarthi = self.worker
        self.prefs = Preferences(path=Path(self.tmp.name) / "prefs.json")
        self.voice = SimpleNamespace(
            recording=False,
            speaking=False,
            speaks=[],
            speak=self._speak,
            status=lambda: {"whisper": True, "piper": True},
            stop_speaking=lambda: False,
            stop_all=lambda: None,
            start_recording=lambda: True,
            stop_recording=lambda: None,
        )
        self.wake = SimpleNamespace(start=lambda: True, stop=lambda: True)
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
            wake=self.wake,
            prefs=self.prefs,
            voice_listener=self.listener,
        )
        self.window.events = self.events
        self.window._status_timer.stop()
        self.window.show()
        self.app.processEvents()

    def _ask(self, message, *args, **kwargs):
        self.assistant.asks.append(message)
        return "Normal chat answer."

    def _speak(self, text, language=None):
        self.voice.speaks.append(text)
        return True

    def tearDown(self):
        try:
            self.window.close()
            QApplication.processEvents()
        except Exception:
            pass

    def pump_events(self, predicate=None, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.window._poll()
            self.app.processEvents()
            if predicate is not None and predicate():
                return True
            time.sleep(0.01)
        return predicate() if predicate is not None else True

    def test_development_request_becomes_draft_and_normal_chat_still_works(self):
        self.window._handle_saarthi_event(
            {"type": "saarthi_status", "status": status_payload()}
        )
        self.window._handle_saarthi_event(
            {
                "type": "saarthi_projects",
                "active": "",
                "projects": [project_payload()],
            }
        )
        self.window.input.setPlainText(
            "Build a student management system using Python and SQLite."
        )
        self.window.send_text()
        self.app.processEvents()
        self.assertEqual(self.assistant.asks, [])
        self.assertIn(
            "Build a student management system using Python and SQLite.",
            self.window.saarthi_page.task_edit.toPlainText(),
        )
        self.assertIn("I have not submitted it", "\n".join(self.window._saarthi_chat_log))
        self.assertEqual(self.worker.calls, [])
        self.assertFalse(self.window.busy)

        # A general question still uses normal JARVIS chat.
        self.window.input.setPlainText("What is Python?")
        self.window.send_text()
        self.assertTrue(
            self.pump_events(lambda: "What is Python?" in self.assistant.asks)
        )
        self.assertTrue(
            self.pump_events(lambda: not self.window.busy)
        )
        self.assertEqual(self.assistant.asks, ["What is Python?"])

    def test_missing_project_information_is_asked_in_chat(self):
        self.window._handle_saarthi_event(
            {"type": "saarthi_status", "status": status_payload()}
        )
        self.window.input.setPlainText("Build a task tracker app in Python.")
        self.window.send_text()
        self.app.processEvents()
        self.assertIn("need a project first", "\n".join(self.window._saarthi_chat_log))
        self.assertEqual(self.assistant.asks, [])
        self.assertEqual(self.worker.calls, [])

    def test_progress_events_reach_chat_but_not_tts_and_final_is_spoken(self):
        self.window._handle_saarthi_event(
            {"type": "saarthi_status", "status": status_payload()}
        )
        self.window._handle_saarthi_event(
            {
                "type": "saarthi_run_monitoring_started",
                "run_id": RUN_ID,
                "project": project_payload(),
                "task_description": "Build app",
                "status": "queued",
            }
        )
        self.window._handle_saarthi_event(
            {
                "type": "saarthi_run_status_changed",
                "run_id": RUN_ID,
                "status": "running",
                "previous_status": "queued",
            }
        )
        self.window._handle_saarthi_event(
            {
                "type": "saarthi_run_progress",
                "run_id": RUN_ID,
                "status": "running",
                "new_steps": [
                    {"seq": 1, "action": "think", "summary": "Checked files."}
                ],
                "running_step": {"seq": 2, "action": "edit", "summary": "Editing."},
            }
        )
        self.assertIn("Saarthi progress", "\n".join(self.window._saarthi_chat_log))
        self.assertEqual(self.voice.speaks, [])

        self.window._handle_saarthi_event(
            {
                "type": "saarthi_run_approval_required",
                "run_id": RUN_ID,
                "task_description": "Build app",
                "status": "awaiting_approval",
                "pending_action": {"tag": "write", "summary": "Write app.py"},
            }
        )
        self.assertEqual(len(self.voice.speaks), 1)
        self.assertIn("Approval needed", self.voice.speaks[0])

        self.window._handle_saarthi_event(
            {
                "type": "saarthi_run_final_output",
                "run_id": RUN_ID,
                "received": True,
                "available": True,
                "output": "Final exact output.",
            }
        )
        self.assertIn("Final exact output.", "\n".join(self.window._saarthi_chat_log))
        self.assertEqual(len(self.voice.speaks), 2)
        self.assertIn("Final result is ready", self.voice.speaks[1])
        self.assertFalse(any("Saarthi progress" in text for text in self.voice.speaks))

    def test_navigation_theme_shutdown_and_background_events(self):
        self.assertEqual(self.window.pages.currentWidget(), self.window.chat_page)
        self.window._activate_nav("saarthi")
        self.assertEqual(self.window.pages.currentWidget(), self.window.saarthi_page)
        self.assertTrue(self.window.sidebar_saarthi_btn.isVisible())
        self.assertTrue(self.window._nav_buttons["saarthi"].isChecked())
        # Theme switch updates the page and keeps the window usable.
        self.window.set_theme("light")
        self.app.processEvents()
        self.assertEqual(self.window.pages.currentWidget(), self.window.saarthi_page)
        self.window.set_theme("opencode")
        self.app.processEvents()
        # Background queue events reach the page through the normal poll loop.
        self.events.put(
            {"type": "saarthi_status", "status": status_payload()}
        )
        self.assertTrue(
            self.pump_events(lambda: self.window.saarthi_page.model.connected)
        )
        self.window.close()
        self.app.processEvents()
        self.assertTrue(self.window._closed)


class ChatIntentTests(unittest.TestCase):
    def test_detect_development_request(self):
        from app.saarthi.ui_model import detect_development_request

        for text in (
            "Build a student management system using Python and SQLite.",
            "Please create a website for my bakery.",
            "Can you make a REST API in Python?",
            "Add a login feature to my app.",
        ):
            self.assertTrue(detect_development_request(text), text)
        for text in (
            "What is Python?",
            "Explain how to build a linked list in Python.",
            "How do I debug this error?",
            "What's the weather today?",
            "Hello JARVIS",
            "",
        ):
            self.assertFalse(detect_development_request(text), text)

    def test_chat_guidance_requires_connection_and_project_and_never_submits(self):
        from app.saarthi.ui_model import (
            SaarthiUiModel,
            development_chat_guidance,
        )

        model = SaarthiUiModel(enabled=True)
        self.assertIn(
            "not connected",
            development_chat_guidance("Build an app in Python", model),
        )
        model.apply_event({"type": "saarthi_status", "status": status_payload()})
        self.assertIn(
            "need a project first",
            development_chat_guidance("Build an app in Python", model),
        )
        model.apply_event(
            {
                "type": "saarthi_projects",
                "active": "",
                "projects": [project_payload()],
            }
        )
        text = development_chat_guidance(
            "Build a student management system using Python and SQLite.", model
        )
        self.assertIn("Alpha", text)
        self.assertIn("File writes: not allowed", text)
        self.assertIn("Automatic approval: off", text)
        self.assertIn("have not submitted", text)
        self.assertEqual(model.draft_task, "Build a student management system using Python and SQLite.")

    def test_settings_dialog_has_saarthi_page_without_token(self):
        from app.ui.qt_settings import QtSettingsDialog

        app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService
        from app.ui import qt_theme

        prefs = Preferences(path=Path(tmp.name) / "p.json")
        service = DesktopService(
            assistant=SimpleNamespace(
                conversation=[],
                language="en",
                tool_system=SimpleNamespace(audit=SimpleNamespace(records=[])),
                reset=lambda: None,
            ),
            store=__import__(
                "app.ui.store", fromlist=["ConversationStore"]
            ).ConversationStore(path=Path(tmp.name) / "c.json"),
            events=queue.Queue(),
        )
        service.saarthi = FakeWorker()
        from PySide6.QtWidgets import QWidget

        fake_app = QWidget()
        fake_app.colors = qt_theme.palette("opencode")
        fake_app.fonts = qt_theme.fonts()
        fake_app.prefs = prefs
        fake_app.service = service
        fake_app.voice = SimpleNamespace(status=lambda: {})
        fake_app.hud = None
        dialog = QtSettingsDialog(fake_app, page="saarthi")
        dialog.show()
        app.processEvents()
        self.assertIn("saarthi", dialog._page_builders)
        self.assertIn("Saarthi integration: Enabled", dialog.saarthi_enabled_label.text())
        self.assertEqual(dialog.saarthi_status_label.text(), "Connection status: Connected")
        self.assertIn("TLS verification", dialog.saarthi_tls_label.text())
        labels = " ".join(
            w.text() for w in dialog.findChildren(type(dialog.saarthi_host_label))
        )
        self.assertNotIn(TEST_TOKEN, labels)
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()

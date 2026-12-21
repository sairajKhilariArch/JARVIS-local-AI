"""Phase 4: development task delegation tests.

These tests cover the JARVIS side of delegation only: recognising a
development request, preparing the task, choosing a project, and using the
existing Phase 3 confirmation and submission path. No test contacts Saarthi
Studio and no test changes real user data.
"""

import os
import queue
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.saarthi.client import TASK_PERMISSIONS, SaarthiClient
from app.saarthi.store import RunMonitorStore
from app.saarthi.ui_model import (
    DELEGATION_PERMISSIONS,
    SaarthiUiModel,
    detect_development_request,
    development_chat_guidance,
    find_projects_mentioned,
    prepare_development_delegation,
    prepare_task_description,
)
from app.saarthi.worker import SaarthiConnectionWorker
from tests.test_saarthi_submission import (
    FakeResponse,
    PROJECT_ID,
    RUN_ID,
    TASK,
    active_projects,
    client_with,
    enabled_config,
    list_payload,
    project_payload,
    run_start_payload,
)
from tests.test_saarthi import capabilities_payload, health_payload
from tests.test_saarthi_ui import project_payload as ui_project_payload
from tests.test_saarthi_ui import status_payload

OTHER_PROJECT_ID = "33333333-3333-4333-8333-333333333333"


def connected_model(projects=None, active=""):
    model = SaarthiUiModel(enabled=True)
    model.apply_event({"type": "saarthi_status", "status": status_payload()})
    model.apply_event(
        {
            "type": "saarthi_projects",
            "active": active,
            "projects": projects if projects is not None else [project_payload()],
        }
    )
    return model


class RecognitionTests(unittest.TestCase):
    def test_recognizes_development_requests(self):
        for text in (
            "Build a student management system.",
            "Create a website for my college.",
            "Add authentication to my existing project.",
            "Fix the login bug in my application.",
            "Implement a REST API.",
            "Create a Python desktop application.",
            "Refactor the auth module in my project.",
            "JARVIS, please build a command line tool in Python.",
        ):
            self.assertTrue(detect_development_request(text), text)

    def test_normal_programming_questions_are_not_delegated(self):
        for text in (
            "Explain Python classes.",
            "What is a REST API?",
            "How do I fix this error?",
            "How do I add authentication in Django?",
            "Why does Python use indentation?",
            "Tell me about my project.",
            "What's the weather today?",
            "Python is a good language.",
            "",
        ):
            self.assertFalse(detect_development_request(text), text)

    def test_words_alone_do_not_delegate(self):
        # A programming word plus no clear request must stay in normal chat.
        for text in ("Python", "build", "my project", "code review?"):
            self.assertFalse(detect_development_request(text), text)


class TaskPreparationTests(unittest.TestCase):
    def test_user_words_are_preserved_without_invention(self):
        text = "Build a student system with login and SQLite. No cloud services."
        task, needs_clarification = prepare_task_description(text)
        self.assertFalse(needs_clarification)
        self.assertEqual(task, text)

    def test_polite_lead_in_is_removed(self):
        task, _ = prepare_task_description("JARVIS, please build a CLI tool in Python.")
        self.assertEqual(task, "build a CLI tool in Python.")

    def test_explicit_constraints_are_kept(self):
        task, _ = prepare_task_description(
            "Create a REST API in Python using only the standard library."
        )
        self.assertIn("only the standard library", task)

    def test_vague_request_asks_for_a_detail(self):
        for text in ("Build it", "Fix that", "Make something"):
            task, needs_clarification = prepare_task_description(text)
            self.assertTrue(needs_clarification, text)

    def test_long_request_is_capped_at_saarthi_limit(self):
        task, needs_clarification = prepare_task_description("Build a site. " + "x" * 6000)
        self.assertFalse(needs_clarification)
        self.assertLessEqual(len(task), 5000)

    def test_delegation_reports_clarification_instead_of_guessing(self):
        model = connected_model()
        result = prepare_development_delegation("Build it", model)
        self.assertEqual(result["status"], "needs_clarification")
        self.assertIn("one more detail", result["message"])
        self.assertEqual(model.draft_task, "")


class ProjectSelectionTests(unittest.TestCase):
    def test_no_projects_asks_for_one(self):
        model = connected_model(projects=[])
        result = prepare_development_delegation("Build a task tracker in Python.", model)
        self.assertEqual(result["status"], "no_projects")
        self.assertIn("need a project first", result["message"])

    def test_missing_selection_with_two_projects_asks(self):
        model = connected_model(
            projects=[
                project_payload(),
                project_payload(OTHER_PROJECT_ID, "Beta"),
            ]
        )
        # No project chosen by the user and none active.
        model.selected_project_id = ""
        model.active_project_id = ""
        result = prepare_development_delegation("Build a task tracker in Python.", model)
        self.assertEqual(result["status"], "needs_project")
        self.assertIn("Alpha", result["message"])
        self.assertIn("Beta", result["message"])

    def test_single_selected_project_is_respected(self):
        model = connected_model(
            projects=[
                project_payload(),
                project_payload(OTHER_PROJECT_ID, "Beta"),
            ]
        )
        self.assertTrue(model.select_project(OTHER_PROJECT_ID))
        result = prepare_development_delegation("Add a login page to my app.", model)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["project"]["id"], OTHER_PROJECT_ID)
        self.assertIn("Beta", result["message"])

    def test_project_named_in_the_request_is_chosen(self):
        model = connected_model(
            projects=[
                project_payload(),
                project_payload(OTHER_PROJECT_ID, "Beta"),
            ]
        )
        result = prepare_development_delegation(
            "Add a login page to my app in Beta.", model
        )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["project"]["id"], OTHER_PROJECT_ID)
        self.assertEqual(model.selected_project_id, OTHER_PROJECT_ID)

    def test_two_named_projects_are_ambiguous(self):
        model = connected_model(
            projects=[
                project_payload(),
                project_payload(OTHER_PROJECT_ID, "Beta"),
            ]
        )
        result = prepare_development_delegation(
            "Add a login page to my app in Alpha and Beta.", model
        )
        self.assertEqual(result["status"], "ambiguous_project")
        self.assertIn("more than one", result["message"])

    def test_project_name_matching_is_word_bounded(self):
        projects = [project_payload(OTHER_PROJECT_ID, "Beta")]
        self.assertEqual(find_projects_mentioned("Add a beta-test page.", projects), [])
        self.assertEqual(len(find_projects_mentioned("Add a page in Beta.", projects)), 1)

    def test_no_workspace_change_without_activation(self):
        """A prepared draft never activates or changes the workspace."""
        model = connected_model(projects=[project_payload()], active="")
        result = prepare_development_delegation("Build a task tracker in Python.", model)
        self.assertEqual(result["status"], "ready")
        self.assertTrue(result["needs_activation"])
        self.assertIn("Activate it", result["message"])
        self.assertEqual(model.active_project_id, "")

        # An activation answer that does not confirm the open workspace is not
        # accepted.
        model.apply_event(
            {
                "type": "saarthi_activation",
                "ok": False,
                "project": ui_project_payload(),
                "workspace_open": False,
            }
        )
        self.assertEqual(model.active_project_id, "")
        self.assertIn("was not changed", model.project_error)

    def test_active_project_needs_no_activation(self):
        model = connected_model(projects=[project_payload()], active=PROJECT_ID)
        result = prepare_development_delegation("Build a task tracker in Python.", model)
        self.assertEqual(result["status"], "ready")
        self.assertFalse(result["needs_activation"])
        self.assertNotIn("Activate it", result["message"])

    def test_ready_message_shows_project_workspace_task_and_permissions(self):
        model = connected_model(projects=[project_payload()], active=PROJECT_ID)
        result = prepare_development_delegation(
            "Build a student management system using Python and SQLite.", model
        )
        message = result["message"]
        self.assertIn("Project: Alpha", message)
        self.assertIn("Workspace folder: /work/alpha", message)
        self.assertIn("Task: Build a student management system", message)
        self.assertIn("File writes: not allowed", message)
        self.assertIn("Commands: not allowed", message)
        self.assertIn("Automatic approval: off", message)
        self.assertIn("MCP: not allowed", message)
        self.assertIn("I have not submitted it", message)


class AvailabilityTests(unittest.TestCase):
    def test_permissions_are_disabled_by_default_everywhere(self):
        for name, value in DELEGATION_PERMISSIONS.items():
            self.assertIs(value, False, name)
            self.assertIn(name, TASK_PERMISSIONS.to_payload())
        for name, value in TASK_PERMISSIONS.to_payload().items():
            self.assertIs(value, False, name)

    def test_disabled_integration_explains_and_does_not_delegate(self):
        model = SaarthiUiModel(enabled=False)
        result = prepare_development_delegation("Build a task tracker in Python.", model)
        self.assertEqual(result["status"], "disabled")
        self.assertIn("disabled", result["message"])
        self.assertEqual(model.draft_task, "")

    def test_not_connected_asks_to_check_connection(self):
        model = SaarthiUiModel(enabled=True)
        result = prepare_development_delegation("Build a task tracker in Python.", model)
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("not connected", result["message"])

    def test_normal_chat_is_untouched_when_saarthi_is_absent(self):
        model = connected_model()
        self.assertIsNone(
            development_chat_guidance(
                "Explain Python classes.", model, worker_available=True
            )
        )
        self.assertIsNone(
            development_chat_guidance(
                "Build a task tracker in Python.", model, worker_available=False
            )
        )


class DelegationSubmissionTests(unittest.TestCase):
    """Uses the existing Phase 3 worker and client with a fake HTTP session."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = RunMonitorStore(path=self.root / "runs.json")

    def make_worker(self, client, session):
        worker = SaarthiConnectionWorker(
            # A long poll interval keeps the startup health check from
            # consuming the scripted project responses.
            enabled_config(poll_interval=60.0),
            events=queue.Queue(),
            critical_events=queue.Queue(),
            client=client,
            run_store=self.store,
            diag_log_path=self.root / "diag.log",
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        self.session = session
        return worker

    def wait_for(self, worker, kind, timeout=3.0):
        deadline = time.monotonic() + timeout
        seen = []
        while time.monotonic() < deadline:
            for source in (worker.critical_events, worker.events):
                while True:
                    try:
                        event = source.get_nowait()
                    except queue.Empty:
                        break
                    seen.append(event)
                    if event.get("type") == kind:
                        return event
            time.sleep(0.02)
        self.fail(f"no {kind} event. Seen: {[e.get('type') for e in seen]}")

    def post_calls(self):
        return [call for call in self.session.calls if call[0] == "POST"]

    def test_confirmation_is_required_and_cancel_sends_no_post(self):
        client, session = client_with(
            responses=[
                FakeResponse(payload=health_payload()),
                FakeResponse(payload=capabilities_payload(agent_runs=True)),
                FakeResponse(payload=active_projects()),
            ]
        )
        worker = self.make_worker(client, session)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        confirmation = self.wait_for(worker, "saarthi_submission_confirmation_required")
        self.assertEqual(self.post_calls(), [])
        self.assertEqual(
            confirmation["permissions"],
            {
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )
        self.assertTrue(
            worker.confirm_task_submission(confirmation["confirmation_id"], False)
        )
        cancelled = self.wait_for(worker, "saarthi_submission_cancelled")
        self.assertTrue(cancelled["cancelled"])
        self.assertEqual(self.post_calls(), [])

    def test_successful_submission_reports_run_and_stores_reference(self):
        client, session = client_with(
            responses=[
                FakeResponse(payload=health_payload()),
                FakeResponse(payload=capabilities_payload(agent_runs=True)),
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=run_start_payload()),
            ]
        )
        worker = self.make_worker(client, session)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        confirmation = self.wait_for(worker, "saarthi_submission_confirmation_required")
        self.assertTrue(
            worker.confirm_task_submission(confirmation["confirmation_id"], True)
        )
        succeeded = self.wait_for(worker, "saarthi_submission_succeeded")
        self.assertEqual(succeeded["run_id"], RUN_ID)
        self.assertEqual(succeeded["project"]["id"], PROJECT_ID)
        self.assertEqual(succeeded["status"], "queued")
        self.assertEqual(len(self.post_calls()), 1)
        records = self.store.records()
        self.assertEqual([item["run_id"] for item in records], [RUN_ID])

    def test_failed_submission_reports_failure_and_stores_nothing(self):
        from tests.test_saarthi_submission import FakeResponse

        client, session = client_with(
            responses=[
                FakeResponse(payload=health_payload()),
                FakeResponse(payload=capabilities_payload(agent_runs=True)),
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                FakeResponse(status_code=400, payload={"ok": False}),
            ]
        )
        worker = self.make_worker(client, session)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        confirmation = self.wait_for(worker, "saarthi_submission_confirmation_required")
        self.assertTrue(
            worker.confirm_task_submission(confirmation["confirmation_id"], True)
        )
        failed = self.wait_for(worker, "saarthi_submission_failed")
        self.assertFalse(failed["ok"])
        self.assertEqual(len(self.post_calls()), 1)
        self.assertEqual(self.store.records(), [])

    def test_ambiguous_timeout_is_reported_and_never_retried(self):
        import requests
        from tests.test_saarthi_submission import FakeResponse

        client, session = client_with(
            responses=[
                FakeResponse(payload=health_payload()),
                FakeResponse(payload=capabilities_payload(agent_runs=True)),
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                requests.exceptions.ReadTimeout("read timed out"),
                FakeResponse(payload={"ok": True, "runs": []}),
            ]
        )
        worker = self.make_worker(client, session)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        confirmation = self.wait_for(worker, "saarthi_submission_confirmation_required")
        self.assertTrue(
            worker.confirm_task_submission(confirmation["confirmation_id"], True)
        )
        unknown = self.wait_for(worker, "saarthi_submission_outcome_unknown")
        self.assertFalse(unknown["ok"])
        self.assertEqual(
            len(self.post_calls()), 1, "the task POST was retried"
        )
        self.assertEqual(self.store.records(), [])

    def test_prepared_delegation_does_not_touch_the_worker(self):
        """Preparing a draft is pure state: no HTTP and no submission."""
        model = connected_model(projects=[project_payload()], active=PROJECT_ID)
        before = dict(model.__dict__)
        prepare_development_delegation(
            "Create a Python desktop application.", model
        )
        self.assertEqual(model.draft_task, "Create a Python desktop application.")
        self.assertEqual(
            model.submission_state, before["submission_state"]
        )


class VoiceAndTextFlowTests(unittest.TestCase):
    """Voice and text must reach the same page method and never submit."""

    def setUp(self):
        from PySide6.QtWidgets import QApplication
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService
        from app.ui.store import ConversationStore
        from app.ui.qt_window import QtJarvisWindow
        from tests.test_saarthi_ui import FakeWorker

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
        self.voice = SimpleNamespace(
            recording=False,
            speaking=False,
            speak=lambda text, language=None: True,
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
                "projects": [ui_project_payload()],
            }
        )

    def tearDown(self):
        try:
            self.window.close()
            self.app.processEvents()
        except Exception:
            pass

    def check_flow(self, source):
        self.window._start_message(
            "Create a Python desktop application.", source
        )
        self.app.processEvents()
        self.assertIn(
            "Create a Python desktop application.",
            self.window.saarthi_page.task_edit.toPlainText(),
        )
        log = "\n".join(self.window._saarthi_chat_log)
        self.assertIn("I have not submitted it", log)
        self.assertIn("File writes: not allowed", log)
        # Nothing was submitted, and normal chat was not used.
        self.assertEqual(self.worker.calls, [])
        self.assertEqual(self.assistant.asks, [])

    def test_text_chat_prepares_draft_and_never_submits(self):
        self.check_flow("text")

    def test_voice_input_uses_the_same_flow_and_never_submits(self):
        self.check_flow("voice")


if __name__ == "__main__":
    unittest.main()

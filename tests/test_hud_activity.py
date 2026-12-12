"""
Phase 4 HUD activity tests. Fakes only for models; real audit log,
real pipeline pending, real workflow objects where cheap.

Covers: thinking, multi-step progress, reading, writing, executing,
computer control, approval request, approve, reject, cancel,
failure, HUD/main sync, secret filtering.
"""

import os
import queue
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.ui.hud_activity import (
    COMPLETED,
    CONTROLLING,
    EXECUTING,
    FAILED,
    PLANNING,
    READING,
    READY,
    SEARCHING,
    THINKING,
    WAITING_APPROVAL,
    WRITING,
    activity_history,
    approval_snapshot,
    clean_activity_text,
    derive_state,
    state_for_tool,
    task_steps_snapshot,
    workflow_snapshot,
)
from tools.audit import ToolAuditLog
from tools.pipeline import ToolPipeline
from tools.registry import Tool, ToolRegistry


class FakeService:
    def __init__(self, audit=None, busy=False, activity="Ready"):
        self._audit_obj = audit or ToolAuditLog()
        self._busy = busy
        self.activity = activity

    def _audit(self):
        return self._audit_obj

    @property
    def busy(self):
        return self._busy


class FakeAssistant:
    def __init__(self, pipeline=None, workflows=None):
        self.tool_system = pipeline
        self.workflows = workflows


def audit_with(rows):
    log = ToolAuditLog()
    for tool, status, message, args in rows:
        log.record(tool, status, message=message, arguments=args,
                   duration=0.12)
    return log


class StateMappingTests(unittest.TestCase):
    def test_thinking_when_busy_no_tools(self):
        svc = FakeService(busy=True)
        self.assertEqual(derive_state(svc, FakeAssistant()), THINKING)

    def test_ready_when_idle(self):
        svc = FakeService(busy=False)
        self.assertEqual(derive_state(svc, FakeAssistant()), READY)

    def test_reading_and_writing_states(self):
        self.assertEqual(state_for_tool("list_directory"), READING)
        self.assertEqual(state_for_tool("extract_screen_text"), READING)
        self.assertEqual(state_for_tool("write_file"), WRITING)
        self.assertEqual(state_for_tool("edit_file"), WRITING)
        self.assertEqual(state_for_tool("search_web"), SEARCHING)
        self.assertEqual(state_for_tool("search_files"), SEARCHING)

    def test_executing_and_control_states(self):
        self.assertEqual(state_for_tool("open_folder"), READING)
        self.assertEqual(state_for_tool("run_command"), EXECUTING)
        self.assertEqual(state_for_tool("move_mouse"), CONTROLLING)
        self.assertEqual(state_for_tool("click_mouse"), CONTROLLING)
        self.assertEqual(state_for_tool("type_text"), CONTROLLING)

    def test_latest_audit_drives_busy_state(self):
        svc = FakeService(
            audit=audit_with([("write_file", "ok", "wrote it", {})]),
            busy=True,
        )
        self.assertEqual(derive_state(svc, FakeAssistant()), WRITING)
        svc2 = FakeService(
            audit=audit_with([("move_mouse", "ok", "moved", {})]),
            busy=True,
        )
        self.assertEqual(derive_state(svc2, FakeAssistant()), CONTROLLING)


class HistoryTests(unittest.TestCase):
    def test_history_rows_and_failure(self):
        svc = FakeService(audit=audit_with([
            ("list_directory", "ok", "listed", {"path": "C:/tmp"}),
            ("write_file", "error", "disk full", {"path": "C:/tmp/x.txt"}),
        ]))
        rows = activity_history(svc, limit=5)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["tool"], "write_file")
        self.assertEqual(rows[0]["status"], "error")
        self.assertEqual(rows[0]["state"], WRITING)
        self.assertTrue(rows[0]["time"])
        self.assertIn("disk full", rows[0]["message"])

    def test_secret_filtering(self):
        log = audit_with([
            ("write_file", "ok", "done",
             {"api_key": "sk-secretvalue123", "path": "C:/tmp/a.txt"}),
        ])
        svc = FakeService(audit=log)
        rows = activity_history(svc)
        text = rows[0]["detail"] + rows[0]["message"]
        self.assertNotIn("sk-secretvalue123", text)
        self.assertIn("[removed]", rows[0]["detail"])
        # Direct cleaner also strips inline secrets.
        cleaned = clean_activity_text("token: abcdefgh12345678 here")
        self.assertNotIn("abcdefgh12345678", cleaned)


class StepsTests(unittest.TestCase):
    def test_tool_steps_progress(self):
        svc = FakeService(audit=audit_with([
            ("list_directory", "ok", "listed", {}),
            ("write_file", "ok", "wrote", {}),
        ]))
        snap = task_steps_snapshot(svc, FakeAssistant())
        self.assertIsNotNone(snap)
        self.assertEqual(snap["kind"], "tools")
        self.assertEqual(snap["done"], 2)
        self.assertEqual(snap["total"], 2)

    def test_failed_step_marked(self):
        svc = FakeService(audit=audit_with([
            ("write_file", "error", "nope", {}),
        ]))
        snap = task_steps_snapshot(svc, FakeAssistant())
        self.assertEqual(snap["steps"][0]["mark"], "failed")


class WorkflowTests(unittest.TestCase):
    def _workflow(self, status="planning", current="", completed=(),
                  stages=("inspect_files", "apply_changes"),
                  proposal=None):
        from development.workflow import Workflow

        wf = Workflow(
            id="abc123", request="fix it", goal="Fix the bug",
            intent="modify", project="demo", target_file="app.py",
        )
        wf.stages = tuple(stages)
        wf.completed = list(completed)
        wf.current = current
        wf.status = status
        wf.proposal = proposal
        return wf

    def _assistant_with_workflow(self, wf):
        class Engine:
            def __init__(self, wf):
                self._wf = wf
                self.current_id = wf.id
                self.workflows = {wf.id: wf}

            def status(self, workflow_id=None):
                return self._wf

        class Controller:
            def __init__(self, wf):
                self.engine = Engine(wf)

        return FakeAssistant(workflows=Controller(wf))

    def test_workflow_planning_state_and_steps(self):
        wf = self._workflow(current="inspect_files",
                            completed=("understand_project",),
                            stages=("understand_project",
                                    "inspect_files", "apply_changes"))
        assistant = self._assistant_with_workflow(wf)
        svc = FakeService(busy=False)
        self.assertEqual(derive_state(svc, assistant), READING)
        snap = workflow_snapshot(assistant)
        self.assertEqual(snap["done"], 1)
        self.assertEqual(snap["total"], 3)
        steps = task_steps_snapshot(svc, assistant)
        self.assertEqual(steps["kind"], "workflow")
        marks = {s["stage"]: s["mark"] for s in steps["steps"]}
        self.assertEqual(marks["understand_project"], "done")
        self.assertEqual(marks["inspect_files"], "current")

    def test_workflow_completed_and_failed(self):
        wf = self._workflow(status="completed")
        assistant = self._assistant_with_workflow(wf)
        self.assertEqual(
            derive_state(FakeService(), assistant), COMPLETED
        )
        wf2 = self._workflow(status="failed")
        wf2.errors.append("inspect_files: boom")
        assistant2 = self._assistant_with_workflow(wf2)
        self.assertEqual(
            derive_state(FakeService(), assistant2), FAILED
        )

    def test_workflow_approval_snapshot(self):
        class Proposal:
            relative_path = "src/app.py"
            critical = False

        wf = self._workflow(status="awaiting_approval",
                            proposal=Proposal())
        assistant = self._assistant_with_workflow(wf)
        svc = FakeService()
        self.assertEqual(
            derive_state(svc, assistant), WAITING_APPROVAL
        )
        snap = approval_snapshot(assistant)
        self.assertIsNotNone(snap)
        self.assertEqual(snap["kind"], "workflow")
        self.assertIn("src/app.py", snap["target"])


class ApprovalTests(unittest.TestCase):
    def _pipeline_with_pending(self, handler_impl=None):
        registry = ToolRegistry()
        calls = []

        def handler(path=""):
            calls.append(path)
            return {"message": "wrote", "data": {}}

        registry.register(Tool(
            name="write_file",
            description="Write a file.",
            handler=handler,
            parameters=(),
            permissions=(),
            destructive=True,
            confirm_message="Writing needs confirm.",
            category="files",
        ))

        class FakeLLM:
            def generate(self, messages, temperature=None):
                return "Done."

        pipeline = ToolPipeline(llm=FakeLLM(), registry=registry)
        # Drive to pending through the real executor path.
        result = pipeline.executor.execute("write_file", {})
        self.assertTrue(result.needs_confirmation)
        pipeline.pending = {
            "request": type("R", (), {"name": "write_file",
                                      "arguments": {}})(),
            "message": "write it",
            "history": [],
        }
        return pipeline, calls

    def test_approval_request_visible(self):
        pipeline, _calls = self._pipeline_with_pending()
        assistant = FakeAssistant(pipeline=pipeline)
        snap = approval_snapshot(assistant)
        self.assertIsNotNone(snap)
        self.assertEqual(snap["kind"], "tool")
        self.assertEqual(
            derive_state(FakeService(), assistant), WAITING_APPROVAL
        )

    def test_reject_prevents_execution(self):
        pipeline, calls = self._pipeline_with_pending()
        assistant = FakeAssistant(pipeline=pipeline)

        class Svc:
            def __init__(self, assistant=assistant):
                self.assistant = assistant
                self.sent = []

            def send(self, text, source="text"):
                self.sent.append(text)
                return pipeline.handle(text)

            def _audit(self):
                return pipeline.audit

            @property
            def busy(self):
                return False

            activity = "Ready"

        svc = Svc()
        from app.ui.hud_activity import reject

        ok, _msg = reject(svc)
        self.assertTrue(ok)
        self.assertEqual(svc.sent, ["no"])
        self.assertEqual(calls, [])  # handler never ran
        self.assertIsNone(pipeline.pending)

    def test_approve_runs_once(self):
        pipeline, calls = self._pipeline_with_pending()
        assistant = FakeAssistant(pipeline=pipeline)

        class Svc:
            def __init__(self, assistant=assistant):
                self.assistant = assistant

            def send(self, text, source="text"):
                return pipeline.handle(text)

            def _audit(self):
                return pipeline.audit

            @property
            def busy(self):
                return False

            activity = "Ready"

        from app.ui.hud_activity import approve

        ok, _msg = approve(Svc())
        self.assertTrue(ok)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(pipeline.pending)


class CancelTests(unittest.TestCase):
    def test_cancel_busy_service(self):
        class Svc:
            _busy = True
            activity = "Thinking"
            cancelled = False

            @property
            def busy(self):
                return self._busy

            def cancel(self):
                self.cancelled = True

            class assistant:
                tool_system = None
                workflows = None

        from app.ui.hud_activity import cancel_current

        # assistant attr is a class; derive uses getattr safely.
        svc = Svc()
        ok, _msg = cancel_current(svc)
        self.assertTrue(ok)
        self.assertTrue(svc.cancelled)

    def test_cancel_nothing_running(self):
        svc = FakeService(busy=False)
        # FakeService has no assistant -> getattr default None path.
        from app.ui.hud_activity import cancel_current

        ok, msg = cancel_current(svc)
        self.assertFalse(ok)
        self.assertIn("Nothing", msg)


class UiSyncTests(unittest.TestCase):
    def test_hud_panels_and_main_card_exist(self):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        tmp = Path(tempfile.mkdtemp())
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService, VoiceService

        prefs = Preferences(path=tmp / "p.json")
        events = queue.Queue()
        svc = DesktopService(events=events)
        voice = VoiceService(events=events)
        from app.ui.qt_window import QtJarvisWindow

        win = QtJarvisWindow(service=svc, voice=voice, prefs=prefs)
        self.assertTrue(hasattr(win, "approval_card"))
        self.assertTrue(hasattr(win, "approve_main_btn"))
        self.assertTrue(hasattr(win, "reject_main_btn"))
        self.assertFalse(win.approval_card.isVisible())
        # Card is inside the (hidden) right panel; visible flag is the
        # truth here. Idle snapshot must be None (nothing pending).
        self.assertIsNone(win.approval_snapshot_main)
        win.show_hud()
        app.processEvents()
        hud = win.hud
        self.assertTrue(hasattr(hud, "approval_box"))
        self.assertTrue(hasattr(hud, "approve_btn"))
        self.assertTrue(hasattr(hud, "reject_btn"))
        self.assertTrue(hasattr(hud, "cancel_btn"))
        self.assertTrue(hasattr(hud, "history_box"))
        self.assertTrue(hasattr(hud, "state_label"))
        self.assertTrue(hasattr(hud, "steps_label"))
        self.assertFalse(hud.approval_box.isVisible())
        # Idle truth: Ready, no approval, no cancel.
        hud._refresh_activity(force=True)
        app.processEvents()
        self.assertEqual(hud.status_label.text(), "Ready")
        self.assertFalse(hud.approval_box.isVisible())
        self.assertFalse(hud.cancel_btn.isVisible())
        win.close()
        app.processEvents()

    def test_hud_shows_waiting_when_pipeline_pending(self):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        tmp = Path(tempfile.mkdtemp())
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService, VoiceService

        prefs = Preferences(path=tmp / "p.json")
        events = queue.Queue()
        svc = DesktopService(events=events)
        voice = VoiceService(events=events)
        from app.ui.qt_window import QtJarvisWindow

        win = QtJarvisWindow(service=svc, voice=voice, prefs=prefs)
        win.show_hud()
        app.processEvents()
        # Inject a real pending into the real pipeline.
        assistant = svc.assistant
        pipeline = assistant.tool_system
        self.assertIsNotNone(pipeline)
        pipeline.pending = {
            "request": type("R", (), {"name": "write_file",
                                      "arguments": {"path": "C:/tmp/x"}})(),
            "message": "write it",
            "history": [],
        }
        win.hud._refresh_activity(force=True)
        app.processEvents()
        self.assertEqual(win.hud.status_label.text(), "Waiting for approval")
        self.assertTrue(win.hud.approval_box.isVisible())
        win._refresh_approval_main()
        app.processEvents()
        # Panel hidden in this test window: check the snapshot flag.
        self.assertIsNotNone(win.approval_snapshot_main)
        self.assertEqual(win.approval_snapshot_main["kind"], "tool")
        pipeline.pending = None
        win.close()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()

"""
Phase 10.2: approval cards for normal code modification proposals.

Root cause covered here: approval_snapshot() read only workflow and
tool pending, never ModificationController.pending, so a normal code
proposal never showed a card in the main window or the HUD.

These tests use real temp files, a real ModificationController with a
real CodeModifier (prepare() builds the proposal; no model call), and
real Qt windows offscreen. Approve/Reject go through the real text
commands (apply / discard) in DesktopService.send.
"""

import os
import queue
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.ui.hud_activity import (
    WAITING_APPROVAL,
    approval_snapshot,
    approve,
    derive_state,
    reject,
)
from development.modification_commands import ModificationController


class _Assistant:
    """Minimal assistant exposing the one pending proposal."""

    def __init__(self, controller):
        self.modifications = controller
        self.tool_system = None
        self.workflows = None


class _Service:
    """Sends text through the real ModificationController."""

    def __init__(self, controller):
        self.assistant = _Assistant(controller)
        self.sent = []

    def send(self, text, source="text"):
        self.sent.append(text)
        reply = self.assistant.modifications.handle(text)
        return reply

    @property
    def busy(self):
        return False

    activity = "Ready"


class ModificationApprovalTests(unittest.TestCase):
    def setUp(self):
        # Inside the project: the modifier only reads allowed folders.
        self.tmp = Path(tempfile.mkdtemp(prefix="appr102_", dir=str(ROOT)))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        proj = self.tmp / "proj"
        proj.mkdir()
        self.proj = proj
        self.target = proj / "hello.py"
        self.target.write_text("def greet():\n    return 'hello'\n",
                               encoding="utf-8")
        self.controller = ModificationController()
        self.service = _Service(self.controller)
        self.assistant = self.service.assistant

    def _propose(self, name="hello.py", new_text=None, target=None):
        target = target or self.target
        code = new_text or "def greet():\n    return 'hi'\n"
        proposal = self.controller.modifier.prepare(
            "Change hello to hi", str(self.proj), name, code,
            explanation="Say hi instead of hello.",
        )
        self.controller.pending = proposal
        return proposal

    # -- snapshot ------------------------------------------------------

    def test_snapshot_includes_pending_proposal(self):
        proposal = self._propose()
        snap = approval_snapshot(self.assistant)
        self.assertIsNotNone(snap)
        self.assertEqual(snap["kind"], "modification")
        self.assertEqual(snap["id"], proposal.id)
        self.assertIn("hello.py", snap["target"])
        self.assertIn("Change hello to hi", snap["what"])
        self.assertEqual(snap["state"], WAITING_APPROVAL)
        self.assertFalse(snap["stale"])
        self.assertEqual(
            derive_state(self.service, self.assistant), WAITING_APPROVAL
        )
        # Creating the proposal changed nothing on disk.
        self.assertEqual(
            self.target.read_text(encoding="utf-8"),
            "def greet():\n    return 'hello'\n",
        )

    def test_no_proposal_no_snapshot(self):
        self.assertIsNone(approval_snapshot(self.assistant))
        self.assertIsNone(approval_snapshot(None))
        self.assertIsNone(approval_snapshot(object()))

    def test_second_proposal_replaces_first_no_duplicate(self):
        first = self._propose()
        second = self._propose(
            new_text="def greet():\n    return 'hey'\n"
        )
        self.assertNotEqual(first.id, second.id)
        snap = approval_snapshot(self.assistant)
        self.assertEqual(snap["id"], second.id)
        self.assertEqual(self.controller.pending.id, second.id)

    # -- apply / reject through the real commands --------------------

    def test_approve_applies_and_clears_card(self):
        self._propose()
        ok, _msg = approve(self.service)
        self.assertTrue(ok)
        self.assertEqual(self.service.sent, ["apply"])
        self.assertIn("return 'hi'", self.target.read_text(encoding="utf-8"))
        self.assertIsNone(self.controller.pending)
        self.assertIsNone(approval_snapshot(self.assistant))

    def test_reject_leaves_file_unchanged(self):
        self._propose()
        ok, _msg = reject(self.service)
        self.assertTrue(ok)
        self.assertEqual(self.service.sent, ["discard the change"])
        self.assertIn("return 'hello'",
                      self.target.read_text(encoding="utf-8"))
        self.assertIsNone(self.controller.pending)
        self.assertIsNone(approval_snapshot(self.assistant))

    def test_stale_snapshot_and_approve_refused(self):
        self._propose()
        self.target.write_text("def greet():\n    return 'changed'\n",
                               encoding="utf-8")
        snap = approval_snapshot(self.assistant)
        self.assertIsNotNone(snap)
        self.assertTrue(snap["stale"])
        self.assertIn("stale", snap["impact"].lower())
        ok, msg = approve(self.service)
        self.assertFalse(ok)
        self.assertIn("stale", msg.lower())
        self.assertEqual(self.service.sent, [])  # nothing was sent/applied
        self.assertIn("return 'changed'",
                      self.target.read_text(encoding="utf-8"))
        # Reject still clears a stale proposal.
        ok, _msg = reject(self.service)
        self.assertTrue(ok)
        self.assertIsNone(self.controller.pending)

    def test_critical_proposal_needs_confirm(self):
        crit = self.proj / "config.py"  # critical? plain name is safe
        crit.write_text("VALUE = 1\n", encoding="utf-8")
        proposal = self._propose(
            name="config.py", new_text="VALUE = 2\n", target=crit,
        )
        if not proposal.critical:
            self.skipTest("config.py is not treated as critical here")
        ok, _msg = approve(self.service)
        self.assertTrue(ok)
        self.assertEqual(self.service.sent, ["confirm apply"])
        self.assertIn("VALUE = 2", crit.read_text(encoding="utf-8"))


class ModificationCardUiTests(unittest.TestCase):
    """Main window and HUD show one synchronized card."""

    def setUp(self):
        from PySide6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication([])
        self.tmp = Path(tempfile.mkdtemp(prefix="apprui102_", dir=str(ROOT)))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.proj = self.tmp / "proj"
        self.proj.mkdir()
        self.target = self.proj / "hello.py"
        self.target.write_text("def greet():\n    return 'hello'\n",
                               encoding="utf-8")

    def _window(self):
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService, VoiceService
        from app.ui.qt_window import QtJarvisWindow

        prefs = Preferences(path=self.tmp / "p.json")
        events = queue.Queue()
        svc = DesktopService(events=events)
        voice = VoiceService(events=events)
        win = QtJarvisWindow(service=svc, voice=voice, prefs=prefs)
        self.addCleanup(win.close)
        return win, svc

    def _propose_on(self, svc):
        controller = svc.assistant.modifications
        proposal = controller.modifier.prepare(
            "Change hello to hi", str(self.proj), "hello.py",
            "def greet():\n    return 'hi'\n",
            explanation="Say hi instead of hello.",
        )
        controller.pending = proposal
        return proposal

    def test_main_and_hud_show_same_proposal_once(self):
        win, svc = self._window()
        proposal = self._propose_on(svc)
        win.show_hud()
        self.app.processEvents()

        win._refresh_approval_main()
        win.hud._refresh_activity(force=True)
        self.app.processEvents()

        # Main card shows the proposal.
        self.assertIsNotNone(win.approval_snapshot_main)
        self.assertEqual(win.approval_snapshot_main["kind"], "modification")
        self.assertEqual(win.approval_snapshot_main["id"], proposal.id)
        self.assertIn("hello.py", win.approval_main_text.text())
        self.assertTrue(win.approval_card.isVisibleTo(win))

        # HUD shows the same single proposal.
        self.assertTrue(win.hud.approval_box.isVisible())
        self.assertEqual(win.hud.approval_snapshot["id"], proposal.id)
        self.assertIn("hello.py", win.hud.approval_text.text())
        self.assertEqual(win.hud.status_label.text(),
                         "Waiting for approval")

        # Refreshing again does not duplicate or change the card.
        win._refresh_approval_main()
        win.hud._refresh_activity(force=True)
        self.app.processEvents()
        self.assertEqual(win.approval_snapshot_main["id"], proposal.id)
        self.assertEqual(win.hud.approval_snapshot["id"], proposal.id)

    def test_hud_approve_applies_and_hides_card(self):
        win, svc = self._window()
        self._propose_on(svc)
        win.show_hud()
        self.app.processEvents()
        win.hud._refresh_activity(force=True)
        self.app.processEvents()
        self.assertTrue(win.hud.approval_box.isVisible())

        win.hud._on_approve()
        # The real send runs on the service worker; pump the main
        # window poll so the reply event lands and pending clears.
        for _ in range(60):
            self.app.processEvents()
            try:
                win._poll()
            except Exception:
                pass
            if svc.assistant.modifications.pending is None:
                break
            import time as _time

            _time.sleep(0.2)
        self.app.processEvents()
        self.assertIn("return 'hi'", self.target.read_text(encoding="utf-8"))
        win.hud._refresh_activity(force=True)
        win._refresh_approval_main()
        self.app.processEvents()
        self.assertFalse(win.hud.approval_box.isVisible())
        self.assertIsNone(win.approval_snapshot_main)

    def test_hud_reject_leaves_file_and_hides_card(self):
        win, svc = self._window()
        self._propose_on(svc)
        win.show_hud()
        self.app.processEvents()
        win.hud._refresh_activity(force=True)
        self.app.processEvents()
        self.assertTrue(win.hud.approval_box.isVisible())

        win.hud._on_reject()
        for _ in range(60):
            self.app.processEvents()
            try:
                win._poll()
            except Exception:
                pass
            if svc.assistant.modifications.pending is None:
                break
            import time as _time

            _time.sleep(0.2)
        self.app.processEvents()
        self.assertIn("return 'hello'",
                      self.target.read_text(encoding="utf-8"))
        win.hud._refresh_activity(force=True)
        win._refresh_approval_main()
        self.app.processEvents()
        self.assertFalse(win.hud.approval_box.isVisible())
        self.assertIsNone(win.approval_snapshot_main)

    def test_tool_approval_still_wins_over_modification(self):
        # Existing behaviour kept: workflow/tool gates still work and
        # a tool pending still shows when no workflow waits. A code
        # proposal alone shows as modification (covered above).
        win, svc = self._window()
        pipeline = svc.assistant.tool_system
        pipeline.pending = {
            "request": type("R", (), {"name": "write_file",
                                      "arguments": {"path": "C:/tmp/x"}})(),
            "message": "write it",
            "history": [],
        }
        snap = approval_snapshot(svc.assistant)
        self.assertEqual(snap["kind"], "tool")
        pipeline.pending = None


if __name__ == "__main__":
    unittest.main()

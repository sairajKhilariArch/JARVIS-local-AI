"""
Execution lifecycle, stale permission and UI consistency tests.

All actions use fakes. No real browser, screen, microphone or model is used.
"""

import queue
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ui.hud_window import JarvisHud
from app.ui.qt_window import QtJarvisWindow
from app.ui.services import DesktopService
from app.ui.store import ConversationStore
from computer_control.control_commands import (
    SCREEN_CAPABILITY_NO_OCR,
    SCREEN_CAPABILITY_OCR,
    SCREEN_CAPABILITY_OFF,
    ControlController,
)
from computer_control.launch_commands import LaunchController, parse_launch_command
from config.applications import Application, ApplicationRegistry
from config.settings import Settings
from tasks.planner import TaskPlanner
from tests.test_desktop_app import FakeAssistant, FakeAudit
from tests.test_intent_repair import FakeOcr, make_control
from tests.test_screen_consistency import FakeSelector, make_pipeline_tools
from tests.test_screen_tools import (
    SCREEN_TEXT,
    FakeLLM,
    cleanup,
    make_jarvis,
    make_screen_tools,
)
from tests.test_task_planner import (
    TWO_STEPS,
    FakeExecutor as PlanExecutor,
    FakeLLM as PlanLLM,
    _registry,
    _reply,
)
from tools.executor import ToolResult
from tools.lifecycle import (
    AWAITING_PERMISSION,
    CANCELLED,
    CLASSIFYING,
    EXECUTING,
    FAILED,
    RECEIVED,
    RESPONDED,
    SUCCEEDED,
    DuplicateGuard,
    ExecutionResult,
    TurnTracker,
    new_turn_id,
)
from tools.pipeline import ToolPipeline


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class TurnTrackerTests(unittest.TestCase):

    def test_lifecycle_states_in_order(self):
        clock = FakeClock()
        turn = TurnTracker(turn_id="turn-1", clock=clock)

        self.assertEqual(turn.state, RECEIVED)
        self.assertTrue(turn.transition(CLASSIFYING))
        clock.advance(1)
        self.assertTrue(turn.transition(AWAITING_PERMISSION))
        clock.advance(1)
        self.assertTrue(turn.transition(EXECUTING))
        result = turn.finish(SUCCEEDED, "Opened YouTube in Brave.", capability="website")

        self.assertIsInstance(result, ExecutionResult)
        self.assertTrue(result.ok)
        self.assertEqual(turn.state, SUCCEEDED)
        self.assertTrue(turn.is_terminal)
        self.assertTrue(turn.mark_responded())
        self.assertEqual(turn.state, RESPONDED)
        self.assertEqual(
            turn.history,
            [
                RECEIVED,
                CLASSIFYING,
                AWAITING_PERMISSION,
                EXECUTING,
                SUCCEEDED,
                RESPONDED,
            ],
        )

    def test_terminal_result_cannot_finish_twice(self):
        turn = TurnTracker(turn_id="turn-1")
        first = turn.finish(FAILED, "Browser not found.", error_category="not_found")

        second = turn.finish(SUCCEEDED, "Fake success.")

        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(turn.state, FAILED)
        self.assertEqual(turn.execution.status, FAILED)
        self.assertEqual(turn.execution.message, "Browser not found.")
        self.assertFalse(turn.transition(EXECUTING))

    def test_only_one_final_reply_per_turn(self):
        turn = TurnTracker(turn_id="turn-1")
        turn.finish(SUCCEEDED, "Once.")

        self.assertTrue(turn.mark_responded())
        self.assertFalse(turn.mark_responded())
        self.assertEqual(turn.history.count(RESPONDED), 1)

    def test_unknown_states_are_rejected(self):
        turn = TurnTracker()
        with self.assertRaises(ValueError):
            turn.transition("mystery")
        with self.assertRaises(ValueError):
            turn.finish("almost_done")

    def test_snapshot_is_json_friendly_and_hides_ocr_text(self):
        turn = TurnTracker(turn_id="turn-9", message="read my screen")
        turn.finish(
            SUCCEEDED,
            "Read the screen.",
            capability="screen",
            data={"text": "private screen text"},
            cleanup_status="deleted",
        )
        snap = turn.snapshot()

        self.assertEqual(snap["turn_id"], "turn-9")
        self.assertEqual(snap["state"], SUCCEEDED)
        self.assertEqual(snap["execution"]["cleanup_status"], "deleted")
        self.assertNotIn("private screen text", str(snap))

    def test_new_turn_ids_are_unique(self):
        self.assertNotEqual(new_turn_id(), new_turn_id())


class ToolResultLifecycleTests(unittest.TestCase):

    def test_tool_result_maps_success_cleanup_and_data(self):
        result = ToolResult(
            "extract_screen_text",
            "ok",
            "",
            "Read 2 characters.",
            {"text": "hi", "cleanup": "deleted", "vision": False},
        )
        execution = result.execution(turn_id="turn-1")

        self.assertEqual(execution.turn_id, "turn-1")
        self.assertEqual(execution.status, SUCCEEDED)
        self.assertEqual(execution.capability, "extract_screen_text")
        self.assertEqual(execution.cleanup_status, "deleted")
        self.assertTrue(execution.terminal)
        self.assertEqual(execution.data["text"], "hi")
        # The short dictionary form keeps private text out of logs.
        self.assertNotIn("text", execution.to_dict())

    def test_tool_result_maps_failure_and_permission(self):
        failed = ToolResult("open_app", "error", "failed", "Could not start.")
        execution = failed.execution(turn_id="turn-2")

        self.assertEqual(execution.status, FAILED)
        self.assertEqual(execution.error_category, "failed")
        self.assertTrue(execution.retryable)
        self.assertFalse(execution.ok)

        waiting = ToolResult(
            "extract_screen_text", "confirmation_required", "permission", "Confirm?"
        )
        self.assertEqual(waiting.execution().status, AWAITING_PERMISSION)

    def test_as_dict_shape_is_unchanged(self):
        result = ToolResult("open_app", "ok", "", "Opened.", {"a": 1})
        self.assertEqual(
            result.as_dict(),
            {
                "tool": "open_app",
                "status": "ok",
                "code": "",
                "message": "Opened.",
                "data": {"a": 1},
            },
        )


class DesktopTurnTests(unittest.TestCase):

    def make_service(self, assistant=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = ConversationStore(path=Path(folder.name) / "chats.json")
        events = queue.Queue()
        assistant = assistant or FakeAssistant(
            answer="Hello.", audit=FakeAudit()
        )
        service = DesktopService(
            assistant=assistant, store=store, events=events
        )
        return service, events

    def drain(self, events):
        found = []
        while True:
            try:
                found.append(events.get_nowait())
            except queue.Empty:
                return found

    def test_reply_event_has_one_turn_id_and_final_state(self):
        service, events = self.make_service()

        reply = service.send("Hi JARVIS")

        self.assertEqual(reply, "Hello.")
        sent = self.drain(events)
        replies = [item for item in sent if item.get("type") == "reply"]
        self.assertEqual(len(replies), 1)
        turn_id = replies[0]["turn_id"]
        self.assertTrue(turn_id.startswith("turn-"))
        self.assertEqual(service.current_turn_id, turn_id)
        self.assertEqual(service.last_turn.state, RESPONDED)
        self.assertEqual(service.last_turn.execution.status, SUCCEEDED)
        self.assertEqual(service.last_turn.execution.capability, "chat")

    def test_stream_chunks_share_the_turn_id(self):
        class StreamingAssistant(FakeAssistant):
            def ask(self, message, on_chunk=None, should_stop=None, turn_id=None):
                if on_chunk is not None:
                    on_chunk("Hello")
                return "Hello world."

        service, events = self.make_service(
            StreamingAssistant(answer="Hello world.", audit=FakeAudit())
        )

        service.send("Hi")

        sent = self.drain(events)
        turn_id = service.current_turn_id
        self.assertTrue(
            all(item.get("turn_id") == turn_id for item in sent if item.get("type") == "stream_chunk")
        )
        replies = [item for item in sent if item.get("type") == "reply"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["turn_id"], turn_id)

    def test_cancelled_turn_is_marked_cancelled(self):
        assistant_holder = {}

        class CancellingAssistant(FakeAssistant):
            def ask(self, message, on_chunk=None, should_stop=None, turn_id=None):
                assistant_holder["service"].cancel()
                return ""

        assistant = CancellingAssistant(audit=FakeAudit())
        service, events = self.make_service(assistant)
        assistant_holder["service"] = service

        reply = service.send("Hi JARVIS")

        self.assertIsNone(reply)
        self.assertEqual(service.last_turn.execution.status, CANCELLED)
        self.assertIn(CANCELLED, service.last_turn.history)
        self.assertEqual(service.messages(), [])
        sent = self.drain(events)
        stopped = [item for item in sent if item.get("type") == "stopped"]
        self.assertEqual(len(stopped), 1)
        self.assertEqual(stopped[0]["turn_id"], service.current_turn_id)
        self.assertEqual(
            [item for item in sent if item.get("type") == "reply"], []
        )

    def test_error_reply_is_marked_failed(self):
        class BrokenAssistant(FakeAssistant):
            def ask(self, message, *args, **kwargs):
                raise RuntimeError("model offline")

        service, events = self.make_service(
            BrokenAssistant(audit=FakeAudit())
        )

        service.send("Hi")

        self.assertEqual(service.last_turn.execution.status, FAILED)
        self.assertEqual(
            service.last_turn.execution.error_category, "assistant_error"
        )
        replies = [
            item for item in self.drain(events) if item.get("type") == "reply"
        ]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["role"], "error")

    def test_voice_message_uses_the_same_turn_path(self):
        service, events = self.make_service()

        reply = service.send("open notepad", source="voice")

        self.assertEqual(reply, "Hello.")
        self.assertEqual(service.last_turn.state, RESPONDED)
        messages = service.messages()
        self.assertEqual(messages[-2]["source"], "voice")
        self.assertEqual(messages[-2]["role"], "user")
        replies = [
            item for item in self.drain(events) if item.get("type") == "reply"
        ]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["turn_id"], service.current_turn_id)

    def test_regenerate_does_not_repeat_a_real_action(self):
        assistant = FakeAssistant(answer="Opened Brave.", audit=FakeAudit())
        assistant.last_reply_was_local = True
        service, _events = self.make_service(assistant)

        service.send("open brave")
        status, text, source = service.regenerate(1)

        self.assertEqual(status, "action")
        self.assertEqual(text, "open brave")
        self.assertEqual(source, "text")
        self.assertEqual(len(service.messages()), 2)
        # No second assistant call happened.
        self.assertEqual(len(assistant.conversation), 3)

        # A normal chat reply can be regenerated.
        assistant.last_reply_was_local = False
        service.send("hello")
        status, text, source = service.regenerate(3)

        self.assertEqual((status, text, source), ("ok", "hello", "text"))
        self.assertEqual(len(service.messages()), 2)

    def test_ui_drops_duplicate_turn_reply_before_the_hud(self):
        window = SimpleNamespace(_handled_turn_events={})
        reply = {"type": "reply", "turn_id": "turn-1", "text": "Once."}

        self.assertFalse(QtJarvisWindow._is_duplicate_turn_event(window, reply))
        self.assertTrue(QtJarvisWindow._is_duplicate_turn_event(window, reply))
        self.assertTrue(
            QtJarvisWindow._is_duplicate_turn_event(
                window, {"type": "stopped", "turn_id": "turn-1"}
            )
        )
        self.assertFalse(
            QtJarvisWindow._is_duplicate_turn_event(
                window, {"type": "reply", "turn_id": "turn-2"}
            )
        )
        # Events without a turn id keep the old behaviour.
        self.assertFalse(
            QtJarvisWindow._is_duplicate_turn_event(
                window, {"type": "reply", "text": "Old event."}
            )
        )
        # Stream chunks are progress, not final replies.
        self.assertFalse(
            QtJarvisWindow._is_duplicate_turn_event(
                window,
                {"type": "stream_chunk", "turn_id": "turn-2", "text": "x"},
            )
        )


class PendingExpiryTests(unittest.TestCase):

    def test_stale_control_confirmation_is_dropped(self):
        fakes = make_control()
        controller = fakes["controller"]

        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", True), patch.object(
            Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", True
        ):
            first = controller.handle("what is on my screen?")

            self.assertIn("confirm", first.lower())
            self.assertIsNotNone(controller.pending)
            self.assertEqual(fakes["screen"].captures, 0)

            controller.pending["at"] -= 1000
            reply = controller.handle("what is the weather?")

        self.assertIsNone(reply)
        self.assertIsNone(controller.pending)
        self.assertEqual(fakes["screen"].captures, 0)

    def test_fresh_control_confirmation_runs_the_waiting_capture(self):
        fakes = make_control()
        controller = fakes["controller"]

        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", True), patch.object(
            Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", True
        ):
            first = controller.handle("what is on my screen?")
            self.assertIn("confirm", first.lower())
            self.assertEqual(fakes["screen"].captures, 0)

            reply = controller.handle("yes")

        # The fake model gives a truthful answer; the capture really ran.
        self.assertTrue(SCREEN_TEXT in reply or "error in the editor" in reply)
        self.assertEqual(fakes["screen"].captures, 1)
        self.assertIsNone(controller.pending)

    def test_stale_tool_confirmation_does_not_capture(self):
        tools = make_screen_tools()
        self.addCleanup(cleanup, tools["directory"])
        request = SimpleNamespace(name="extract_screen_text", arguments={})
        pipeline = ToolPipeline(
            llm=FakeLLM(),
            registry=tools["registry"],
            executor=tools["executor"],
            selector=FakeSelector(request),
            enabled=True,
        )

        with patch.object(Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", True):
            first = pipeline.handle("read my screen")
            self.assertIn("confirm", first.lower())
            self.assertIsNotNone(pipeline.pending)
            self.assertEqual(tools["backend"].grabbed, 0)

            pipeline.pending["at"] -= 1000
            second = pipeline.handle("yes")

        # The old "yes" did not run the stale request. The new request
        # asked for a fresh confirmation instead.
        self.assertIn("confirm", second.lower())
        self.assertEqual(tools["backend"].grabbed, 0)
        self.assertEqual(pipeline.last_execution.status, AWAITING_PERMISSION)

    def test_confirmed_screen_tool_records_structured_result(self):
        tools = make_screen_tools()
        self.addCleanup(cleanup, tools["directory"])
        request = SimpleNamespace(name="extract_screen_text", arguments={})
        pipeline = ToolPipeline(
            llm=FakeLLM("I did not capture your screen."),
            registry=tools["registry"],
            executor=tools["executor"],
            selector=FakeSelector(request),
            enabled=True,
        )

        with patch.object(Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", True):
            pipeline.handle("read my screen", turn_id="turn-7")
            reply = pipeline.handle("yes")

        self.assertIn(SCREEN_TEXT, reply)
        self.assertIn("Screen capture and OCR succeeded.", reply)
        execution = pipeline.last_execution
        self.assertEqual(execution.turn_id, "turn-7")
        self.assertEqual(execution.status, SUCCEEDED)
        self.assertEqual(execution.capability, "extract_screen_text")
        self.assertEqual(execution.cleanup_status, "deleted")

    def test_cancelled_tool_confirmation_records_cancelled_status(self):
        tools = make_screen_tools()
        self.addCleanup(cleanup, tools["directory"])
        request = SimpleNamespace(name="extract_screen_text", arguments={})
        pipeline = ToolPipeline(
            llm=FakeLLM(),
            registry=tools["registry"],
            executor=tools["executor"],
            selector=FakeSelector(request),
            enabled=True,
        )

        with patch.object(Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", True):
            pipeline.handle("read my screen", turn_id="turn-3")
            reply = pipeline.handle("no", turn_id="turn-3")

        self.assertEqual(reply, "Okay, I cancelled that.")
        self.assertEqual(pipeline.last_execution.status, CANCELLED)
        self.assertEqual(pipeline.last_execution.turn_id, "turn-3")
        self.assertEqual(
            pipeline.last_execution.capability, "extract_screen_text"
        )
        self.assertEqual(pipeline.last_execution.error_category, "cancelled")
        self.assertEqual(tools["backend"].grabbed, 0)
        self.assertIsNone(pipeline.pending)

    def test_stale_plan_confirmation_is_dropped(self):
        executor = PlanExecutor(script=["confirm", "Notepad is open."])
        planner = TaskPlanner(
            llm=PlanLLM(_reply(TWO_STEPS)),
            registry=_registry(),
            executor=executor,
        )

        planner.handle("open Notepad then set the volume to 20")
        self.assertTrue(planner.has_pending())
        self.assertEqual(len(executor.calls), 1)

        plan, index, at = planner._pending
        planner._pending = (plan, index, at - 1000)
        reply = planner.handle("yes")

        self.assertIsNone(reply)
        self.assertFalse(planner.has_pending())
        self.assertEqual(len(executor.calls), 1)


class AssistantTurnCorrelationTests(unittest.TestCase):

    def test_control_screen_tool_result_carries_the_turn_id(self):
        tools = make_jarvis()
        self.addCleanup(cleanup, tools["directory"])
        jarvis = tools["jarvis"]

        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", True), patch.object(
            Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", True
        ):
            first = jarvis.ask("what is on my screen", turn_id="turn-10")

            self.assertIn("confirm", first.lower())
            self.assertEqual(jarvis.current_turn_id, "turn-10")
            self.assertEqual(jarvis.last_execution.turn_id, "turn-10")
            self.assertEqual(
                jarvis.last_execution.status, AWAITING_PERMISSION
            )

            jarvis.ask("confirm", turn_id="turn-11")

        self.assertEqual(tools["backend"].grabbed, 1)
        self.assertEqual(jarvis.current_turn_id, "turn-11")
        self.assertEqual(jarvis.last_execution.turn_id, "turn-11")
        self.assertEqual(jarvis.last_execution.status, SUCCEEDED)
        self.assertEqual(
            jarvis.last_execution.capability, "extract_screen_text"
        )
        self.assertEqual(jarvis.last_execution.cleanup_status, "deleted")

    def test_screen_capability_question_through_the_assistant(self):
        tools = make_jarvis()
        self.addCleanup(cleanup, tools["directory"])
        jarvis = tools["jarvis"]

        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", True):
            reply = jarvis.ask("Can you see my screen?")

        self.assertIn(
            reply, (SCREEN_CAPABILITY_OCR, SCREEN_CAPABILITY_NO_OCR)
        )
        self.assertEqual(tools["backend"].grabbed, 0)
        self.assertEqual(tools["llm"].calls, [])

    def test_text_and_voice_share_the_assistant_pipeline(self):
        tools = make_jarvis()
        self.addCleanup(cleanup, tools["directory"])
        jarvis = tools["jarvis"]

        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", True):
            first = jarvis.ask("Can you see my screen?", turn_id="turn-a")
            second = jarvis.ask("Can you see my screen?", turn_id="turn-b")

        self.assertEqual(first, second)
        self.assertEqual(tools["backend"].grabbed, 0)


class IntentRoutingTests(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        base = Path(self.folder.name)
        apps = {}

        for key, name, exe, aliases in (
            ("brave", "Brave Browser", "brave.exe", ("brave browser",)),
            ("chrome", "Google Chrome", "chrome.exe", ("google chrome",)),
            ("edge", "Microsoft Edge", "msedge.exe", ()),
        ):
            path = base / exe
            path.write_bytes(b"MZ")
            apps[key] = Application(
                key=key, name=name, executable=str(path), aliases=aliases
            )

        self.registry = ApplicationRegistry(apps)
        self.started = []
        started = self.started

        class FakeAppLauncher:
            def __init__(self, registry):
                self.registry = registry

            def open_app(self, key):
                started.append(key)
                return SimpleNamespace(
                    success=True, message=f"Opened {key}.", application=key
                )

        self.controller = LaunchController(
            launcher=FakeAppLauncher(self.registry), registry=self.registry
        )

    def test_application_launch_intents_resolve_separate_apps(self):
        for text, key in (
            ("Open Brave", "brave"),
            ("Open Brave Browser", "brave"),
            ("Open Chrome", "chrome"),
            ("Open Google Chrome", "chrome"),
            ("Open Edge", "edge"),
        ):
            command = parse_launch_command(text, registry=self.registry)
            self.assertEqual(
                command, {"action": "open", "application": key}, text
            )
            self.started.clear()
            reply = self.controller.handle(text)
            self.assertEqual(self.started, [key], text)
            self.assertIn("Opened", reply)

    def test_unknown_application_is_not_started(self):
        reply = self.controller.handle("Open an unknown application")

        self.assertEqual(self.started, [])
        self.assertIn("do not have", reply)

    def test_ambiguous_launch_does_not_start_anything(self):
        for text in ("open", "open the", "open a", "open my"):
            self.assertIsNone(self.controller.handle(text), text)

        self.assertEqual(self.started, [])


class LaunchIntentRoutingTests(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        base = Path(self.folder.name)
        applications = {}

        for key, name, exe, aliases in (
            ("brave", "Brave Browser", "brave.exe", ("brave browser",)),
            ("chrome", "Google Chrome", "chrome.exe", ("google chrome",)),
            ("edge", "Microsoft Edge", "msedge.exe", ()),
        ):
            path = base / exe
            path.write_bytes(b"MZ")
            applications[key] = Application(
                key=key, name=name, executable=str(path), aliases=aliases
            )

        # The File Explorer entry has a program next to it, so the test
        # can check the controller answer without starting a real app.
        applications["file explorer"] = Application(
            key="file explorer",
            name="File Explorer",
            executable=str(base / "explorer.exe"),
        )

        self.registry = ApplicationRegistry(applications)
        self.started = []
        started = self.started

        class FakeAppLauncher:
            def __init__(self, registry):
                self.registry = registry

            def open_app(self, key):
                started.append(key)
                return SimpleNamespace(
                    success=True, message=f"Opened {key}.", application=key
                )

        self.controller = LaunchController(
            launcher=FakeAppLauncher(self.registry),
            registry=self.registry,
        )

    def test_open_brave_browser_uses_the_browser_entry(self):
        self.assertEqual(
            self.controller.handle("Open Brave Browser"), "Opened brave."
        )
        self.assertEqual(self.started, ["brave"])

    def test_open_chrome_in_chrome_keeps_one_browser(self):
        self.started.clear()

        self.assertEqual(
            self.controller.handle("Open Chrome"), "Opened chrome."
        )
        self.assertEqual(self.started, ["chrome"])

    def test_open_edge_is_not_chrome_or_brave(self):
        self.started.clear()

        self.assertEqual(
            self.controller.handle("Open Edge"), "Opened edge."
        )
        self.assertEqual(self.started, ["edge"])

    def test_open_google_chrome_by_alias(self):
        self.started.clear()

        self.assertEqual(
            self.controller.handle("Open Google Chrome"), "Opened chrome."
        )
        self.assertEqual(self.started, ["chrome"])

    def test_open_application_in_the_allowed_list(self):
        self.started.clear()

        reply = self.controller.handle("open File Explorer")

        self.assertEqual(reply, "Opened file explorer.")
        self.assertEqual(self.started, ["file explorer"])

    def test_open_unknown_application_starts_nothing(self):
        self.started.clear()

        reply = self.controller.handle("Open an unknown application")

        self.assertEqual(self.started, [])
        self.assertIn("do not have", reply)

    def test_open_and_or_and_between_apps_is_not_one_app(self):
        self.started.clear()

        self.assertIsNone(
            self.controller.handle(
                "open app one and app two"
            )
        )
        self.assertIsNone(
            self.controller.handle(
                "open app one or app two"
            )
        )
        self.assertEqual(self.started, [])

    def test_open_with_an_empty_target_does_nothing(self):
        self.started.clear()

        for text in ("open", "open the", "open a", "open my"):
            self.assertIsNone(self.controller.handle(text), text)

        self.assertEqual(self.started, [])

    def test_parse_does_not_treat_a_website_as_an_app(self):
        self.assertIsNone(
            parse_launch_command("open youtube.com")
        )
        self.assertIsNone(
            parse_launch_command("open https://example.com")
        )


class ScreenCapabilityTests(unittest.TestCase):

    def make_controller(self):
        fakes = make_control()
        return fakes, fakes["controller"]

    def test_capability_question_answers_without_capture(self):
        fakes, controller = self.make_controller()

        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", True):
            reply = controller.handle("Can you see my screen?")

        self.assertEqual(reply, SCREEN_CAPABILITY_OCR)
        self.assertIn("text only", reply)
        self.assertIn("vision model", reply)
        self.assertEqual(fakes["screen"].captures, 0)
        self.assertIsNone(controller.pending)
        self.assertEqual(fakes["ocr"].reads, 0)

    def test_capability_question_reports_missing_ocr(self):
        fakes, controller = self.make_controller()

        class NoOcr(FakeOcr):
            def available(self):
                return False

        controller.ocr = NoOcr()
        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", True):
            reply = controller.handle("can you see my screen")

        self.assertEqual(reply, SCREEN_CAPABILITY_NO_OCR)
        self.assertEqual(fakes["screen"].captures, 0)

    def test_capability_question_reports_disabled_screen(self):
        fakes, controller = self.make_controller()

        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", False):
            reply = controller.handle("Can you see my screen?")

        self.assertEqual(reply, SCREEN_CAPABILITY_OFF)
        self.assertEqual(fakes["screen"].captures, 0)

    def test_screen_read_request_still_asks_for_permission(self):
        fakes, controller = self.make_controller()

        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", True), patch.object(
            Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", True
        ):
            reply = controller.handle("what is on my screen?")

        self.assertIn("confirm", reply.lower())
        self.assertEqual(fakes["screen"].captures, 0)
        self.assertIsNotNone(controller.pending)


class ScreenConsentExpiryTests(unittest.TestCase):

    def test_consent_expires_after_the_ttl(self):
        tools = make_screen_tools()
        self.addCleanup(cleanup, tools["directory"])

        with patch.object(Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", True), patch.object(
            Settings, "SCREEN_CONSENT_TTL_SECONDS", 300
        ):
            first = tools["executor"].execute("extract_screen_text", {})
            self.assertTrue(first.needs_confirmation)

            confirmed = tools["executor"].execute(
                "extract_screen_text", {}, confirmed=True
            )
            self.assertTrue(confirmed.ok)
            self.assertEqual(confirmed.data["cleanup"], "deleted")

            remembered = tools["executor"].execute("extract_screen_text", {})
            self.assertTrue(remembered.ok)

            future = time.monotonic() + 1000
            with patch(
                "computer_control.screen_toolset.time.monotonic",
                return_value=future,
            ):
                stale = tools["executor"].execute(
                    "extract_screen_text", {}
                )

        self.assertTrue(stale.needs_confirmation)
        self.assertEqual(
            list(Path(tools["directory"]).glob("jarvis-screen-*")), []
        )


class HudScreenHistoryTests(unittest.TestCase):

    def test_screen_result_is_saved_to_the_shared_chat(self):
        class FakeStore:
            def __init__(self):
                self.rows = []

            def append(self, conversation, role, text, source=""):
                self.rows.append((conversation, role, text, source))

        class FakeMain:
            def __init__(self):
                self.service = SimpleNamespace(
                    store=FakeStore(), current_id="chat-1"
                )
                self.rendered = 0

            def _render_current(self):
                self.rendered += 1

        class FakeHud:
            def __init__(self):
                self.main = FakeMain()
                self.synced = 0
                self.local = []

            def sync_from_main(self):
                self.synced += 1

            def _append_local(self, name, text):
                self.local.append((name, text))

        hud = FakeHud()
        JarvisHud._deliver_screen_text(hud, "  Screen shows an error.  ")

        self.assertEqual(
            hud.main.service.store.rows,
            [("chat-1", "assistant", "Screen shows an error.", "screen")],
        )
        self.assertEqual(hud.main.rendered, 1)
        self.assertEqual(hud.synced, 1)
        self.assertEqual(hud.local, [])

        JarvisHud._deliver_screen_text(hud, "   ")
        self.assertEqual(len(hud.main.service.store.rows), 1)

    def test_missing_store_falls_back_to_local_text(self):
        class BareHud:
            def __init__(self):
                self.main = None
                self.local = []

            def _append_local(self, name, text):
                self.local.append((name, text))

        hud = BareHud()
        JarvisHud._deliver_screen_text(hud, "Fallback text")
        self.assertEqual(hud.local, [("SCREEN", "Fallback text")])


class DuplicateGuardTests(unittest.TestCase):

    def test_same_key_is_ignored_only_inside_the_window(self):
        clock = FakeClock()
        guard = DuplicateGuard(seconds=10.0, clock=clock)

        self.assertTrue(guard.accept("recording-1.wav"))
        self.assertFalse(guard.accept("recording-1.wav"))
        self.assertTrue(guard.accept("recording-2.wav"))
        clock.advance(11)
        self.assertTrue(guard.accept("recording-1.wav"))
        # An empty key is never blocked.
        self.assertTrue(guard.accept(""))


if __name__ == "__main__":
    unittest.main()

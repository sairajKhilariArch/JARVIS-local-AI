"""
Screen capture, OCR and final-response consistency tests.

Every capture and OCR call is faked. The tests check that a successful OCR
result is reported honestly, that a failed picture cleanup is not hidden,
and that a later model answer cannot deny a capture that really happened.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from computer_control.control_commands import ControlController
from computer_control.screen import Capture, ScreenCapture
from tests.test_intent_repair import FakeLLM as ControlFakeLLM
from tests.test_screen_tools import (
    SCREEN_TEXT,
    FakeLLM,
    cleanup,
    make_screen_tools,
)
from tools.audit import ToolAuditLog
from tools.executor import ToolExecutor
from tools.permissions import PermissionPolicy
from tools.pipeline import (
    ToolPipeline,
    contradicts_screen_result,
    grounded_screen_answer,
)
from tools.registry import Tool, ToolRegistry


class ScreenCleanupTests(unittest.TestCase):

    def test_extract_reports_deleted_when_file_is_gone(self):
        tools = make_screen_tools()
        self.addCleanup(cleanup, tools["directory"])

        result = tools["executor"].execute(
            "extract_screen_text", {}, confirmed=True
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.data["cleanup"], "deleted")
        self.assertIs(result.data["vision"], False)
        self.assertIn("picture was deleted", result.message)
        self.assertEqual(
            list(Path(tools["directory"]).glob("jarvis-screen-*")), []
        )

    def test_extract_reports_cleanup_failure_honestly(self):
        tools = make_screen_tools()
        self.addCleanup(cleanup, tools["directory"])
        tools["screen"].discard = lambda capture: False

        result = tools["executor"].execute(
            "extract_screen_text", {}, confirmed=True
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.data["cleanup"], "failed")
        self.assertIn("could not delete", result.message)
        self.assertNotIn("picture was deleted", result.message)
        self.assertEqual(
            len(list(Path(tools["directory"]).glob("jarvis-screen-*"))), 1
        )

    def test_capture_reports_cleanup_failure_honestly(self):
        tools = make_screen_tools()
        self.addCleanup(cleanup, tools["directory"])
        tools["screen"].discard = lambda capture: False

        result = tools["executor"].execute(
            "capture_screen", {}, confirmed=True
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.data["cleanup"], "failed")
        self.assertTrue(result.data["kept"])
        self.assertIn("could not delete", result.message)
        self.assertNotIn("was not kept", result.message)

    def test_ocr_failure_still_deletes_the_picture(self):
        from computer_control.control_errors import OcrUnavailable

        tools = make_screen_tools(ocr_error=OcrUnavailable("no tesseract"))
        self.addCleanup(cleanup, tools["directory"])

        result = tools["executor"].execute(
            "extract_screen_text", {}, confirmed=True
        )

        self.assertFalse(result.ok)
        self.assertEqual(
            list(Path(tools["directory"]).glob("jarvis-screen-*")), []
        )


class RawScreenDiscardTests(unittest.TestCase):

    def test_discard_returns_true_only_when_file_is_gone(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "shot.png"
            path.write_bytes(b"fake")
            capture = Capture(path=path, width=10, height=10)
            screen = ScreenCapture(
                backend=SimpleNamespace(), directory=folder
            )

            self.assertTrue(screen.discard(capture))
            self.assertFalse(path.exists())
            self.assertTrue(screen.discard(capture))

            path.write_bytes(b"fake")

            with patch.object(Path, "unlink", side_effect=OSError("denied")):
                self.assertFalse(screen.discard(capture))


class FakeSelector:
    def __init__(self, request):
        self.request = request
        self.choices = []

    def choose(self, text, registry, history=None, tool_results=None):
        self.choices.append(tool_results is not None)

        if tool_results is not None:
            return None

        return self.request


def make_pipeline_tools():
    registry = ToolRegistry()
    registry.register(Tool(
        name="extract_screen_text",
        description="Capture the main screen once and read its text.",
        handler=lambda **arguments: {
            "message": (
                "I read 24 characters from the screen with OCR. "
                "The picture was deleted."
            ),
            "data": {
                "text": SCREEN_TEXT,
                "characters": len(SCREEN_TEXT),
                "lines": 1,
                "words": len(SCREEN_TEXT.split()),
                "vision": False,
                "cleanup": "deleted",
            },
        },
        permissions=("screen",),
        category="screen",
    ))
    registry.register(Tool(
        name="describe_screen",
        description="Describe the screen with OCR when no vision model is loaded.",
        handler=lambda **arguments: {
            "message": (
                "I read 24 characters from the screen with OCR. No vision "
                "model is loaded, so I cannot understand the picture itself."
            ),
            "data": {"text": SCREEN_TEXT, "vision": False},
        },
        permissions=("screen",),
        category="screen",
    ))
    executor = ToolExecutor(
        registry,
        policy=PermissionPolicy(granted=frozenset({"screen"})),
        audit=ToolAuditLog(limit=20),
        confirm_destructive=False,
    )
    return registry, executor


class PipelineGroundingTests(unittest.TestCase):

    def test_successful_ocr_gets_a_grounded_reply(self):
        registry, executor = make_pipeline_tools()
        llm = FakeLLM("I did not capture your screen.")
        selector = FakeSelector(
            SimpleNamespace(name="extract_screen_text", arguments={})
        )
        pipeline = ToolPipeline(
            llm=llm, registry=registry, executor=executor,
            selector=selector, enabled=True,
        )

        reply = pipeline.handle("read my screen")

        self.assertIn("Screen capture and OCR succeeded.", reply)
        self.assertIn(SCREEN_TEXT, reply)
        self.assertIn("The picture was deleted.", reply)
        self.assertIn("No vision model analysed the picture.", reply)
        self.assertNotIn("did not capture", reply.lower())
        self.assertEqual(llm.calls, [])

    def test_describe_screen_reply_is_the_tool_message(self):
        registry, executor = make_pipeline_tools()
        llm = FakeLLM("I have no vision model loaded, so I cannot see.")
        selector = FakeSelector(
            SimpleNamespace(name="describe_screen", arguments={})
        )
        pipeline = ToolPipeline(
            llm=llm, registry=registry, executor=executor,
            selector=selector, enabled=True,
        )

        reply = pipeline.handle("what is on my screen")

        self.assertIn("with OCR", reply)
        self.assertIn("No vision model is loaded", reply)
        self.assertEqual(llm.calls, [])

    def test_contradictory_model_answer_is_replaced(self):
        registry, executor = make_pipeline_tools()
        result = executor.execute("extract_screen_text", {})
        llm = FakeLLM("I did not capture your screen. No vision model is loaded.")
        pipeline = ToolPipeline(
            llm=llm, registry=registry, executor=executor, enabled=True
        )

        reply = pipeline._answer("read my screen", [], [result])

        self.assertIn("Screen capture and OCR succeeded.", reply)
        self.assertIn(SCREEN_TEXT, reply)
        self.assertNotIn("did not capture", reply.lower())

    def test_truthful_model_answer_is_kept(self):
        registry, executor = make_pipeline_tools()
        result = executor.execute("extract_screen_text", {})
        llm = FakeLLM("The screen shows a module error.")
        pipeline = ToolPipeline(
            llm=llm, registry=registry, executor=executor, enabled=True
        )

        reply = pipeline._answer("read my screen", [], [result])

        self.assertEqual(reply, "The screen shows a module error.")

    def test_grounded_reply_mentions_cleanup_failure(self):
        result = SimpleNamespace(
            tool="extract_screen_text", ok=True,
            data={
                "text": SCREEN_TEXT, "characters": len(SCREEN_TEXT),
                "cleanup": "failed",
            },
        )

        reply = grounded_screen_answer(result)

        self.assertIn("could not delete", reply)
        self.assertNotIn("The picture was deleted.", reply)

    def test_contradiction_detector(self):
        self.assertTrue(contradicts_screen_result("I did not capture the screen."))
        self.assertTrue(contradicts_screen_result("No screenshot was taken."))
        self.assertFalse(
            contradicts_screen_result("I captured the screen and read the text.")
        )


class ScreenExplanationTests(unittest.TestCase):

    def test_model_cannot_deny_a_successful_capture(self):
        controller = ControlController(
            llm=ControlFakeLLM("Sorry, I did not capture your screen.")
        )

        reply = controller._explain_screen(SCREEN_TEXT, "what is on my screen?")

        self.assertIn("Screen capture and OCR succeeded.", reply)
        self.assertIn(SCREEN_TEXT, reply)
        self.assertNotIn("did not capture", reply.lower())

    def test_truthful_model_explanation_is_kept(self):
        controller = ControlController(
            llm=ControlFakeLLM("The screen shows a module error.")
        )

        reply = controller._explain_screen(SCREEN_TEXT, "what is on my screen?")

        self.assertEqual(reply, "The screen shows a module error.")

    def test_no_model_returns_the_read_text(self):
        controller = ControlController(llm=None)

        reply = controller._explain_screen(SCREEN_TEXT, "read my screen")

        self.assertIn(SCREEN_TEXT, reply)


if __name__ == "__main__":
    unittest.main()

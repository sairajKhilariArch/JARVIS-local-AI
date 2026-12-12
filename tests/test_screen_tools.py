"""
Screen capture and OCR tool tests.

Every capture is faked, so no test reads the real desktop. OCR is faked too,
so no test needs Tesseract. Files live in a temporary folder and are
removed after each test.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.voice_assistant as voice_assistant
from app.assistant import JARVIS
from app.text_chat import TextChat
from computer_control.control_commands import ControlController
from computer_control.control_errors import (
    ControlError,
    OcrUnavailable,
)
from computer_control.keyboard import KeyboardControl
from computer_control.mouse import MouseControl
from computer_control.ocr import OcrEngine
from computer_control.screen import ScreenCapture
from computer_control.screen_toolset import (
    CONSENT_MESSAGE,
    TOOL_NAMES,
    build_screen_registry,
)
from config.settings import Settings
from tools.audit import ToolAuditLog
from tools.executor import ToolExecutor
from tools.permissions import PermissionPolicy
from tools.pipeline import ToolPipeline
from tools.registry import ToolRegistry


SCREEN_TEXT = "Error: ModuleNotFoundError: no module named foo"


class FakeImage:
    def __init__(self, size=(1920, 1080)):
        self.size = size


class FakeScreenBackend:
    def __init__(
        self,
        size=(1920, 1080),
        error=None,
        rect=(100, 100, 800, 600),
        rect_error=None,
        screens=None,
    ):
        self._size = size
        self.error = error
        self.rect = rect
        self.rect_error = rect_error
        self.screens_data = screens
        self.grabbed = 0
        self.region_grabs = []
        self.saved = []

    def size(self):
        return self._size

    def grab(self, all_screens=False):
        if self.error is not None:
            raise self.error

        self.grabbed += 1

        return FakeImage(self._size)

    def grab_region(self, rect):
        if self.error is not None:
            raise self.error

        self.region_grabs.append(tuple(rect))

        return FakeImage((rect[2], rect[3]))

    def save(self, image, path):
        Path(path).write_bytes(b"fake-png")
        self.saved.append(Path(path))

    def active_window_rect(self):
        if self.rect_error is not None:
            raise self.rect_error

        return self.rect

    def screens(self):
        if self.screens_data is None:
            return [(0, 0, self._size[0], self._size[1])]

        return self.screens_data


class FakeReader:
    def __init__(self, text=SCREEN_TEXT, error=None):
        self.text = text
        self.error = error
        self.paths = []

    def read(self, path):
        self.paths.append(Path(path))

        if self.error is not None:
            raise self.error

        return self.text


class FakeLLM:
    def __init__(self, reply="The screen shows a missing module error."):
        self.reply = reply
        self.calls = []
        self.chat_calls = []

    def generate(self, messages, temperature=None):
        self.calls.append([dict(message) for message in messages])

        return self.reply

    def chat(self, messages, temperature=None, tools=None):
        self.chat_calls.append([dict(message) for message in messages])

        return {"role": "assistant", "content": self.reply}


def make_screen_tools(
    granted=("screen",),
    size=(1920, 1080),
    error=None,
    rect_error=None,
    text=SCREEN_TEXT,
    ocr_error=None,
):
    directory = Path(tempfile.mkdtemp(prefix="jarvis-screen-tools-"))
    backend = FakeScreenBackend(
        size=size, error=error, rect_error=rect_error
    )
    screen = ScreenCapture(backend=backend, directory=directory)
    reader = FakeReader(text=text, error=ocr_error)
    ocr = OcrEngine(reader=reader)

    registry = build_screen_registry(
        ToolRegistry(), screen=screen, ocr=ocr
    )

    audit = ToolAuditLog(limit=50)
    executor = ToolExecutor(
        registry,
        policy=PermissionPolicy(granted=frozenset(granted)),
        audit=audit,
    )

    return {
        "directory": directory,
        "backend": backend,
        "reader": reader,
        "screen": screen,
        "ocr": ocr,
        "registry": registry,
        "audit": audit,
        "executor": executor,
    }


def cleanup(directory):
    for item in Path(directory).glob("*"):
        try:
            item.unlink()
        except OSError:
            pass

    try:
        Path(directory).rmdir()
    except OSError:
        pass


class ScreenToolTests(unittest.TestCase):

    def setUp(self):
        self.tools = make_screen_tools()

    def tearDown(self):
        cleanup(self.tools["directory"])

    # ------------------------------------------------------------------
    # registration
    # ------------------------------------------------------------------

    def test_all_tools_registered(self):
        self.assertEqual(set(self.tools["registry"].names()), set(TOOL_NAMES))
        self.assertEqual(len(self.tools["registry"]), 8)

    def test_categories_and_permissions(self):
        registry = self.tools["registry"]

        for tool in registry.tools():
            self.assertEqual(tool.category, "screen")
            self.assertEqual(tool.permissions, ("screen",))

    def test_capture_tools_ask_for_permission_first(self):
        for name in ("capture_screen", "extract_screen_text",
                     "capture_active_window"):
            tool = self.tools["registry"].get(name)

            self.assertTrue(tool.destructive, name)
            self.assertTrue(callable(tool.confirm_if), name)
            self.assertEqual(tool.confirm_message, CONSENT_MESSAGE, name)

    def test_information_tool_does_not_ask(self):
        tool = self.tools["registry"].get("get_screen_information")

        self.assertFalse(tool.destructive)

    def test_image_schema(self):
        schema = self.tools["registry"].get(
            "extract_text_from_image"
        ).schema()

        self.assertEqual(schema["required"], ["image"])
        self.assertEqual(schema["properties"]["image"]["type"], "string")

    def test_openai_tool_list(self):
        self.assertEqual(
            len(self.tools["registry"].openai_tools()), 8
        )

    # ------------------------------------------------------------------
    # capture
    # ------------------------------------------------------------------

    def test_capture_screen_success(self):
        result = self.tools["executor"].execute(
            "capture_screen", {}, confirmed=True
        )

        self.assertTrue(result.ok)
        self.assertIn("1920 by 1080 pixels", result.message)
        self.assertFalse(result.data["kept"])
        self.assertEqual(self.tools["backend"].grabbed, 1)

    def test_capture_screen_deletes_the_picture(self):
        self.tools["executor"].execute(
            "capture_screen", {}, confirmed=True
        )

        left = list(Path(self.tools["directory"]).glob("jarvis-screen-*"))
        self.assertEqual(left, [])

    def test_capture_failure_is_safe(self):
        tools = make_screen_tools(error=OSError("screen is locked"))

        try:
            result = tools["executor"].execute(
                "capture_screen", {}, confirmed=True
            )

            self.assertFalse(result.ok)
            self.assertIn("could not capture the screen", result.message)
            self.assertNotIn("screen is locked", result.message)
            self.assertNotIn("Traceback", result.message)
        finally:
            cleanup(tools["directory"])

    def test_capture_active_window(self):
        result = self.tools["executor"].execute(
            "capture_active_window", {}, confirmed=True
        )

        self.assertTrue(result.ok)
        self.assertIn("800 by 600 pixels", result.message)
        self.assertEqual(
            self.tools["backend"].region_grabs, [(100, 100, 800, 600)]
        )

    def test_active_window_failure(self):
        tools = make_screen_tools(
            rect_error=ControlError("I cannot see an active window.")
        )

        try:
            result = tools["executor"].execute(
                "capture_active_window", {}, confirmed=True
            )

            self.assertFalse(result.ok)
            self.assertIn("active window", result.message)
        finally:
            cleanup(tools["directory"])

    def test_capture_active_window_deletes_the_picture(self):
        self.tools["executor"].execute(
            "capture_active_window", {}, confirmed=True
        )

        self.assertEqual(
            list(Path(self.tools["directory"]).glob("jarvis-screen-*")), []
        )

    def test_screen_information(self):
        result = self.tools["executor"].execute(
            "get_screen_information", {}
        )

        self.assertTrue(result.ok)
        self.assertIn("1920 by 1080", result.message)
        self.assertEqual(result.data["screens"], [(0, 0, 1920, 1080)])
        self.assertEqual(self.tools["backend"].grabbed, 0)

    def test_screen_information_with_two_displays(self):
        tools = make_screen_tools()
        tools["backend"].screens_data = [
            (0, 0, 1920, 1080),
            (1920, 0, 1280, 1024),
        ]

        try:
            result = tools["executor"].execute(
                "get_screen_information", {}
            )

            self.assertIn("2 displays", result.message)
        finally:
            cleanup(tools["directory"])

    # ------------------------------------------------------------------
    # OCR
    # ------------------------------------------------------------------

    def test_extract_screen_text(self):
        result = self.tools["executor"].execute(
            "extract_screen_text", {}, confirmed=True
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.data["text"], SCREEN_TEXT)
        self.assertGreater(result.data["characters"], 0)
        self.assertGreaterEqual(result.data["lines"], 1)
        self.assertGreater(result.data["words"], 1)

    def test_text_is_not_in_the_message_or_log(self):
        result = self.tools["executor"].execute(
            "extract_screen_text", {}, confirmed=True
        )
        record = self.tools["audit"].last()

        self.assertNotIn("ModuleNotFoundError", result.message)
        self.assertNotIn("ModuleNotFoundError", record.message)
        self.assertNotIn("ModuleNotFoundError", str(record.arguments))

    def test_extract_deletes_the_picture(self):
        self.tools["executor"].execute(
            "extract_screen_text", {}, confirmed=True
        )

        self.assertEqual(
            list(Path(self.tools["directory"]).glob("jarvis-screen-*")), []
        )
        self.assertEqual(len(self.tools["reader"].paths), 1)

    def test_empty_screen_text(self):
        tools = make_screen_tools(text="   \n  ")

        try:
            result = tools["executor"].execute(
                "extract_screen_text", {}, confirmed=True
            )

            self.assertFalse(result.ok)
            self.assertIn("did not find readable text", result.message)
        finally:
            cleanup(tools["directory"])

    def test_ocr_unavailable(self):
        tools = make_screen_tools(
            ocr_error=OcrUnavailable("no tesseract")
        )

        try:
            result = tools["executor"].execute(
                "extract_screen_text", {}, confirmed=True
            )

            self.assertFalse(result.ok)
            self.assertIn("Tesseract", result.message)
        finally:
            cleanup(tools["directory"])

    def test_extract_text_from_image(self):
        path = Path(self.tools["directory"]) / "shot.png"
        path.write_bytes(b"fake-png")

        result = self.tools["executor"].execute(
            "extract_text_from_image", {"image": str(path)}
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.data["text"], SCREEN_TEXT)
        self.assertEqual(result.data["file"], "shot.png")
        self.assertTrue(path.exists())

    def test_missing_image(self):
        result = self.tools["executor"].execute(
            "extract_text_from_image",
            {"image": str(Path(self.tools["directory"]) / "none.png")},
        )

        self.assertFalse(result.ok)
        self.assertIn("does not exist", result.message)

    def test_wrong_image_type(self):
        path = Path(self.tools["directory"]) / "notes.txt"
        path.write_bytes(b"text")

        result = self.tools["executor"].execute(
            "extract_text_from_image", {"image": str(path)}
        )

        self.assertFalse(result.ok)
        self.assertIn("PNG", result.message)

    def test_image_too_large(self):
        path = Path(self.tools["directory"]) / "big.png"
        path.write_bytes(b"x" * 100)

        with patch.object(Settings, "SCREEN_MAX_IMAGE_BYTES", 10):
            result = self.tools["executor"].execute(
                "extract_text_from_image", {"image": str(path)}
            )

        self.assertFalse(result.ok)
        self.assertIn("too large", result.message)

    def test_directory_is_not_an_image(self):
        result = self.tools["executor"].execute(
            "extract_text_from_image",
            {"image": str(self.tools["directory"])},
        )

        self.assertFalse(result.ok)

    def test_empty_image_path(self):
        result = self.tools["executor"].execute(
            "extract_text_from_image", {"image": "   "}
        )

        self.assertFalse(result.ok)

    # ------------------------------------------------------------------
    # permissions and consent
    # ------------------------------------------------------------------

    def test_permission_denied(self):
        tools = make_screen_tools(granted=("read_only",))

        try:
            result = tools["executor"].execute(
                "extract_screen_text", {}, confirmed=True
            )

            self.assertEqual(result.code, "permission_denied")
            self.assertEqual(tools["backend"].grabbed, 0)
        finally:
            cleanup(tools["directory"])

    def test_first_capture_asks_for_permission(self):
        result = self.tools["executor"].execute("extract_screen_text", {})

        self.assertEqual(result.status, "confirmation_required")
        self.assertIn("confirm", result.message.lower())
        self.assertEqual(self.tools["backend"].grabbed, 0)

    def test_confirm_runs_and_is_remembered(self):
        first = self.tools["executor"].execute("extract_screen_text", {})
        self.assertEqual(first.status, "confirmation_required")

        second = self.tools["executor"].execute(
            "extract_screen_text", {}, confirmed=True
        )
        self.assertTrue(second.ok)

        third = self.tools["executor"].execute("capture_screen", {})
        self.assertTrue(third.ok)
        self.assertEqual(self.tools["backend"].grabbed, 2)

    def test_permission_can_be_turned_off(self):
        with patch.object(Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", False):
            result = self.tools["executor"].execute(
                "extract_screen_text", {}
            )

        self.assertTrue(result.ok)
        self.assertEqual(self.tools["backend"].grabbed, 1)

    def test_information_call_does_not_need_consent(self):
        result = self.tools["executor"].execute(
            "get_screen_information", {}
        )

        self.assertTrue(result.ok)


# ----------------------------------------------------------------------
# assistant, text and voice
# ----------------------------------------------------------------------


def make_jarvis(
    text=SCREEN_TEXT,
    granted=("screen",),
    enabled=True,
):
    directory = Path(tempfile.mkdtemp(prefix="jarvis-screen-jarvis-"))
    backend = FakeScreenBackend()
    screen = ScreenCapture(backend=backend, directory=directory)
    reader = FakeReader(text=text)
    ocr = OcrEngine(reader=reader)

    registry = ToolRegistry()

    if enabled:
        build_screen_registry(registry, screen=screen, ocr=ocr)

    llm = FakeLLM()
    audit = ToolAuditLog(limit=50)
    executor = ToolExecutor(
        registry,
        policy=PermissionPolicy(granted=frozenset(granted)),
        audit=audit,
    )
    pipeline = ToolPipeline(
        llm=llm, registry=registry, executor=executor, audit=audit
    )

    control = ControlController(
        llm=llm,
        mouse=MouseControl(),
        keyboard=KeyboardControl(),
        screen=screen,
        ocr=ocr,
        executor=executor,
    )

    jarvis = JARVIS(
        files=None,
        clipboard=None,
        windows=None,
        system=None,
        web=None,
        weather=None,
        news=None,
        monitoring=None,
        tasks=None,
        launch=None,
        projects=None,
        code=None,
        modifications=None,
        workflows=None,
        history=None,
        control=control,
        tools=pipeline,
    )
    jarvis.llm = llm

    return {
        "jarvis": jarvis,
        "control": control,
        "backend": backend,
        "reader": reader,
        "audit": audit,
        "llm": llm,
        "directory": directory,
    }


class AssistantScreenTests(unittest.TestCase):

    def tearDown(self):
        if hasattr(self, "tools"):
            cleanup(self.tools["directory"])

    def test_screen_question_asks_once_then_explains(self):
        self.tools = make_jarvis()
        jarvis = self.tools["jarvis"]

        question = jarvis.ask("what is on my screen")

        self.assertIn("confirm", question.lower())
        self.assertEqual(self.tools["backend"].grabbed, 0)

        reply = jarvis.ask("confirm")

        self.assertEqual(reply, self.tools["llm"].reply)
        self.assertEqual(self.tools["backend"].grabbed, 1)
        self.assertEqual(self.tools["audit"].last().tool, "extract_screen_text")

        prompt = self.tools["llm"].calls[-1][-1]["content"]
        self.assertIn("ModuleNotFoundError", prompt)

    def test_typed_screen_question(self):
        self.tools = make_jarvis()
        chat = TextChat(assistant=self.tools["jarvis"])

        chat.send("what is on my screen")
        reply = chat.send("confirm")

        self.assertEqual(reply, self.tools["llm"].reply)

    def test_file_is_deleted_after_the_answer(self):
        self.tools = make_jarvis()
        jarvis = self.tools["jarvis"]

        jarvis.ask("what is on my screen")
        jarvis.ask("confirm")

        self.assertEqual(
            list(Path(self.tools["directory"]).glob("jarvis-screen-*")), []
        )

    def test_other_answer_cancels_the_capture(self):
        self.tools = make_jarvis()
        jarvis = self.tools["jarvis"]

        jarvis.ask("what is on my screen")
        reply = jarvis.ask("no")

        self.assertIn("cancelled", reply)
        self.assertEqual(self.tools["backend"].grabbed, 0)

    def test_permission_denied_through_the_assistant(self):
        self.tools = make_jarvis(granted=("read_only",))
        jarvis = self.tools["jarvis"]

        reply = jarvis.ask("what is on my screen")

        self.assertIn("permission", reply.lower())
        self.assertEqual(self.tools["backend"].grabbed, 0)
        self.assertEqual(self.tools["llm"].calls, [])

    def test_screen_access_off_answers_clearly(self):
        self.tools = make_jarvis(enabled=False)
        jarvis = self.tools["jarvis"]

        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", False):
            reply = jarvis.ask("what is on my screen")

        self.assertIn("turned off", reply)
        self.assertEqual(self.tools["backend"].grabbed, 0)

    def test_no_screen_tools_when_off(self):
        with patch.object(Settings, "SCREEN_CAPTURE_ENABLED", False):
            jarvis = JARVIS()

        names = jarvis.tool_system.registry.names()

        self.assertNotIn("extract_screen_text", names)
        self.assertNotIn("capture_screen", names)

    def test_screen_tools_when_on(self):
        jarvis = JARVIS()

        self.assertIn("extract_screen_text", jarvis.tool_system.registry.names())
        self.assertIn("get_screen_information", jarvis.tool_system.registry.names())

    def test_voice_module_is_unchanged(self):
        self.assertIs(voice_assistant.JARVIS, JARVIS)

    def test_normal_answer_is_unchanged(self):
        self.tools = make_jarvis()
        jarvis = self.tools["jarvis"]

        reply = jarvis.ask("What is a good name for a project?")

        self.assertEqual(reply, self.tools["llm"].reply)
        self.assertEqual(self.tools["backend"].grabbed, 0)


if __name__ == "__main__":
    unittest.main()

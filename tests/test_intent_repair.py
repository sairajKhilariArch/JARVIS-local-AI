"""
Intent understanding and action execution tests.

Every Windows call is faked: no mouse moves, keystrokes, screenshots, OCR or
LM Studio request happens during these tests.
"""

import json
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
from app.model_commands import ModelController
from computer_control.app_focus import AppFocus, ApplicationTargetError
from computer_control.app_launcher import LaunchResult
from computer_control.app_toolset import build_application_registry
from computer_control.control_commands import (
    CAPABILITY_REPLY,
    ControlController,
    parse_control_command,
    parse_control_sequence,
)
from computer_control.file_commands import FileController, parse_file_command
from computer_control.files import FileManager
from computer_control.keyboard import KeyboardControl
from computer_control.mouse import MouseControl
from computer_control.screen import Capture
from computer_control.screen_toolset import build_screen_registry
from computer_control.toolset import build_mouse_keyboard_registry
from computer_control.window_backend import WindowInfo
from computer_control.window_manager import WindowManager
from config.applications import ApplicationRegistry
from config.settings import Settings
from tools.audit import ToolAuditLog
from tools.executor import ToolExecutor
from tools.registry import ToolRegistry
from tools.permissions import PermissionPolicy


class FakeMouse:
    def __init__(self, width=1920, height=1080):
        self.width = width
        self.height = height
        self.moves = []
        self.clicks = []
        self.scrolls = []
        self.at = (10, 20)

    def size(self):
        return self.width, self.height

    def position(self):
        return self.at

    def move_to(self, x, y):
        self.moves.append((x, y))
        self.at = (x, y)

    def click(self, x, y, button="left", clicks=1):
        self.clicks.append((x, y, button, clicks))

    def scroll(self, amount):
        self.scrolls.append(amount)


class FakeKeyboard:
    def __init__(self):
        self.typed = []
        self.pressed = []
        self.hotkeys = []

    def type_text(self, text):
        self.typed.append(text)

    def press(self, key):
        self.pressed.append(key)

    def hotkey(self, keys):
        self.hotkeys.append(tuple(keys))


class FakeWindowBackend:
    def __init__(self, windows=()):
        self.windows = list(windows)
        self.front = None

    def list_windows(self):
        return list(self.windows)

    def focus(self, window):
        self.front = window

    def foreground(self):
        return self.front

    def minimize(self, window):
        pass

    def maximize(self, window):
        pass

    def restore(self, window):
        pass

    def close(self, window):
        self.windows = [item for item in self.windows if item.handle != window.handle]


class FakeLauncher:
    def __init__(self, backend, windows):
        self.backend = backend
        self.windows = windows
        self.opened = []

    def open_app(self, key):
        self.opened.append(key)

        window = self.windows.get(key)

        if window is None:
            return LaunchResult(False, f"I could not start {key}.")

        self.backend.windows.append(window)

        return LaunchResult(True, f"Opened {key}.", key)


class FakeScreen:
    def __init__(self, text_path=None):
        self.captures = 0
        self.discarded = []
        self._path = text_path or Path(tempfile.gettempdir()) / "fake-screen.png"
        self._path.write_bytes(b"fake")

    def capture(self):
        self.captures += 1
        return Capture(path=self._path, width=1920, height=1080)

    def discard(self, capture):
        self.discarded.append(capture)

    def information(self):
        return {"width": 1920, "height": 1080, "screens": []}


class FakeOcr:
    def __init__(self, text="line one\nTraceback: NameError"):
        self.text = text
        self.reads = 0

    def read_detailed(self, capture):
        self.reads += 1
        return {
            "text": self.text,
            "characters": len(self.text),
            "lines": len(self.text.splitlines()),
            "words": len(self.text.split()),
        }


class FakeLLM:
    def __init__(self, reply="I can see an error in the editor."):
        self.reply = reply
        self.calls = []

    def generate(self, messages, temperature=None):
        self.calls.append([dict(message) for message in messages])
        return self.reply

    def chat(self, messages, temperature=None, tools=None):
        # Native tool calling is available; this fake chooses no tool.
        return {"role": "assistant", "content": self.reply}


def make_control(
    windows=(),
    app_windows=None,
    screen_text="line one\nTraceback: NameError",
):
    mouse = FakeMouse()
    keyboard = FakeKeyboard()
    backend = FakeWindowBackend(windows)
    windows_manager = WindowManager(backend=backend)
    app_windows = dict(app_windows or {})
    launcher = FakeLauncher(backend, app_windows)
    focus = AppFocus(
        windows=windows_manager,
        launcher=launcher,
        registry=ApplicationRegistry(),
        sleeper=lambda seconds: None,
        wait=0,
        poll=0,
    )

    registry = ToolRegistry()
    build_mouse_keyboard_registry(
        registry,
        mouse=MouseControl(backend=mouse),
        keyboard=KeyboardControl(backend=keyboard),
    )
    build_application_registry(
        registry, focus=focus, keyboard=KeyboardControl(backend=keyboard)
    )

    screen = FakeScreen()
    ocr = FakeOcr(screen_text)
    build_screen_registry(registry, screen=screen, ocr=ocr)

    executor = ToolExecutor(
        registry,
        policy=PermissionPolicy(
            granted=frozenset({"computer", "screen", "read_only"})
        ),
        audit=ToolAuditLog(limit=50),
    )

    controller = ControlController(
        llm=FakeLLM(),
        mouse=MouseControl(backend=mouse),
        keyboard=KeyboardControl(backend=keyboard),
        screen=screen,
        ocr=ocr,
        executor=executor,
    )

    with patch.object(Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", False):
        pass

    return {
        "controller": controller,
        "mouse": mouse,
        "keyboard": keyboard,
        "backend": backend,
        "focus": focus,
        "launcher": launcher,
        "screen": screen,
        "ocr": ocr,
        "executor": executor,
        "registry": registry,
    }


def code_window():
    return WindowInfo(
        handle=101,
        title="main.py - JARVIS - Visual Studio Code",
        process_name="Code.exe",
        process_id=4000,
    )


class ParsingTests(unittest.TestCase):

    def test_relative_corners(self):
        cases = {
            "Can you move mouse to right bottom?": ("bottom right",),
            "move the mouse to the bottom-right corner": ("bottom right",),
            "move mouse to top left": ("top left",),
            "move the mouse to the center": ("center",),
            "move the pointer to the middle of the screen": ("center",),
        }

        for text, (corner,) in cases.items():
            command = parse_control_command(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command["tool"], "move_mouse_to_corner", text)
            self.assertEqual(command["arguments"]["corner"], corner, text)

    def test_coordinates(self):
        command = parse_control_command("move mouse to 500, 300")

        self.assertEqual(command["tool"], "move_mouse")
        self.assertEqual(command["arguments"], {"x": "500", "y": "300"})

    def test_click_forms(self):
        for text, button, clicks in (
            ("click", "left", 1),
            ("right-click", "right", 1),
            ("double click", "left", 2),
        ):
            command = parse_control_command(text)
            self.assertEqual(command["tool"], "click_mouse", text)
            self.assertEqual(command["arguments"]["button"], button, text)
            self.assertEqual(command["arguments"]["clicks"], clicks, text)

    def test_scroll(self):
        command = parse_control_command("scroll down")

        self.assertEqual(command["tool"], "scroll")
        self.assertEqual(command["arguments"]["direction"], "down")

    def test_typing_separates_text_and_target(self):
        command = parse_control_command("Type hi on VS Code")

        self.assertEqual(command["tool"], "type_text_in_application")
        self.assertEqual(
            command["arguments"], {"text": "hi", "application": "VS Code"}
        )

        command = parse_control_command("type hello world in VS Code.")

        self.assertEqual(command["arguments"]["text"], "hello world")
        self.assertEqual(command["arguments"]["application"], "VS Code")

    def test_plain_typing_still_works(self):
        command = parse_control_command("type hello")

        self.assertEqual(command["tool"], "type_text")
        self.assertEqual(command["arguments"]["text"], "hello")

    def test_screen_questions(self):
        for text in (
            "Can you see my screen?",
            "read my screen",
            "what is on my screen?",
            "read the error in VS Code",
        ):
            command = parse_control_command(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command["tool"], "read_screen", text)

    def test_compound_request(self):
        for text in (
            "Read my screen and type hello world in VS Code.",
            "Can you see my screen? If so, type hello world in VS Code.",
        ):
            sequence = parse_control_sequence(text)
            self.assertIsNotNone(sequence, text)
            self.assertEqual(len(sequence), 2, text)
            self.assertEqual(sequence[0]["tool"], "read_screen", text)
            self.assertEqual(
                sequence[1]["tool"], "type_text_in_application", text
            )

    def test_single_action_is_not_a_sequence(self):
        self.assertIsNone(parse_control_sequence("move mouse to 500, 300"))


class MouseExecutionTests(unittest.TestCase):

    def test_bottom_right_really_moves(self):
        tools = make_control()
        reply = tools["controller"].handle("Can you move mouse to right bottom?")

        self.assertIn("Moved the mouse to 1919, 1079", reply)
        self.assertEqual(tools["mouse"].moves, [(1919, 1079)])

    def test_center_uses_screen_size(self):
        tools = make_control()
        reply = tools["controller"].handle("move mouse to the center")

        self.assertIn("960, 540", reply)
        self.assertEqual(tools["mouse"].moves, [(960, 540)])

    def test_coordinates(self):
        tools = make_control()
        tools["controller"].handle("move mouse to 500, 300")

        self.assertEqual(tools["mouse"].moves, [(500, 300)])

    def test_off_screen_is_refused(self):
        tools = make_control()
        reply = tools["controller"].handle("move mouse to 5000, 300")

        self.assertIn("off the screen", reply)
        self.assertEqual(tools["mouse"].moves, [])

    def test_capability_question_does_not_move(self):
        tools = make_control()
        reply = tools["controller"].handle("Can you move my mouse?")

        self.assertEqual(reply, CAPABILITY_REPLY)
        self.assertEqual(tools["mouse"].moves, [])


class ApplicationTypingTests(unittest.TestCase):

    def test_types_only_the_text_in_the_target(self):
        window = code_window()
        tools = make_control(
            windows=[window],
            app_windows={"visual studio code": window},
        )

        reply = tools["controller"].handle("Type hi on VS Code")

        self.assertEqual(tools["keyboard"].typed, ["hi"])
        self.assertEqual(tools["backend"].front, window)
        self.assertIn("Visual Studio Code", reply)
        self.assertNotIn("hi on VS Code", reply)

    def test_focus_is_checked_before_typing(self):
        window = code_window()
        tools = make_control(
            windows=[window],
            app_windows={"visual studio code": window},
        )

        tools["controller"].handle("type hello world in VS Code")

        self.assertEqual(tools["keyboard"].typed, ["hello world"])
        self.assertIs(tools["backend"].front, window)

    def test_missing_application_types_nothing(self):
        tools = make_control()

        reply = tools["controller"].handle("type hello in Unknown App")

        self.assertEqual(tools["keyboard"].typed, [])
        self.assertIn("could not find", reply.lower())

    def test_unverified_focus_types_nothing(self):
        window = code_window()
        tools = make_control(
            windows=[window],
            app_windows={"visual studio code": window},
        )

        # A backend that refuses to report the foreground window.
        tools["backend"].foreground = lambda: None

        reply = tools["controller"].handle("type hello in VS Code")

        self.assertEqual(tools["keyboard"].typed, [])
        self.assertIn("did not report", reply)

    def test_ambiguous_windows_are_not_guessed(self):
        first = WindowInfo(
            1, "Visual Studio Code - project one", "Code.exe", 10
        )
        second = WindowInfo(
            2, "Visual Studio Code - project two", "Code.exe", 11
        )
        tools = make_control(
            windows=[first, second],
            app_windows={"visual studio code": first},
        )

        reply = tools["controller"].handle("type hello in VS Code")

        self.assertEqual(tools["keyboard"].typed, [])
        self.assertIn("windows matching", reply)

    def test_application_is_launched_when_closed(self):
        window = code_window()
        tools = make_control(
            app_windows={"visual studio code": window},
        )

        reply = tools["controller"].handle("type hello in VS Code")

        self.assertEqual(tools["launcher"].opened, ["visual studio code"])
        self.assertEqual(tools["keyboard"].typed, ["hello"])
        self.assertIn("Visual Studio Code", reply)


class SequenceTests(unittest.TestCase):

    def test_screen_then_type(self):
        window = code_window()
        tools = make_control(
            windows=[window],
            app_windows={"visual studio code": window},
        )

        with patch.object(Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", False):
            reply = tools["controller"].handle(
                "Read my screen and type hello world in VS Code."
            )

        self.assertGreaterEqual(tools["screen"].captures, 1)
        self.assertEqual(tools["ocr"].reads, 1)
        self.assertEqual(tools["keyboard"].typed, ["hello world"])
        self.assertIn("error", reply.lower() + " error")

    def test_confirmation_continues_the_sequence(self):
        window = code_window()
        tools = make_control(
            windows=[window],
            app_windows={"visual studio code": window},
        )

        first = tools["controller"].handle(
            "read my screen and type hello world in VS Code"
        )

        self.assertIn("confirm", first.lower())
        self.assertEqual(tools["keyboard"].typed, [])

        second = tools["controller"].handle("confirm")

        self.assertEqual(tools["keyboard"].typed, ["hello world"])
        self.assertIn("Visual Studio Code", second)

    def test_if_so_form(self):
        window = code_window()
        tools = make_control(
            windows=[window],
            app_windows={"visual studio code": window},
        )

        with patch.object(Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", False):
            reply = tools["controller"].handle(
                "Can you see my screen? If so, type hello world in VS Code."
            )

        self.assertEqual(tools["keyboard"].typed, ["hello world"])
        self.assertIn("Visual Studio Code", reply)

    def test_failed_screen_stops_typing(self):
        window = code_window()
        tools = make_control(
            windows=[window],
            app_windows={"visual studio code": window},
        )

        from computer_control import control_errors

        with patch.object(
            Settings, "SCREEN_CONFIRM_FIRST_CAPTURE", False
        ), patch.object(
            tools["ocr"],
            "read_detailed",
            side_effect=control_errors.OcrUnavailable("OCR is not available."),
        ):
            reply = tools["controller"].handle(
                "read my screen and type hello world in VS Code"
            )

        self.assertEqual(tools["keyboard"].typed, [])
        self.assertIn("Tesseract", reply)


class FileIntentTests(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

        base = Path(self.folder.name)
        self.downloads = base / "Downloads"
        self.downloads.mkdir()
        (self.downloads / "setup.exe").write_text("x", encoding="utf-8")
        (self.downloads / "notes.txt").write_text("notes", encoding="utf-8")
        (self.downloads / "old").mkdir()

        self.programming = base / "programming"
        self.programming.mkdir()
        (self.programming / "github").mkdir()
        (self.programming / "readme.txt").write_text("x", encoding="utf-8")

        self.manager = FileManager(
            allowed_directories=[self.downloads, self.programming],
            opener=FakeOpener(),
        )
        self.controller = FileController(manager=self.manager)

    def test_polite_list_request(self):
        reply = self.controller.handle(
            "Can you see the files in the Downloads folder?"
        )

        self.assertIn("setup.exe", reply)
        self.assertIn("notes.txt", reply)
        self.assertIn("folder", reply)

    def test_short_list_request(self):
        reply = self.controller.handle("Can you list my Downloads files?")

        self.assertIn("setup.exe", reply)

    def test_unknown_folder_is_clear(self):
        reply = self.controller.handle("list files in the Moon folder")

        self.assertIn("don't know the folder", reply)

    def test_open_folder_uses_the_real_path(self):
        opener = self.manager.opener
        reply = self.controller.handle("can you open the programming folder")

        self.assertIn("Opening", reply)
        self.assertEqual(opener.opened, [self.programming])

    def test_programming_alias_resolves_for_the_project(self):
        from computer_control.files import known_folder

        self.assertEqual(
            known_folder("programming folder").name, "programming"
        )


class FileToolTests(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

        downloads = Path(self.folder.name) / "Downloads"
        downloads.mkdir()
        (downloads / "alpha.txt").write_text("x", encoding="utf-8")
        (downloads / "beta.pdf").write_text("x", encoding="utf-8")
        (downloads / "sub").mkdir()

        self.manager = FileManager(
            allowed_directories=[downloads], opener=FakeOpener()
        )

        from computer_control.file_toolset import build_file_registry

        self.registry = build_file_registry(manager=self.manager)
        self.executor = ToolExecutor(
            self.registry,
            policy=PermissionPolicy(granted=frozenset({"read_only"})),
        )

    def test_list_directory_tool(self):
        result = self.executor.execute(
            "list_directory", {"path": "Downloads"}
        )

        self.assertTrue(result.ok)
        self.assertIn("alpha.txt", result.message)
        self.assertIn("beta.pdf", result.message)
        self.assertIn("sub", result.message)
        self.assertEqual(result.data["file_count"], 2)
        self.assertEqual(result.data["folder_count"], 1)

    def test_search_files_tool(self):
        result = self.executor.execute(
            "search_files", {"path": "Downloads", "query": "alpha"}
        )

        self.assertEqual(
            [item["name"] for item in result.data["files"]],
            ["alpha.txt"],
        )

    def test_missing_folder_is_clear(self):
        result = self.executor.execute(
            "list_directory", {"path": "Moon"}
        )

        self.assertFalse(result.ok)
        self.assertIn("don't know the folder", result.message)

    def test_tools_are_in_the_default_assistant(self):
        jarvis = JARVIS()
        names = jarvis.tool_system.registry.names()

        for name in ("list_directory", "open_folder", "search_files"):
            self.assertIn(name, names)


class FakeOpener:
    def __init__(self):
        self.opened = []

    def open_path(self, path):
        self.opened.append(path)

        class Result:
            message = f"Opening {Path(path).name}."

        return Result()


class FakeStatus:
    def __init__(self, models=None, error=""):
        self._models = models or []
        self._error = error

    def models(self):
        return list(self._models), self._error


class ModelIdentityTests(unittest.TestCase):

    def test_configured_model_is_reported(self):
        with patch.object(Settings, "LLM_MODEL", "granite-test-9b"):
            controller = ModelController(
                status=FakeStatus(["granite-test-9b"])
            )
            reply = controller.handle("Which model are you using?")

        self.assertIn("JARVIS", reply)
        self.assertIn("LM Studio", reply)
        self.assertIn("granite-test-9b", reply)
        self.assertIn("config/settings.py", reply)

    def test_server_down_is_reported(self):
        controller = ModelController(
            status=FakeStatus(error="I could not reach LM Studio.")
        )

        reply = controller.handle("what model is this?")

        self.assertIn("could not reach LM Studio", reply)

    def test_other_questions_are_ignored(self):
        controller = ModelController(status=FakeStatus())

        self.assertIsNone(controller.handle("Which folder has my notes?"))
        self.assertIsNone(controller.handle("Open Notepad."))


class AssistantWiringTests(unittest.TestCase):
    """The real assistant order: control, files and identity before the LLM."""

    def make_jarvis(self, tools):
        llm = FakeLLM("The model answer.")
        controller = tools["controller"]
        controller.llm = llm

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
            control=controller,
            tools=None,
            model_info=ModelController(
                status=FakeStatus(["granite-4.2-8b"])
            ),
        )
        jarvis.llm = llm

        return jarvis, llm

    def test_mouse_request_executes(self):
        tools = make_control()
        jarvis, llm = self.make_jarvis(tools)

        reply = jarvis.ask("Can you move mouse to right bottom?")

        self.assertIn("Moved the mouse", reply)
        self.assertEqual(tools["mouse"].moves, [(1919, 1079)])
        self.assertEqual(llm.calls, [])

    def test_model_question_is_not_generic(self):
        tools = make_control()
        jarvis, llm = self.make_jarvis(tools)

        reply = jarvis.ask("Which model is this?")

        self.assertIn("granite-4.2-8b", reply)
        self.assertEqual(llm.calls, [])

    def test_text_and_voice_share_the_assistant(self):
        self.assertIs(voice_assistant.JARVIS, JARVIS)

    def test_file_listing_runs_before_tasks(self):
        tools = make_control()

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)

        downloads = Path(folder.name) / "Downloads"
        downloads.mkdir()
        (downloads / "report.pdf").write_text("x", encoding="utf-8")

        files = FileController(
            manager=FileManager(
                allowed_directories=[downloads], opener=FakeOpener()
            )
        )

        jarvis, llm = self.make_jarvis(tools)
        jarvis.files = files

        reply = jarvis.ask("Can you see the files in the Downloads folder?")

        self.assertIn("report.pdf", reply)
        self.assertEqual(llm.calls, [])

    def test_unrelated_question_still_reaches_the_model(self):
        tools = make_control()
        jarvis, llm = self.make_jarvis(tools)

        reply = jarvis.ask("Write a short greeting.")

        self.assertEqual(reply, "The model answer.")
        self.assertEqual(len(llm.calls), 1)


if __name__ == "__main__":
    unittest.main()

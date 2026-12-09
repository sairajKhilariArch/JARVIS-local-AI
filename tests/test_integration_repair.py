"""
Integration tests for the repaired request path.

No real window, mouse, keyboard or model is used except where the test says
so. The active-file test uses a fake window and a temporary project.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS
from computer_control.app_toolset import build_application_registry
from computer_control.control_commands import parse_control_sequence
from computer_control.window_commands import WindowController
from development.active_editor import (
    ActiveEditor,
    ActiveEditorError,
    file_names_in_title,
)
from development.modification_commands import ModificationController
from development.modifier import CodeModifier
from development.paths import ProjectPaths
from development.service import ProjectService
from tasks.controller import TaskController, UNSUPPORTED
from weather.commands import WeatherController
from weather.errors import LocationAmbiguous, WeatherError


class FakeWindow:
    def __init__(self, title, process_name="Code.exe", handle=10):
        self.title = title
        self.process_name = process_name
        self.handle = handle
        self.process_id = 1
        self.minimized = False
        self.maximized = False

    def label(self):
        return f"{self.title} ({self.process_name})"


class FakeWindows:
    def __init__(self, foreground=None, windows=None):
        self._foreground = foreground
        self._windows = windows or []

    def foreground(self):
        return self._foreground

    def list_windows(self):
        return list(self._windows)

    def find(self, query):
        for window in self._windows:
            if query.lower() in window.title.lower():
                return window

        raise RuntimeError(f"no window {query}")


class FakeWeatherService:
    max_days = 5
    default_location = ""

    def __init__(self):
        self.names = []

    def report(self, name=None, days=None):
        self.names.append(name)

        if "Maharashtra" in str(name):
            raise WeatherError("Weather for Narayangaon, Maharashtra.")

        raise LocationAmbiguous(name, [FakePlace(), FakePlace()])


class FakePlace:
    def __init__(self):
        self.name = "Narayangaon"
        self.region = "Maharashtra"
        self.country = "India"

    def label(self):
        return "Narayangaon, Maharashtra, India"


class WeatherFollowUpTests(unittest.TestCase):

    def test_short_answer_continues_the_question(self):
        service = FakeWeatherService()
        controller = WeatherController(service=service)

        first = controller.handle("What is the weather in Narayangaon?")

        self.assertIn("Which one", first)

        second = controller.handle("Maharashtra.")

        self.assertIn("Maharashtra", second)
        self.assertEqual(
            service.names, ["Narayangaon", "Narayangaon, Maharashtra"]
        )

    def test_plain_question_does_not_continue(self):
        service = FakeWeatherService()
        controller = WeatherController(service=service)

        controller.handle("What is the weather in Narayangaon?")

        self.assertIsNone(
            controller.handle("What is Python?")
        )


class SequenceTests(unittest.TestCase):

    def test_open_and_type_becomes_two_checked_steps(self):
        sequence = parse_control_sequence(
            "Open VS Code and type hello world."
        )

        self.assertIsNotNone(sequence)
        self.assertEqual(sequence[0]["tool"], "focus_application")
        self.assertEqual(
            sequence[0]["arguments"]["application"], "VS Code"
        )
        self.assertEqual(sequence[1]["tool"], "type_text_in_application")
        self.assertEqual(sequence[1]["arguments"]["text"], "hello world")
        self.assertEqual(
            sequence[1]["arguments"]["application"], "VS Code"
        )

    def test_plain_open_is_not_captured(self):
        self.assertIsNone(parse_control_sequence("open Notepad"))


class ActiveEditorTests(unittest.TestCase):

    def test_real_vs_code_title_shape(self):
        title = (
            "README.md (2175634) \u2194 README.md (c101277) (README.md) - "
            "JARVIS-local-AI - Visual Studio Code"
        )

        self.assertEqual(file_names_in_title(title), ["README.md"])

    def test_file_is_found_in_an_allowed_root(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "game.html"
            target.write_text("<html></html>", encoding="utf-8")

            editor = ActiveEditor(
                windows=FakeWindows(
                    FakeWindow("game.html - demo - Visual Studio Code")
                ),
                paths=ProjectPaths(roots=[root], default=root),
                roots=[root],
            )

            active = editor.find()

            self.assertEqual(active.path, target.resolve())
            self.assertEqual(active.relative_path, "game.html")

    def test_editor_behind_jarvis_is_still_found(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "app.py").write_text("print(1)", encoding="utf-8")

            editor = ActiveEditor(
                windows=FakeWindows(
                    FakeWindow("JARVIS", "python.exe"),
                    [
                        FakeWindow("Downloads", "explorer.exe"),
                        FakeWindow(
                            "app.py - demo - Visual Studio Code"
                        ),
                    ],
                ),
                paths=ProjectPaths(roots=[root], default=root),
                roots=[root],
            )

            self.assertEqual(editor.find().name, "app.py")

    def test_a_non_editor_window_is_refused(self):
        editor = ActiveEditor(
            windows=FakeWindows(
                FakeWindow("Downloads", "explorer.exe")
            ),
            paths=ProjectPaths(
                roots=[ROOT], default=ROOT
            ),
            roots=[ROOT],
        )

        with self.assertRaises(ActiveEditorError):
            editor.find()


class ActiveFileModificationTests(unittest.TestCase):

    def make_project(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        target = root / "game.html"
        target.write_text("<!doctype html><h1>Old</h1>", encoding="utf-8")

        class Editor:
            def find(self):
                return type("Active", (), {
                    "window_title": "game.html - demo - Visual Studio Code",
                    "process_name": "Code.exe",
                    "path": target,
                    "project_root": root,
                    "name": "game.html",
                    "relative_path": "game.html",
                })()

        return root, target, Editor()

    def make_modifier(self, root):
        answer = json.dumps({
            "proposed_code": (
                "<!doctype html><title>Snake</title>"
                "<canvas id='game'></canvas>"
            ),
            "reason": "Add the game.",
            "explanation": "A small Snake page.",
            "impact": "The page now runs Snake.",
            "risks": [],
        })

        llm = MagicMock()
        llm.generate.return_value = answer

        service = ProjectService(
            llm=llm,
            paths=ProjectPaths(roots=[root], default=root),
        )

        return CodeModifier(llm=llm, service=service)

    def test_active_file_proposal_and_apply(self):
        root, target, editor = self.make_project()
        modifier = self.make_modifier(root)
        controller = ModificationController(
            modifier=modifier, active_editor=editor
        )

        reply = controller.handle(
            "There is a file open in VS Code. Write a Snake game in it."
        )

        self.assertIn("game.html", reply)
        self.assertIn("Snake", reply)
        # Nothing is saved before the approval.
        self.assertEqual(
            target.read_text(encoding="utf-8"),
            "<!doctype html><h1>Old</h1>",
        )
        self.assertIsNotNone(controller.pending)

        saved = controller.handle("apply")

        self.assertIn("changed", saved)
        self.assertIn("game.html", saved)
        text = target.read_text(encoding="utf-8")

        self.assertIn("Snake", text)
        self.assertIn("canvas", text)
        self.assertIsNone(controller.pending)

    def test_no_editor_gives_a_clear_answer(self):
        class Missing:
            def find(self):
                raise ActiveEditorError("Open the file in VS Code first.")

        controller = ModificationController(
            modifier=MagicMock(), active_editor=Missing()
        )

        reply = controller.handle("write a snake game in it")

        self.assertIn("VS Code", reply)


class ActiveWindowTests(unittest.TestCase):

    def test_active_window_reply_uses_the_foreground_window(self):
        windows = FakeWindows(
            FakeWindow(
                "game.html - demo - Visual Studio Code", "Code.exe"
            )
        )
        controller = WindowController(windows=windows)

        reply = controller.handle("which window is active?")

        self.assertIn("Visual Studio Code", reply)
        self.assertIn("Code.exe", reply)


class GeneralQuestionTests(unittest.TestCase):

    def make_controller(self):
        class Understander:
            def understand(self, text):
                return None

        return TaskController(
            llm=MagicMock(),
            executor=MagicMock(),
            understander=Understander(),
        )

    def test_ordinary_request_falls_through_to_the_llm(self):
        self.assertIsNone(self.make_controller().handle("tell me a joke"))

    def test_unsupported_destructive_action_is_refused(self):
        reply = self.make_controller().handle(
            "please delete all my downloads"
        )

        self.assertEqual(reply, UNSUPPORTED)


class AssistantHistoryTests(unittest.TestCase):

    def test_local_reply_is_remembered_for_the_next_turn(self):
        class Info:
            def __init__(self):
                self.calls = []

            def handle(self, text):
                self.calls.append(text)

                if len(self.calls) > 1:
                    return None

                return "The model is granite-4.2-8b."

        info = Info()
        jarvis = JARVIS(model_info=info)
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "A normal answer."

        jarvis.ask("which model are you using?")

        self.assertEqual(len(jarvis.conversation), 3)

        jarvis.ask("and what is its context size?")

        sent = jarvis.llm.generate.call_args[0][0]
        contents = [message["content"] for message in sent]

        self.assertIn("which model are you using?", contents)
        self.assertIn("The model is granite-4.2-8b.", contents)

    def test_history_is_capped(self):
        jarvis = JARVIS(
            model_info=type("Info", (), {"handle": lambda self, text: "ok"})()
        )

        for index in range(60):
            jarvis.ask(f"message {index}")

        self.assertLessEqual(len(jarvis.conversation), 41)
        self.assertEqual(jarvis.conversation[0]["role"], "system")


class ApplicationRegistryTests(unittest.TestCase):

    def test_existing_tools_are_reused(self):
        from tools.registry import ToolRegistry

        registry = ToolRegistry()
        build_application_registry(registry)

        self.assertTrue(registry.has("focus_application"))
        self.assertTrue(registry.has("type_text_in_application"))


if __name__ == "__main__":
    unittest.main()

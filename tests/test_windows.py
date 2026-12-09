"""
Window-management tests.

A fake backend stands in for Windows, so the tests never list, move, resize
or close any real application window.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS
from computer_control.file_commands import FileController
from computer_control.files import FileManager
from computer_control.window_backend import (
    WindowBackend,
    WindowError,
    WindowInfo,
)
from computer_control.window_commands import (
    WindowController,
    clean_target,
    parse_window_command,
)
from computer_control.window_manager import WindowManager


CHROME = WindowInfo(1001, "GitHub - Google Chrome", "chrome.exe", 100)
NOTEPAD = WindowInfo(1002, "notes.txt - Notepad", "notepad.exe", 200)
EXPLORER = WindowInfo(1003, "Downloads", "explorer.exe", 300)


class FakeWindowBackend(WindowBackend):
    def __init__(self, windows=None):
        self.windows_data = list(windows or [])
        self.calls = []
        self.errors = {}

    def list_windows(self):
        self._raise("list")
        return list(self.windows_data)

    def focus(self, window):
        self._raise("focus")
        self.calls.append(("focus", window.handle))

    def minimize(self, window):
        self._raise("minimize")
        self.calls.append(("minimize", window.handle))

    def maximize(self, window):
        self._raise("maximize")
        self.calls.append(("maximize", window.handle))

    def restore(self, window):
        self._raise("restore")
        self.calls.append(("restore", window.handle))

    def close(self, window):
        self._raise("close")
        self.calls.append(("close", window.handle))

    def _raise(self, action):
        if action in self.errors:
            raise WindowError(self.errors[action])


def make_manager(backend, max_items=None):
    return WindowManager(backend=backend, max_items=max_items)


class MatchingTests(unittest.TestCase):

    def setUp(self):
        self.backend = FakeWindowBackend([CHROME, NOTEPAD, EXPLORER])
        self.manager = make_manager(self.backend)

    def test_list_windows(self):
        self.assertEqual(len(self.manager.list_windows()), 3)

    def test_find_by_process_name(self):
        self.assertIs(self.manager.find("chrome"), CHROME)

    def test_find_by_process_name_with_exe(self):
        self.assertIs(self.manager.find("chrome.exe"), CHROME)

    def test_find_by_title_substring(self):
        self.assertIs(self.manager.find("notes.txt"), NOTEPAD)

    def test_find_by_exact_title(self):
        self.assertIs(
            self.manager.find("GitHub - Google Chrome"), CHROME
        )

    def test_find_is_case_insensitive(self):
        self.assertIs(self.manager.find("CHROME"), CHROME)

    def test_missing_window(self):
        with self.assertRaises(WindowError) as raised:
            self.manager.find("spotify")

        self.assertIn("could not find", str(raised.exception))

    def test_empty_query(self):
        with self.assertRaises(WindowError):
            self.manager.find("   ")

    def test_no_windows_at_all(self):
        manager = make_manager(FakeWindowBackend([]))

        with self.assertRaises(WindowError) as raised:
            manager.find("chrome")

        self.assertIn("do not see any open windows", str(raised.exception))

    def test_ambiguous_match_is_refused(self):
        other = WindowInfo(1004, "todo.txt - Notepad", "notepad.exe", 201)
        backend = FakeWindowBackend([NOTEPAD, other])
        manager = make_manager(backend)

        with self.assertRaises(WindowError) as raised:
            manager.find("notepad")

        message = str(raised.exception)
        self.assertIn("2 windows matching", message)
        self.assertIn("more exact window title", message)
        self.assertEqual(backend.calls, [])


class ListingTests(unittest.TestCase):

    def test_list_reply(self):

        controller = WindowController(
            windows=make_manager(FakeWindowBackend([CHROME, NOTEPAD]))
        )

        reply = controller.handle("list my windows")

        self.assertEqual(
            reply,
            "2 windows are open: GitHub - Google Chrome, notes.txt - Notepad.",
        )

    def test_single_window_reply(self):

        controller = WindowController(
            windows=make_manager(FakeWindowBackend([CHROME]))
        )

        self.assertEqual(
            controller.handle("what windows are open?"),
            "1 window is open: GitHub - Google Chrome.",
        )

    def test_list_is_limited(self):

        controller = WindowController(
            windows=make_manager(
                FakeWindowBackend([CHROME, NOTEPAD, EXPLORER]), max_items=2
            )
        )

        reply = controller.handle("show open applications")

        self.assertIn("3 windows are open", reply)
        self.assertIn("and 1 more", reply)
        self.assertNotIn("Downloads", reply)

    def test_list_with_no_windows(self):

        controller = WindowController(
            windows=make_manager(FakeWindowBackend([]))
        )

        self.assertEqual(
            controller.handle("list windows"),
            "I do not see any open windows.",
        )


class ActionTests(unittest.TestCase):

    def make_controller(self, windows=None):
        backend = FakeWindowBackend(windows or [CHROME, NOTEPAD])
        return backend, WindowController(windows=make_manager(backend))

    def test_focus(self):
        backend, controller = self.make_controller()

        reply = controller.handle("switch to chrome")

        self.assertEqual(reply, "Switched to 'GitHub - Google Chrome'.")
        self.assertEqual(backend.calls, [("focus", CHROME.handle)])

    def test_focus_other_phrasings(self):
        for text in (
            "focus chrome",
            "bring chrome to the front",
            "activate chrome",
            "switch to the chrome window",
        ):
            backend, controller = self.make_controller()

            self.assertEqual(
                controller.handle(text),
                "Switched to 'GitHub - Google Chrome'.",
                text,
            )
            self.assertEqual(backend.calls, [("focus", CHROME.handle)], text)

    def test_minimize(self):
        backend, controller = self.make_controller()

        reply = controller.handle("minimize the notepad window")

        self.assertEqual(reply, "Minimized 'notes.txt - Notepad'.")
        self.assertEqual(backend.calls, [("minimize", NOTEPAD.handle)])

    def test_maximize(self):
        backend, controller = self.make_controller()

        reply = controller.handle("maximize chrome")

        self.assertEqual(reply, "Maximized 'GitHub - Google Chrome'.")
        self.assertEqual(backend.calls, [("maximize", CHROME.handle)])

    def test_restore(self):
        backend, controller = self.make_controller()

        reply = controller.handle("restore notepad")

        self.assertEqual(reply, "Restored 'notes.txt - Notepad'.")
        self.assertEqual(backend.calls, [("restore", NOTEPAD.handle)])

    def test_find_reply(self):
        backend, controller = self.make_controller()

        reply = controller.handle("find the window for chrome")

        self.assertEqual(
            reply,
            "I found the window 'GitHub - Google Chrome (chrome.exe)'.",
        )
        self.assertEqual(backend.calls, [])

    def test_missing_window_is_reported(self):
        backend, controller = self.make_controller()

        reply = controller.handle("minimize spotify")

        self.assertIn("could not find", reply)
        self.assertEqual(backend.calls, [])

    def test_ambiguous_window_is_not_touched(self):
        second = WindowInfo(1005, "Inbox - Google Chrome", "chrome.exe", 101)
        backend, controller = self.make_controller([CHROME, second])

        reply = controller.handle("minimize chrome")

        self.assertIn("2 windows matching", reply)
        self.assertEqual(backend.calls, [])

    def test_permission_error_is_reported(self):
        backend, controller = self.make_controller()
        backend.errors["focus"] = "Windows would not let me switch."

        self.assertEqual(
            controller.handle("focus chrome"),
            "Windows would not let me switch.",
        )

    def test_vague_window_requests_are_not_guessed(self):
        for text in ("close the window", "minimize the app", "focus"):
            self.assertIsNone(parse_window_command(text), text)


class CloseTests(unittest.TestCase):

    def make_controller(self, windows=None):
        backend = FakeWindowBackend(windows or [CHROME, NOTEPAD])
        return backend, WindowController(windows=make_manager(backend))

    def test_close_needs_confirmation(self):
        backend, controller = self.make_controller()

        reply = controller.handle("close chrome")

        self.assertEqual(
            reply,
            "Close 'GitHub - Google Chrome (chrome.exe)'? Say yes to confirm.",
        )
        self.assertEqual(backend.calls, [])

    def test_close_after_yes(self):
        backend, controller = self.make_controller()

        controller.handle("close chrome")
        reply = controller.handle("yes")

        self.assertEqual(reply, "Asked 'GitHub - Google Chrome' to close.")
        self.assertEqual(backend.calls, [("close", CHROME.handle)])

    def test_close_can_be_cancelled(self):
        backend, controller = self.make_controller()

        controller.handle("quit notepad")
        reply = controller.handle("no")

        self.assertEqual(reply, "Okay, I cancelled that.")
        self.assertEqual(backend.calls, [])

    def test_unrelated_answer_does_not_close(self):
        backend, controller = self.make_controller()

        controller.handle("close chrome")
        controller.handle("what is the weather")

        self.assertEqual(backend.calls, [])

    def test_window_that_changed_is_not_closed(self):
        backend, controller = self.make_controller()

        controller.handle("close chrome")
        backend.windows_data = []
        reply = controller.handle("yes")

        self.assertEqual(reply, "That window is no longer open.")
        self.assertEqual(backend.calls, [])

    def test_window_with_new_title_is_not_closed(self):
        backend, controller = self.make_controller()

        controller.handle("close chrome")
        backend.windows_data = [
            WindowInfo(CHROME.handle, "New tab - Google Chrome", "chrome.exe")
        ]
        reply = controller.handle("yes")

        self.assertEqual(reply, "That window is no longer open.")
        self.assertEqual(backend.calls, [])

    def test_ambiguous_close_is_refused(self):
        second = WindowInfo(1006, "Inbox - Google Chrome", "chrome.exe", 101)
        backend, controller = self.make_controller([CHROME, second])

        reply = controller.handle("close chrome")

        self.assertIn("2 windows matching", reply)
        self.assertIsNone(controller.pending)
        self.assertEqual(backend.calls, [])


class ParsingTests(unittest.TestCase):

    def test_commands_parse(self):
        self.assertEqual(parse_window_command("list my windows")["action"], "list")
        self.assertEqual(
            parse_window_command("which window is spotify")["action"], "find"
        )
        self.assertEqual(
            parse_window_command("switch to chrome")["action"], "focus"
        )
        self.assertEqual(
            parse_window_command("minimize notepad")["action"], "minimize"
        )
        self.assertEqual(
            parse_window_command("maximize notepad")["action"], "maximize"
        )
        self.assertEqual(
            parse_window_command("restore notepad")["action"], "restore"
        )
        self.assertEqual(
            parse_window_command("close chrome")["action"], "close"
        )

    def test_target_cleaning(self):
        self.assertEqual(clean_target("the Google Chrome window"), "Google Chrome")
        self.assertEqual(clean_target("window for Spotify"), "Spotify")
        self.assertEqual(clean_target("'Notepad'"), "Notepad")

    def test_other_sentences_are_not_window_commands(self):
        for text in [
            "What is Python?",
            "Open my Documents folder.",
            "Find my PDF files.",
            "Copy hello to my clipboard.",
            "Read my clipboard.",
            "List files in Downloads.",
            "",
        ]:
            self.assertIsNone(parse_window_command(text), text)


class JarvisIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

        base = Path(self.folder.name)
        self.documents = base / "Documents"
        self.documents.mkdir()
        (self.documents / "notes.txt").write_text("hello", encoding="utf-8")

        self.files = FileManager(allowed_directories=[self.documents])

    def make_jarvis(self, windows):
        jarvis = JARVIS(
            files=FileController(manager=self.files),
            windows=windows,
        )
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "The answer."
        return jarvis

    def test_window_commands_skip_the_llm(self):
        backend = FakeWindowBackend([CHROME])
        jarvis = self.make_jarvis(
            WindowController(windows=make_manager(backend))
        )

        reply = jarvis.ask("switch to chrome")

        self.assertIn("Switched to", reply)
        jarvis.llm.generate.assert_not_called()
        self.assertEqual(len(jarvis.conversation), 1)

    def test_file_commands_still_work(self):
        jarvis = self.make_jarvis(
            WindowController(windows=make_manager(FakeWindowBackend([CHROME])))
        )

        reply = jarvis.ask("Find my text files.")

        self.assertIn("notes.txt", reply)
        jarvis.llm.generate.assert_not_called()

    def test_normal_questions_reach_the_llm(self):
        jarvis = self.make_jarvis(
            WindowController(windows=make_manager(FakeWindowBackend([CHROME])))
        )

        self.assertEqual(jarvis.ask("What is Python?"), "The answer.")
        jarvis.llm.generate.assert_called_once()


class SettingsTests(unittest.TestCase):

    def test_window_settings_exist(self):
        from config.settings import Settings

        self.assertIsInstance(Settings.WINDOW_MANAGEMENT_ENABLED, bool)
        self.assertGreater(Settings.WINDOW_LIST_MAX_ITEMS, 0)
        self.assertTrue(Settings.WINDOW_IGNORED_PROCESSES)


if __name__ == "__main__":
    unittest.main()

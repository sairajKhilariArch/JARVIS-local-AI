"""
Application-launch tests.

No program is started here: the launcher is always given a fake starter, so
the tests only check matching, validation, replies and safety.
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
from computer_control.app_launcher import AppLauncher
from computer_control.launch_commands import (
    LaunchController,
    parse_launch_command,
)
from config.applications import (
    ALLOWED_SUFFIXES,
    APPLICATIONS,
    Application,
    ApplicationRegistry,
    is_allowed_suffix,
    normalise_name,
    resolve_executable,
    validate_executable,
)


REQUIRED_APPS = (
    "notepad",
    "calculator",
    "file explorer",
    "settings",
    "command prompt",
    "powershell",
    "visual studio code",
    "chrome",
    "edge",
)


class RegistryTests(unittest.TestCase):

    def setUp(self):
        self.registry = ApplicationRegistry()

    def test_required_applications_exist(self):
        for key in REQUIRED_APPS:
            self.assertIn(key, APPLICATIONS)
            self.assertIsNotNone(self.registry.get(key), key)

    def test_aliases(self):
        for name, expected in (
            ("calc", "calculator"),
            ("explorer", "file explorer"),
            ("my files", "file explorer"),
            ("windows settings", "settings"),
            ("cmd", "command prompt"),
            ("power shell", "powershell"),
            ("vs code", "visual studio code"),
            ("vscode", "visual studio code"),
            ("code", "visual studio code"),
            ("google chrome", "chrome"),
            ("microsoft edge", "edge"),
        ):
            application = self.registry.get(name)

            self.assertIsNotNone(application, name)
            self.assertEqual(application.key, expected, name)

    def test_name_matching_is_forgiving(self):
        for text in ("Notepad", "the notepad", "notepad app", " notepad. "):
            self.assertEqual(
                self.registry.get(text).key, "notepad", text
            )

    def test_unknown_application(self):
        for text in ("photoshop", "hack tool", "", "   "):
            self.assertIsNone(self.registry.get(text), text)

    def test_normalise_name(self):
        self.assertEqual(normalise_name("the Notepad app"), "notepad")
        self.assertEqual(normalise_name("calculator please"), "calculator")
        self.assertEqual(normalise_name("  VS Code.  "), "vs code")

    def test_list_text(self):
        text = self.registry.list_text()

        self.assertIn("Notepad", text)
        self.assertIn("and", text)

    def test_every_application_is_valid(self):
        for key, application in APPLICATIONS.items():
            self.assertEqual(key, application.key)
            self.assertTrue(application.name)
            self.assertIn(application.kind, ("executable", "uri"))
            self.assertTrue(application.executable)

    def test_extra_applications_can_be_registered(self):
        registry = ApplicationRegistry(
            {
                "notepad": APPLICATIONS["notepad"],
                "my tool": Application(
                    key="my tool",
                    name="My Tool",
                    executable=r"C:\Tools\mytool.exe",
                    aliases=("tool",),
                ),
            }
        )

        application = registry.get("tool")

        self.assertIsNotNone(application)
        self.assertEqual(application.name, "My Tool")


class ExecutableTests(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.folder = Path(self._folder.name)

    def tearDown(self):
        self._folder.cleanup()

    def make_program(self, name="tool.exe"):
        path = self.folder / name
        path.write_bytes(b"MZ")

        return path

    def test_only_program_files_are_allowed(self):
        self.assertEqual(ALLOWED_SUFFIXES, {".exe", ".com", ".cmd", ".bat"})
        self.assertTrue(is_allowed_suffix("notepad.exe"))
        self.assertFalse(is_allowed_suffix("notes.txt"))
        self.assertFalse(is_allowed_suffix("script.py"))

    def test_valid_executable(self):
        path = self.make_program()

        found, reason = validate_executable(path)

        self.assertEqual(found, path.resolve())
        self.assertEqual(reason, "")

    def test_missing_executable(self):
        found, reason = validate_executable(self.folder / "gone.exe")

        self.assertIsNone(found)
        self.assertIn("not found", reason)

    def test_wrong_file_type(self):
        path = self.folder / "script.py"
        path.write_text("print('hello')", encoding="utf-8")

        found, reason = validate_executable(path)

        self.assertIsNone(found)
        self.assertIn("not a program file", reason)

    def test_folder_is_refused(self):
        found, reason = validate_executable(self.folder)

        self.assertIsNone(found)

    def test_environment_variables_are_expanded(self):
        import os

        program = self.make_program()
        os.environ["JARVIS_TEST_TOOL_DIR"] = str(self.folder)

        try:
            application = Application(
                key="tool",
                name="Tool",
                executable=r"%JARVIS_TEST_TOOL_DIR%\tool.exe",
            )

            found, reason = resolve_executable(application)
        finally:
            del os.environ["JARVIS_TEST_TOOL_DIR"]

        self.assertEqual(found, program)
        self.assertEqual(reason, "")

    def test_resolve_uses_the_path_list(self):
        program = self.make_program("second.exe")

        application = Application(
            key="tool",
            name="Tool",
            executable="definitely-not-on-path-tool",
            paths=(self.folder / "missing.exe", program),
        )

        found, reason = resolve_executable(application)

        self.assertEqual(found, program.resolve())

    def test_resolve_reports_a_missing_program(self):
        application = Application(
            key="tool",
            name="Tool",
            executable="definitely-not-on-path-tool",
            paths=(self.folder / "missing.exe",),
        )

        found, reason = resolve_executable(application)

        self.assertIsNone(found)
        self.assertIn("could not find Tool", reason)


class LauncherTests(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.folder = Path(self._folder.name)

        self.program = self.folder / "tool.exe"
        self.program.write_bytes(b"MZ")

        self.started = []
        self.uris = []

        self.registry = ApplicationRegistry(
            {
                "tool": Application(
                    key="tool", name="Tool", executable=str(self.program)
                ),
                "settings": Application(
                    key="settings", name="Settings", kind="uri",
                    executable="ms-settings:",
                ),
                "missing": Application(
                    key="missing", name="Missing",
                    executable=str(self.folder / "gone.exe"),
                ),
            }
        )

        self.launcher = AppLauncher(
            registry=self.registry,
            starter=self.started.append,
            uri_opener=self.uris.append,
        )

    def tearDown(self):
        self._folder.cleanup()

    def test_open_known_application(self):
        result = self.launcher.open_app("tool")

        self.assertTrue(result.success)
        self.assertIn("Opened Tool", result.message)
        self.assertEqual(self.started, [str(self.program.resolve())])

    def test_open_by_alias(self):
        result = self.launcher.open_app("Tool app")

        self.assertTrue(result.success)
        self.assertEqual(len(self.started), 1)

    def test_unknown_application_is_not_started(self):
        result = self.launcher.open_app("photoshop")

        self.assertFalse(result.success)
        self.assertIn("do not have", result.message)
        self.assertEqual(self.started, [])

    def test_missing_program_is_reported(self):
        result = self.launcher.open_app("missing")

        self.assertFalse(result.success)
        self.assertIn("could not find Missing", result.message)
        self.assertEqual(self.started, [])

    def test_uri_application(self):
        result = self.launcher.open_app("settings")

        self.assertTrue(result.success)
        self.assertEqual(self.uris, ["ms-settings:"])

    def test_uri_error_is_reported(self):
        def broken(_uri):
            raise OSError("no handler")

        launcher = AppLauncher(
            registry=self.registry, uri_opener=broken
        )

        result = launcher.open_app("settings")

        self.assertFalse(result.success)
        self.assertIn("could not open Settings", result.message)

    def test_start_error_is_reported(self):
        def broken(_path):
            raise OSError("access denied")

        launcher = AppLauncher(
            registry=self.registry, starter=broken
        )

        result = launcher.open_app("tool")

        self.assertFalse(result.success)
        self.assertIn("could not start Tool", result.message)

    def test_only_one_program_file_is_used(self):
        result = self.launcher.open_app("tool")

        self.assertEqual(len(self.started), 1)
        self.assertTrue(result.success)
        self.assertIn("tool.exe", self.started[0].lower())


class ParsingTests(unittest.TestCase):

    def setUp(self):
        self.registry = ApplicationRegistry()

    def parse(self, text):
        return parse_launch_command(text, registry=self.registry)

    def test_launch_commands(self):
        for text, expected in (
            ("open notepad", "notepad"),
            ("Open Notepad.", "notepad"),
            ("launch calculator", "calculator"),
            ("start file explorer", "file explorer"),
            ("run command prompt", "command prompt"),
            ("open powershell", "powershell"),
            ("open vs code", "visual studio code"),
            ("open chrome", "chrome"),
            ("open microsoft edge", "edge"),
            ("bring up the calculator", "calculator"),
            ("please open Chrome", "chrome"),
            ("can you open notepad", "notepad"),
            ("could you please start settings", "settings"),
            ("I want you to open explorer", "file explorer"),
        ):
            command = self.parse(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], "open", text)
            self.assertEqual(command["application"], expected, text)

    def test_unknown_application(self):
        command = self.parse("open photoshop")

        self.assertEqual(command["action"], "unknown")
        self.assertEqual(command["target"], "photoshop")

    def test_unknown_multi_word_application(self):
        command = self.parse("open adobe photoshop")

        self.assertEqual(command["action"], "unknown")

    def test_files_and_folders_are_left_alone(self):
        for text in (
            "open my Downloads folder",
            "open report.pdf",
            "open my Documents folder",
            "open youtube.com",
            "open C:/Windows/System32",
        ):
            self.assertIsNone(self.parse(text), text)

    def test_normal_sentences_are_left_alone(self):
        for text in (
            "What is Python?",
            "how much RAM is being used?",
            "close chrome",
            "find my pdf files",
        ):
            self.assertIsNone(self.parse(text), text)

    def test_long_unregistered_request_is_not_a_launch(self):
        self.assertIsNone(
            self.parse("open the door and tell me a joke now please")
        )


class ControllerTests(unittest.TestCase):

    def make(self, registry):
        started = []

        launcher = AppLauncher(
            registry=registry, starter=started.append,
            uri_opener=lambda uri: None,
        )

        return LaunchController(launcher=launcher), started

    def test_reply_after_launch(self):
        registry = ApplicationRegistry()
        controller, started = self.make(registry)

        reply = controller.handle("open notepad")

        self.assertIn("Notepad", reply)
        self.assertEqual(len(started), 1)

    def test_unknown_application_reply(self):
        controller, started = self.make(ApplicationRegistry())

        reply = controller.handle("open photoshop")

        self.assertIn("do not have 'photoshop'", reply)
        self.assertIn("Notepad", reply)
        self.assertEqual(started, [])

    def test_missing_program_reply(self):
        with tempfile.TemporaryDirectory() as folder:
            registry = ApplicationRegistry(
                {
                    "ghost": Application(
                        key="ghost", name="Ghost",
                        executable=str(Path(folder) / "ghost.exe"),
                    )
                }
            )
            controller, started = self.make(registry)

            reply = controller.handle("open ghost")

        self.assertIn("could not find Ghost", reply)
        self.assertEqual(started, [])

    def test_other_sentences_are_not_answered(self):
        controller, _started = self.make(ApplicationRegistry())

        self.assertIsNone(controller.handle("What is Python?"))


class ReuseRunningTests(unittest.TestCase):
    """Opening a running app focuses it instead of starting a second one."""

    class FakeWindow:
        def __init__(self, title, process_name, handle):
            self.title = title
            self.process_name = process_name
            self.handle = handle

    class FakeWindows:
        def __init__(self, windows):
            self.windows = windows
            self.focused = None

        def list_windows(self):
            return list(self.windows)

        def focus(self, window):
            self.focused = window

    def make_launcher(self, windows, reuse=True):
        started = []
        launcher = AppLauncher(
            registry=ApplicationRegistry(),
            starter=started.append,
            uri_opener=lambda uri: None,
            windows=self.FakeWindows(windows),
            reuse_running=reuse,
        )
        return launcher, started

    def test_running_app_is_focused_not_restarted(self):
        launcher, started = self.make_launcher([
            self.FakeWindow("Untitled - Notepad", "Notepad.exe", 111),
        ])

        result = launcher.open_app("notepad")

        self.assertTrue(result.success)
        self.assertIn("Switched to", result.message)
        self.assertEqual(started, [])

    def test_missing_app_still_starts(self):
        launcher, started = self.make_launcher([])

        result = launcher.open_app("notepad")

        self.assertTrue(result.success)
        self.assertEqual(len(started), 1)

    def test_reuse_can_be_turned_off(self):
        launcher, started = self.make_launcher(
            [self.FakeWindow("Untitled - Notepad", "Notepad.exe", 111)],
            reuse=False,
        )

        result = launcher.open_app("notepad")

        self.assertTrue(result.success)
        self.assertEqual(len(started), 1)

    def test_uri_entries_are_not_reused(self):
        opened_uris = []
        launcher = AppLauncher(
            registry=ApplicationRegistry(),
            starter=lambda path: None,
            uri_opener=opened_uris.append,
            windows=self.FakeWindows([
                self.FakeWindow("Settings", "SystemSettings.exe", 222),
            ]),
            reuse_running=True,
        )

        result = launcher.open_app("settings")

        self.assertTrue(result.success)
        self.assertEqual(opened_uris, ["ms-settings:"])
        self.assertNotIn("Switched to", result.message)


class LaunchParsingTests(unittest.TestCase):

    def test_polite_endings_are_not_part_of_the_name(self):
        for text in (
            "open notepad for me",
            "could you open notepad for me",
            "open notepad please",
            "open notepad now",
        ):
            command = parse_launch_command(text)
            self.assertEqual(command["application"], "notepad", text)

    def test_focus_and_switch_use_the_allowlist(self):
        for text, expected in (
            ("focus notepad", "notepad"),
            ("switch to chrome", "chrome"),
            ("activate calculator", "calculator"),
            ("go to settings", "settings"),
            ("bring up visual studio code", "visual studio code"),
        ):
            command = parse_launch_command(text)
            self.assertEqual(command["application"], expected, text)


class AssistantTests(unittest.TestCase):

    def make_jarvis(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)

        program = Path(folder.name) / "fake.exe"
        program.write_bytes(b"MZ")

        registry = ApplicationRegistry(
            {
                "fake": Application(
                    key="fake", name="Fake App", executable=str(program)
                )
            }
        )
        started = []

        launcher = AppLauncher(registry=registry, starter=started.append)
        launch = LaunchController(launcher=launcher, registry=registry)

        jarvis = JARVIS(launch=launch)
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "The answer."

        return jarvis, started

    def test_launch_is_answered_locally(self):
        jarvis, started = self.make_jarvis()

        reply = jarvis.ask("open fake app")

        self.assertIn("Fake App", reply)
        self.assertEqual(len(started), 1)
        jarvis.llm.generate.assert_not_called()

    def test_other_questions_still_reach_the_llm(self):
        jarvis, started = self.make_jarvis()

        self.assertEqual(jarvis.ask("What is Python?"), "The answer.")
        self.assertEqual(started, [])

    def test_settings_block(self):
        from config.settings import Settings

        self.assertIsInstance(Settings.APPLICATION_LAUNCH_ENABLED, bool)
        self.assertIsInstance(Settings.APPLICATION_PATHS, dict)
        self.assertIsInstance(Settings.APPLICATIONS_EXTRA, dict)

    def test_no_process_termination_code(self):
        for name in (
            "app_launcher.py", "launch_commands.py",
        ):
            source = (ROOT / "computer_control" / name).read_text(
                encoding="utf-8"
            )

            self.assertNotIn("terminate", source, name)
            self.assertNotIn("kill", source, name)
            self.assertNotIn("shell=True", source, name)


if __name__ == "__main__":
    unittest.main()

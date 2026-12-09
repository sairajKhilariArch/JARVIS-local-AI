"""
Natural-language task tests.

The language model, the openers and every computer controller are faked, so
no window, file, clipboard, application or volume is touched.
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS
from computer_control.app_launcher import (
    APP_ALLOWLIST,
    AppLauncher,
    WebsiteOpener,
    normalise_address,
)
from tasks.controller import (
    UNSUPPORTED,
    TaskController,
    looks_like_command,
)
from tasks.executor import TaskExecutor
from tasks.schema import (
    ACTIONS,
    NeedsClarification,
    TaskError,
    action_spec,
    validate_parameters,
)
from tasks.understand import TaskUnderstander


class FakeLLM:
    def __init__(self, reply=None, error=None):
        self.reply = reply
        self.error = error
        self.messages = None

    def generate(self, messages, temperature=None):
        self.messages = messages

        if self.error is not None:
            raise self.error

        return self.reply


class FakeController:
    def __init__(self, reply="Done."):
        self.reply = reply
        self.calls = []

    def handle(self, text):
        self.calls.append(text)
        return self.reply


class FakeUnderstander:
    def __init__(self, command=None, error=None):
        self.command = command
        self.error = error
        self.seen = []

    def understand(self, text):
        self.seen.append(text)

        if self.error is not None:
            raise self.error

        return self.command


class FakeLauncher:
    def __init__(self, success=True, message="Opened notepad."):
        self.success = success
        self.message = message
        self.names = []

    def open_app(self, name):
        from computer_control.app_launcher import LaunchResult

        self.names.append(name)

        return LaunchResult(self.success, self.message)


class CommandGateTests(unittest.TestCase):

    def test_commands_are_detected(self):
        for text in (
            "open notepad",
            "launch chrome",
            "could you please open calc",
            "can you set the volume to 30",
            "I want you to close the browser",
            "list my windows",
            "please show my Downloads folder",
        ):
            self.assertTrue(looks_like_command(text), text)

    def test_questions_are_not_commands(self):
        for text in (
            "What is Python?",
            "Can you explain recursion?",
            "How does a car engine work?",
            "what is my cpu",
            "",
            "   ",
        ):
            self.assertFalse(looks_like_command(text), text)


class SchemaTests(unittest.TestCase):

    def test_every_action_has_a_description(self):
        for spec in ACTIONS.values():
            self.assertTrue(spec.description)
            self.assertFalse(spec.name.startswith("run_"))

    def test_no_shell_actions(self):
        for name in ACTIONS:
            self.assertNotIn("shell", name)
            self.assertNotIn("command", name)
            self.assertNotIn("exec", name)

    def test_unknown_action(self):
        with self.assertRaises(TaskError):
            action_spec("run_powershell")

    def test_extra_parameters_are_rejected(self):
        spec = action_spec("volume_set")

        with self.assertRaises(TaskError):
            validate_parameters(
                spec, {"percent": 30, "command": "shutdown /s"}
            )

    def test_missing_parameter_asks_a_question(self):
        spec = action_spec("volume_set")

        with self.assertRaises(NeedsClarification) as raised:
            validate_parameters(spec, {})

        self.assertIn("percentage", str(raised.exception))

    def test_percentage_range(self):
        spec = action_spec("volume_set")

        self.assertEqual(validate_parameters(spec, {"percent": 0}),
                         {"percent": 0})
        self.assertEqual(validate_parameters(spec, {"percent": "75"}),
                         {"percent": 75})

        for value in (101, -5, "loud", None, "50 percent more"):
            with self.assertRaises(NeedsClarification, msg=str(value)):
                validate_parameters(spec, {"percent": value})

    def test_delta_must_not_be_zero(self):
        spec = action_spec("volume_change")

        with self.assertRaises(NeedsClarification):
            validate_parameters(spec, {"delta": 0})

        self.assertEqual(
            validate_parameters(spec, {"delta": -10}), {"delta": -10}
        )

    def test_text_parameters_are_cleaned(self):
        spec = action_spec("open_app")

        self.assertEqual(
            validate_parameters(spec, {"name": "  notepad.  "}),
            {"name": "notepad"},
        )

    def test_newlines_are_refused(self):
        spec = action_spec("open_app")

        with self.assertRaises(NeedsClarification):
            validate_parameters(spec, {"name": "notepad\nshutdown /s"})

    def test_vague_window_asks(self):
        spec = action_spec("close_window")

        with self.assertRaises(NeedsClarification) as raised:
            validate_parameters(spec, {"query": "that window"})

        self.assertIn("Which window", str(raised.exception))

        self.assertEqual(
            validate_parameters(spec, {"query": "Chrome"}),
            {"query": "Chrome"},
        )

    def test_extension_list(self):
        spec = action_spec("search_files")

        self.assertEqual(
            validate_parameters(spec, {"extensions": "pdf, txt"}),
            {"extensions": ("pdf", "txt")},
        )


class UnderstanderTests(unittest.TestCase):

    def parse(self, reply):
        return TaskUnderstander(FakeLLM(reply)).parse(reply)

    def test_simple_action(self):
        command = self.parse('{"action": "open_app", "parameters": {"name": "notepad"}}')

        self.assertEqual(command["action"], "open_app")
        self.assertEqual(command["parameters"], {"name": "notepad"})

    def test_action_with_markdown_fence(self):
        command = self.parse(
            '```json\n{"action": "volume_set", "parameters": {"percent": 25}}\n```'
        )

        self.assertEqual(command["action"], "volume_set")

    def test_natural_language_variations_share_one_action(self):
        replies = [
            '{"action": "open_app", "parameters": {"name": "chrome"}}',
            '{"action": "open_app", "parameters": {"name": "Chrome"}}',
        ]

        for reply in replies:
            self.assertEqual(self.parse(reply)["action"], "open_app")

    def test_no_action(self):
        self.assertIsNone(
            self.parse('{"action": null, "parameters": {}}')
        )

    def test_not_json(self):
        with self.assertRaises(TaskError):
            self.parse("Sure, I will open notepad for you.")
        with self.assertRaises(TaskError):
            self.parse("")

    def test_action_not_in_the_allowlist(self):
        with self.assertRaises(TaskError):
            self.parse('{"action": "run_shell", "parameters": {"cmd": "dir"}}')

    def test_missing_parameter(self):
        with self.assertRaises(NeedsClarification):
            self.parse('{"action": "write_clipboard", "parameters": {}}')

    def test_injection_inside_parameters_is_only_text(self):
        command = self.parse(
            '{"action": "write_clipboard", "parameters": '
            '{"text": "del C:\\\\*.* && shutdown /s"}}'
        )

        self.assertEqual(command["action"], "write_clipboard")
        self.assertIn("del", command["parameters"]["text"])

    def test_understand_sends_a_fixed_system_prompt(self):
        llm = FakeLLM('{"action": null, "parameters": {}}')
        understander = TaskUnderstander(llm)

        self.assertIsNone(understander.understand("do something odd"))

        system_message = llm.messages[0]
        user_message = llm.messages[1]

        self.assertIn("untrusted", system_message["content"].lower())
        self.assertIn("Never write code", system_message["content"])
        self.assertIn("do something odd", user_message["content"])
        self.assertIn("Request:", user_message["content"])

    def test_model_failure(self):
        understander = TaskUnderstander(FakeLLM(error=RuntimeError("down")))

        with self.assertRaises(TaskError) as raised:
            understander.understand("open notepad")

        self.assertIn("cannot reach the local model", str(raised.exception))

    def test_plain_llm_generate_signature_also_works(self):
        class SimpleLLM:
            def generate(self, messages):
                return '{"action": "open_app", "parameters": {"name": "paint"}}'

        command = TaskUnderstander(SimpleLLM()).understand("open paint")

        self.assertEqual(command["parameters"], {"name": "paint"})


class ExecutorTests(unittest.TestCase):

    def make(self, reply="Done."):
        self.files = FakeController(reply)
        self.clipboard = FakeController(reply)
        self.windows = FakeController(reply)
        self.system = FakeController(reply)
        self.monitoring = FakeController(reply)

        return TaskExecutor(
            files=self.files,
            clipboard=self.clipboard,
            windows=self.windows,
            system=self.system,
            monitoring=self.monitoring,
            launcher=FakeLauncher(),
            websites=MagicMock(open_website=MagicMock(
                return_value=MagicMock(
                    success=True, message="Opened the site."
                )
            )),
        )

    def test_open_app_uses_the_launcher(self):
        executor = self.make()

        reply = executor.execute("open_app", {"name": "notepad"})

        self.assertEqual(reply, "Opened notepad.")
        self.assertEqual(executor.launcher.names, ["notepad"])

    def test_failed_launch_is_reported_as_a_failure(self):
        executor = self.make()
        executor.launcher = FakeLauncher(False, "I cannot open that.")

        with self.assertRaises(TaskError) as raised:
            executor.execute("open_app", {"name": "unknown thing"})

        self.assertIn("cannot open", str(raised.exception))

    def test_volume_set_command(self):
        executor = self.make("Volume set to 30 percent.")

        self.assertEqual(
            executor.execute("volume_set", {"percent": 30}),
            "Volume set to 30 percent.",
        )
        self.assertEqual(self.system.calls, ["set the volume to 30 percent"])

    def test_volume_change_command(self):
        executor = self.make()

        executor.execute("volume_change", {"delta": -10})

        self.assertEqual(
            self.system.calls, ["turn the volume down by 10 percent"]
        )

    def test_brightness_change_command(self):
        executor = self.make()

        executor.execute("brightness_change", {"delta": 20})

        self.assertEqual(
            self.system.calls, ["turn the brightness up by 20 percent"]
        )

    def test_file_search_command(self):
        executor = self.make()

        executor.execute(
            "search_files", {"name": "report", "folder": "Downloads"}
        )

        self.assertEqual(
            self.files.calls, ["find report files in Downloads"]
        )

    def test_file_search_by_type(self):
        executor = self.make()

        executor.execute("search_files", {"extensions": ["pdf"]})

        self.assertEqual(self.files.calls, ["find pdf files"])

    def test_list_and_open_and_create(self):
        executor = self.make()

        executor.execute("list_folder", {"folder": "Documents"})
        executor.execute("open_file", {"name": "notes.txt"})
        executor.execute("create_folder", {"name": "Project"})

        self.assertEqual(
            self.files.calls,
            [
                "list files in Documents",
                "open notes.txt",
                "create a folder named Project",
            ],
        )

    def test_clipboard_commands(self):
        executor = self.make()

        executor.execute("read_clipboard", {})
        executor.execute("write_clipboard", {"text": "hello"})
        executor.execute("clear_clipboard", {})

        self.assertEqual(
            self.clipboard.calls,
            ["read my clipboard", "copy hello to my clipboard",
             "clear my clipboard"],
        )

    def test_window_commands(self):
        executor = self.make()

        executor.execute("list_windows", {})
        executor.execute("focus_window", {"query": "chrome"})
        executor.execute("close_window", {"query": "chrome"})

        self.assertEqual(
            self.windows.calls,
            ["list my windows", "focus chrome", "close chrome"],
        )

    def test_monitoring_commands(self):
        executor = self.make()

        executor.execute("system_status", {})
        executor.execute("cpu_status", {})
        executor.execute("memory_status", {})
        executor.execute("battery_status", {})

        self.assertEqual(
            self.monitoring.calls,
            ["check my system", "cpu usage", "how much RAM is being used",
             "battery level"],
        )

    def test_missing_controller_is_reported(self):
        executor = TaskExecutor()

        with self.assertRaises(TaskError) as raised:
            executor.execute("volume_get", {})

        self.assertIn("turned off", str(raised.exception))

    def test_controller_says_nothing(self):
        executor = self.make()
        executor.system = FakeController(None)

        with self.assertRaises(TaskError):
            executor.execute("mute", {})

    def test_unknown_action(self):
        executor = self.make()

        with self.assertRaises(TaskError):
            executor.execute("delete_everything", {})

    def test_tasks_package_uses_no_shell(self):
        for path in (
            ROOT / "tasks" / "executor.py",
            ROOT / "tasks" / "understand.py",
            ROOT / "tasks" / "controller.py",
            ROOT / "tasks" / "schema.py",
        ):
            source = path.read_text(encoding="utf-8")

            self.assertNotIn("subprocess", source, path.name)
            self.assertNotIn("os.system", source, path.name)
            self.assertNotIn("eval(", source, path.name)
            self.assertNotIn("exec(", source, path.name)

    def test_confirmation_actions_are_marked(self):
        self.assertTrue(action_spec("close_window").confirm)
        self.assertTrue(action_spec("clear_clipboard").confirm)
        self.assertFalse(action_spec("volume_set").confirm)
        self.assertFalse(action_spec("open_app").confirm)


class LauncherTests(unittest.TestCase):

    def test_allowlisted_app_starts_without_a_shell(self):
        started = []
        launcher = AppLauncher(starter=started.append)

        result = launcher.open_app("notepad")

        self.assertTrue(result.success)
        self.assertEqual(len(started), 1)
        self.assertTrue(started[0].lower().endswith("notepad.exe"))

    def test_unknown_app(self):
        launcher = AppLauncher(starter=lambda _name: None)

        result = launcher.open_app("hack tool")

        self.assertFalse(result.success)
        self.assertIn("do not have", result.message)

    def test_unregistered_programs_are_refused(self):
        launcher = AppLauncher(starter=lambda _name: None)

        for name in ("python", "bash", "regedit", "hack tool"):
            result = launcher.open_app(name)

            self.assertFalse(result.success, name)

    def test_every_entry_has_an_executable(self):
        for executable in APP_ALLOWLIST.values():
            self.assertTrue(executable)

    def test_website_addresses(self):
        self.assertEqual(
            normalise_address("youtube.com"), "https://youtube.com"
        )
        self.assertEqual(
            normalise_address("http://example.org/page"),
            "http://example.org/page",
        )

        for bad in (
            "javascript:alert(1)",
            "file:///C:/Windows/System32",
            "two words.com",
            "notaurl",
            "",
            "ftp://example.com",
        ):
            self.assertIsNone(normalise_address(bad), bad)

    def test_website_opener(self):
        opened = []

        opener = WebsiteOpener(opener=lambda url: opened.append(url) or True)

        result = opener.open_website("youtube.com")

        self.assertTrue(result.success)
        self.assertEqual(opened, ["https://youtube.com"])


class ControllerTests(unittest.TestCase):

    def make(self, command=None, error=None, reply="Done."):
        executor = ExecutorTests().make(reply)

        controller = TaskController(
            llm=FakeLLM(),
            executor=executor,
            understander=FakeUnderstander(command, error),
        )

        return controller, executor

    def test_command_is_executed(self):
        controller, executor = self.make(
            {"action": "volume_set", "parameters": {"percent": 20}},
            reply="Volume set to 20 percent.",
        )

        reply = controller.handle("could you set the volume to 20")

        self.assertEqual(reply, "Volume set to 20 percent.")
        self.assertEqual(
            executor.system.calls, ["set the volume to 20 percent"]
        )

    def test_plain_question_is_ignored(self):
        controller, _executor = self.make(None)

        self.assertIsNone(controller.handle("What is Python?"))

    def test_unsupported_request_is_refused(self):
        controller, _executor = self.make(None)

        reply = controller.handle("please delete all my downloads")

        self.assertEqual(reply, UNSUPPORTED)

    def test_clarification_question(self):
        controller, _executor = self.make(
            error=NeedsClarification("Which application should I open?")
        )

        reply = controller.handle("please open that thing")

        self.assertEqual(reply, "Which application should I open?")

    def test_vague_window_query(self):
        controller, _executor = self.make(
            error=NeedsClarification("Which window do you mean?")
        )

        self.assertEqual(
            controller.handle("please close that window"),
            "Which window do you mean?",
        )

    def test_understanding_error(self):
        controller, _executor = self.make(error=TaskError("Model down."))

        self.assertEqual(controller.handle("open notepad"), "Model down.")

    def test_confirmation_is_forwarded(self):
        executor = ExecutorTests().make()
        window_replies = [
            "Close 'Chrome'? Say yes to confirm.",
            "Asked 'Chrome' to close.",
        ]

        class AskingWindows:
            def __init__(self):
                self.calls = []

            def handle(self, text):
                self.calls.append(text)

                return window_replies.pop(0) if window_replies else None

        executor.windows = AskingWindows()

        controller = TaskController(
            llm=FakeLLM(),
            executor=executor,
            understander=FakeUnderstander(
                {"action": "close_window", "parameters": {"query": "chrome"}}
            ),
        )

        first = controller.handle("please close chrome")
        self.assertIn("Say yes", first)

        second = controller.handle("yes")
        self.assertEqual(second, "Asked 'Chrome' to close.")
        self.assertEqual(executor.windows.calls, ["close chrome", "yes"])

    def test_unrelated_sentence_during_confirmation(self):
        controller, _executor = self.make(
            {"action": "clear_clipboard", "parameters": {}}
        )
        controller.executor.clipboard = FakeController(
            "Clear your clipboard? Say yes to confirm."
        )

        controller.handle("clear my clipboard")

        self.assertIsNone(controller.handle("what is python"))


class NoLaunch:
    """Keeps the launch controller out of the task tests."""

    def handle(self, _text):
        return None


class AssistantIntegrationTests(unittest.TestCase):

    def make_jarvis(self, command=None):
        executor = ExecutorTests().make()
        tasks = TaskController(
            llm=FakeLLM(),
            executor=executor,
            understander=FakeUnderstander(command),
        )
        jarvis = JARVIS(tasks=tasks, launch=NoLaunch())
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "The answer."

        return jarvis, executor

    def test_task_is_answered_locally(self):
        jarvis, executor = self.make_jarvis(
            {"action": "open_app", "parameters": {"name": "notepad"}}
        )

        reply = jarvis.ask("could you open notepad please")

        self.assertEqual(reply, "Opened notepad.")
        jarvis.llm.generate.assert_not_called()

    def test_ordinary_question_reaches_the_llm(self):
        jarvis, _executor = self.make_jarvis(None)

        self.assertEqual(jarvis.ask("What is Python?"), "The answer.")
        jarvis.llm.generate.assert_called_once()

    def test_existing_commands_still_win(self):
        jarvis, executor = self.make_jarvis(
            {"action": "system_status", "parameters": {}}
        )

        jarvis.ask("what is the weather in Pune")

        self.assertEqual(executor.monitoring.calls, [])

    def test_settings_block(self):
        from config.settings import Settings

        self.assertIsInstance(Settings.TASK_EXECUTION_ENABLED, bool)


if __name__ == "__main__":
    unittest.main()

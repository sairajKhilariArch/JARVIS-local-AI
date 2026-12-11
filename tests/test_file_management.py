"""
File-management tests.

Everything happens inside temporary directories: no real user file is
read, moved, renamed or opened. The opener is faked, so nothing launches.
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
from computer_control.file_commands import (
    FileController,
    format_size,
    parse_file_command,
)
from computer_control.files import FileAccessError, FileManager
from computer_control.launcher import LaunchResult


class FakeOpener:
    def __init__(self):
        self.opened = []

    def open_path(self, path):
        self.opened.append(Path(path))
        return LaunchResult(True, f"Opening {Path(path).name}.")


class FileTestCase(unittest.TestCase):
    """Creates a small sandbox tree for every test."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

        self.base = Path(self.folder.name)
        self.documents = self.base / "Documents"
        self.downloads = self.base / "Downloads"
        self.outside = self.base / "Outside"

        for directory in (self.documents, self.downloads, self.outside):
            directory.mkdir()

        (self.documents / "notes.txt").write_text("hello", encoding="utf-8")
        (self.documents / "report.pdf").write_bytes(b"x" * 2048)
        (self.documents / "Sub").mkdir()
        (self.documents / "Sub" / "script.py").write_text(
            "print('hi')", encoding="utf-8"
        )
        (self.downloads / "data.csv").write_text("a,b", encoding="utf-8")
        (self.outside / "secret.txt").write_text("private", encoding="utf-8")

        self.opener = FakeOpener()
        self.manager = FileManager(
            allowed_directories=[self.documents, self.downloads],
            opener=self.opener,
        )


class SearchTests(FileTestCase):
    def test_search_by_extension(self):
        results = self.manager.search(extensions=("py",))

        self.assertEqual([path.name for path in results], ["script.py"])

    def test_search_pdf(self):
        results = self.manager.search(extensions=("pdf",))

        self.assertEqual([path.name for path in results], ["report.pdf"])

    def test_search_by_name(self):
        results = self.manager.search(name="notes")

        self.assertEqual([path.name for path in results], ["notes.txt"])

    def test_search_inside_one_folder(self):
        self.assertEqual(
            [path.name for path in self.manager.search(
                extensions=("txt",), folder="Documents"
            )],
            ["notes.txt"],
        )
        self.assertEqual(
            self.manager.search(extensions=("txt",), folder="Downloads"),
            [],
        )

    def test_search_limit(self):
        for index in range(5):
            (self.documents / f"note{index}.txt").write_text("x", encoding="utf-8")

        limited = FileManager(
            allowed_directories=[self.documents],
            max_results=3,
            opener=self.opener,
        )

        self.assertEqual(len(limited.search(extensions=("txt",))), 3)


class ListingTests(FileTestCase):
    def test_list_directory(self):
        listing = self.manager.list_directory("Documents")

        self.assertEqual(listing["path"], self.documents)
        self.assertEqual(listing["folders"], ["Sub"])
        self.assertIn("notes.txt", listing["files"])
        self.assertIn("report.pdf", listing["files"])
        self.assertEqual(listing["folder_count"], 1)
        self.assertEqual(listing["file_count"], 2)

    def test_list_missing_folder(self):
        with self.assertRaises(FileAccessError):
            self.manager.list_directory("Nope")


class MetadataTests(FileTestCase):
    def test_file_metadata(self):
        info = self.manager.metadata(self.documents / "notes.txt")

        self.assertFalse(info["is_dir"])
        self.assertEqual(info["size_bytes"], 5)
        self.assertIsNotNone(info["modified"])
        self.assertEqual(info["name"], "notes.txt")

    def test_folder_metadata(self):
        info = self.manager.metadata(self.documents / "Sub")

        self.assertTrue(info["is_dir"])
        self.assertIsNone(info["size_bytes"])

    def test_format_size(self):
        self.assertEqual(format_size(5), "5 bytes")
        self.assertEqual(format_size(2048), "2 KB")
        self.assertEqual(format_size(5 * 1024 ** 2), "5.0 MB")


class ChangeTests(FileTestCase):
    def test_create_folder(self):
        created = self.manager.create_folder("AI Projects")

        self.assertTrue(created.is_dir())
        self.assertEqual(created.parent, self.documents)

    def test_create_folder_twice_is_refused(self):
        self.manager.create_folder("AI Projects")

        with self.assertRaises(FileAccessError):
            self.manager.create_folder("AI Projects")

    def test_rename_file(self):
        renamed = self.manager.rename(
            self.documents / "notes.txt", "todo.txt"
        )

        self.assertEqual(renamed.name, "todo.txt")
        self.assertTrue(renamed.exists())
        self.assertFalse((self.documents / "notes.txt").exists())

    def test_rename_refuses_to_overwrite(self):
        with self.assertRaises(FileAccessError):
            self.manager.rename(
                self.documents / "notes.txt", "report.pdf"
            )

        self.assertTrue((self.documents / "notes.txt").exists())

    def test_copy_file(self):
        copied = self.manager.copy(self.documents / "notes.txt", self.downloads)

        self.assertTrue(copied.exists())
        self.assertTrue((self.documents / "notes.txt").exists())

    def test_copy_refuses_to_overwrite(self):
        self.manager.copy(self.documents / "notes.txt", self.downloads)

        with self.assertRaises(FileAccessError):
            self.manager.copy(self.documents / "notes.txt", self.downloads)

    def test_move_file(self):
        moved = self.manager.move(self.documents / "notes.txt", self.downloads)

        self.assertTrue(moved.exists())
        self.assertFalse((self.documents / "notes.txt").exists())

    def test_move_refuses_to_overwrite(self):
        self.manager.copy(self.documents / "notes.txt", self.downloads)

        with self.assertRaises(FileAccessError):
            self.manager.move(self.documents / "notes.txt", self.downloads)


class PathSafetyTests(FileTestCase):
    def test_outside_path_is_refused(self):
        with self.assertRaises(FileAccessError):
            self.manager.ensure_allowed(self.outside / "secret.txt")

    def test_traversal_is_refused(self):
        with self.assertRaises(FileAccessError):
            self.manager.find("../Outside/secret.txt")

    def test_absolute_system_path_is_refused(self):
        with self.assertRaises(FileAccessError):
            self.manager.ensure_allowed("C:\\Windows")

    def test_unknown_folder_is_refused(self):
        with self.assertRaises(FileAccessError):
            self.manager.folder_by_name("Somewhere Else")

    def test_opening_file(self):
        result = self.manager.open(self.documents / "notes.txt")

        self.assertTrue(result.success)
        self.assertEqual(self.opener.opened, [self.documents / "notes.txt"])

    def test_opening_missing_file(self):
        with self.assertRaises(FileAccessError):
            self.manager.open(self.documents / "missing.txt")


class EditToolTests(unittest.TestCase):
    def test_edit_file_tool_replaces_and_appends(self):
        import tempfile
        from pathlib import Path

        from computer_control.file_toolset import build_file_registry
        from computer_control.files import FileManager
        from tools.executor import ToolExecutor
        from tools.permissions import PermissionPolicy
        from tools.registry import ToolRegistry

        folder = tempfile.TemporaryDirectory()
        base = Path(folder.name)
        documents = base / "Documents"
        documents.mkdir()
        manager = FileManager(allowed_directories=[documents], opener=None)
        registry = ToolRegistry()
        build_file_registry(registry, manager=manager)
        executor = ToolExecutor(
            registry, PermissionPolicy(granted=frozenset({"read_only", "write"}))
        )

        written = executor.execute(
            "write_file",
            {"folder": "Documents", "name": "notes.txt", "content": "old"},
        )
        self.assertTrue(written.ok, written.message)

        edited = executor.execute(
            "edit_file",
            {"folder": "Documents", "name": "notes.txt", "old_text": "old", "new_text": "new"},
        )
        self.assertTrue(edited.ok, edited.message)
        self.assertEqual((documents / "notes.txt").read_text(encoding="utf-8"), "new")

        appended = executor.execute(
            "edit_file",
            {"folder": "Documents", "name": "notes.txt", "old_text": "", "new_text": "!"},
        )
        self.assertTrue(appended.ok, appended.message)
        self.assertEqual((documents / "notes.txt").read_text(encoding="utf-8"), "new!")

        missing = executor.execute(
            "edit_file",
            {"folder": "Documents", "name": "notes.txt", "old_text": "nope", "new_text": "x"},
        )
        self.assertEqual(missing.status, "error")

        folder.cleanup()

    def test_edit_file_tool_refuses_missing_file(self):
        import tempfile
        from pathlib import Path

        from computer_control.file_toolset import build_file_registry
        from computer_control.files import FileManager
        from tools.executor import ToolExecutor
        from tools.permissions import PermissionPolicy
        from tools.registry import ToolRegistry

        folder = tempfile.TemporaryDirectory()
        documents = Path(folder.name) / "Documents"
        documents.mkdir()
        manager = FileManager(allowed_directories=[documents], opener=None)
        registry = ToolRegistry()
        build_file_registry(registry, manager=manager)
        executor = ToolExecutor(
            registry, PermissionPolicy(granted=frozenset({"read_only", "write"}))
        )

        result = executor.execute(
            "edit_file",
            {"folder": "Documents", "name": "missing.txt", "old_text": "a", "new_text": "b"},
        )

        self.assertEqual(result.status, "error")
        self.assertIn("does not exist", result.message)
        folder.cleanup()


class ControlFileWriteGuardTests(unittest.TestCase):
    def test_file_writes_are_not_typing_commands(self):
        from computer_control.control_commands import ControlController

        controller = ControlController()

        for message in (
            "write the file in the documents",
            "write the game in the file and put it in the documents folder",
            "write the snake code to snake.html in Documents",
        ):
            self.assertIsNone(
                controller.handle(message), message
            )

    def test_task_controller_does_not_run_file_writes(self):
        from tasks.controller import TaskController

        controller = TaskController(llm=None)
        reply = controller.handle(
            "make a x o game and put that file in documents"
        )

        self.assertIsNone(reply)

    def test_modification_controller_does_not_hang_on_file_writes(self):
        from development.modification_commands import ModificationController

        controller = ModificationController(llm=None)
        reply = controller.handle(
            "write the game in the file and put it in the documents folder"
        )

        self.assertIsNone(reply)

    def test_typing_still_works(self):
        from computer_control.control_commands import ControlController

        controller = ControlController()
        reply = controller.handle("type hello")

        self.assertIsNotNone(reply)
        self.assertIn("Typed", reply)


class HomeAccessTests(unittest.TestCase):
    def test_home_is_blocked_by_default(self):
        from computer_control.files import FileManager, FileAccessError

        manager = FileManager()

        with self.assertRaises(FileAccessError):
            manager.ensure_allowed(Path.home() / "notes.txt")

    def test_home_can_be_enabled(self):
        from computer_control.files import FileManager
        from config.settings import Settings

        previous = getattr(Settings, "FILE_ALLOW_HOME_DIRECTORY", False)
        Settings.FILE_ALLOW_HOME_DIRECTORY = True

        try:
            manager = FileManager()
            resolved = manager.ensure_allowed(Path.home() / "notes.txt")
            self.assertEqual(resolved, (Path.home() / "notes.txt").resolve())
        finally:
            Settings.FILE_ALLOW_HOME_DIRECTORY = previous

    def test_protected_system_paths_stay_blocked(self):
        from computer_control.files import FileManager, FileAccessError
        from config.settings import Settings

        previous = getattr(Settings, "FILE_ALLOW_HOME_DIRECTORY", False)
        Settings.FILE_ALLOW_HOME_DIRECTORY = True

        try:
            manager = FileManager()

            with self.assertRaises(FileAccessError):
                manager.ensure_allowed(Path("C:/Windows/system32/notepad.exe"))
        finally:
            Settings.FILE_ALLOW_HOME_DIRECTORY = previous


class ParsingTests(unittest.TestCase):
    def test_example_commands(self):
        command = parse_file_command("Find my Python files.")
        self.assertEqual(command["action"], "search")
        self.assertEqual(command["extensions"], ("py",))

        command = parse_file_command("Search for PDF files in Downloads.")
        self.assertEqual(command["action"], "search")
        self.assertEqual(command["extensions"], ("pdf",))
        self.assertEqual(command["folder"], "Downloads")

        command = parse_file_command("Open my Documents folder.")
        self.assertEqual(command["action"], "open")
        self.assertTrue(command["is_folder"])

        command = parse_file_command("Create a folder named AI Projects.")
        self.assertEqual(command["action"], "mkdir")
        self.assertEqual(command["name"], "AI Projects")

        self.assertEqual(
            parse_file_command("Rename this file.")["action"], "rename_missing"
        )
        self.assertEqual(
            parse_file_command("Move this file to another folder.")["action"],
            "move"
        )

    def test_more_commands(self):
        self.assertEqual(
            parse_file_command("Rename notes.txt to todo.txt")["new_name"],
            "todo.txt"
        )
        self.assertEqual(
            parse_file_command("move notes.txt to Downloads")["destination"],
            "Downloads"
        )
        self.assertEqual(
            parse_file_command("copy notes.txt to Documents")["action"],
            "copy"
        )
        self.assertEqual(
            parse_file_command("What's in my Downloads folder?")["action"],
            "list"
        )
        self.assertEqual(
            parse_file_command("How big is notes.txt?")["action"], "info"
        )
        self.assertEqual(
            parse_file_command("When was notes.txt modified?")["action"],
            "info"
        )

    def test_other_sentences_are_not_file_commands(self):
        for text in [
            "What is Python?",
            "How are you?",
            "Open Notepad.",
            "Open YouTube.",
            "Check CPU usage.",
            "",
        ]:
            self.assertIsNone(parse_file_command(text), text)


class WriteTests(FileTestCase):
    def make_controller(self):
        return FileController(manager=self.manager)

    def test_parser_reads_content_and_target(self):
        content = "hello world from the parser test"
        command = parse_file_command(f"write {content} to snake.html in Documents")

        self.assertEqual(command["action"], "write")
        self.assertEqual(command["content"], content)
        self.assertEqual(command["name"], "snake.html")
        self.assertEqual(command["folder"], "Documents")

    def test_parser_keeps_colons_in_the_content(self):
        command = parse_file_command(
            "write the following to notes.txt in Downloads: hello there"
        )

        self.assertIsNone(command)

    def test_parser_ignores_writes_without_content(self):
        self.assertIsNone(parse_file_command("write a poem"))
        self.assertIsNone(parse_file_command("write the following to a file"))

    def test_parser_does_not_intercept_file_only_sentences(self):
        self.assertIsNone(
            parse_file_command("write this file to something.txt")
        )
        self.assertIsNone(parse_file_command("write hello to something.txt"))
        command = parse_file_command(
            "write hello world this is a real message to something.txt"
        )
        self.assertEqual(command["content"], "hello world this is a real message")
        self.assertEqual(command["name"], "something.txt")

    def test_controller_writes_a_new_file(self):
        content = "Hello from the test. This is a longer message."
        reply = self.make_controller().handle(
            f"write {content} to snake.html in Documents"
        )

        self.assertIn("Saved 'snake.html'", reply)
        self.assertEqual(
            (self.documents / "snake.html").read_text(encoding="utf-8"),
            content,
        )

    def test_vague_content_goes_to_the_model(self):
        self.assertIsNone(
            parse_file_command("write the snake code to snake.html in Documents")
        )

    def test_controller_refuses_to_overwrite(self):
        controller = self.make_controller()
        first = "Hello from the test. This is the first message."
        second = "Hello again. This is the second message."
        controller.handle(f"write {first} to snake.html in Documents")

        reply = controller.handle(f"write {second} to snake.html in Documents")

        self.assertIn("already exists", reply)
        self.assertEqual(
            (self.documents / "snake.html").read_text(encoding="utf-8"),
            first,
        )

    def test_controller_refuses_outside_folders(self):
        reply = self.make_controller().handle(
            r"write this secret configuration text to snake.html in C:\Windows"
        )

        self.assertIn("outside", reply.lower())
        self.assertFalse(Path("C:/Windows/snake.html").exists())


class EditTests(FileTestCase):
    def make_controller(self):
        return FileController(manager=self.manager)

    def test_parser_reads_an_edit(self):
        command = parse_file_command(
            "edit notes.txt replace old with new in Documents"
        )

        self.assertEqual(command["action"], "edit")
        self.assertEqual(command["name"], "notes.txt")
        self.assertEqual(command["folder"], "Documents")
        self.assertEqual(command["instruction"], "replace old with new")

    def test_controller_replaces_text(self):
        (self.documents / "notes.txt").write_text("old", encoding="utf-8")
        reply = self.make_controller().handle(
            "edit notes.txt replace old with new in Documents"
        )

        self.assertIn("Updated", reply)
        self.assertEqual(
            (self.documents / "notes.txt").read_text(encoding="utf-8"),
            "new",
        )

    def test_controller_appends_with_add(self):
        (self.documents / "notes.txt").write_text("line1", encoding="utf-8")
        reply = self.make_controller().handle(
            "edit notes.txt add line2 in Documents"
        )

        self.assertIn("Updated", reply)
        self.assertEqual(
            (self.documents / "notes.txt").read_text(encoding="utf-8"),
            "line1line2",
        )

    def test_controller_refuses_to_create_by_editing(self):
        reply = self.make_controller().handle(
            "edit missing.txt replace a with b in Documents"
        )

        self.assertIn("does not exist", reply)
        self.assertFalse((self.documents / "missing.txt").exists())

    def test_controller_refuses_ambiguous_replace(self):
        (self.documents / "notes.txt").write_text("same same", encoding="utf-8")
        reply = self.make_controller().handle(
            "edit notes.txt replace same with new in Documents"
        )

        self.assertIn("appears 2 times", reply)


class ControllerTests(FileTestCase):
    def make_controller(self):
        return FileController(manager=self.manager)

    def test_search_answer(self):
        reply = self.make_controller().handle("Find my Python files.")

        self.assertIn("script.py", reply)

    def test_list_answer(self):
        reply = self.make_controller().handle("What's in my Downloads folder?")

        self.assertIn("data.csv", reply)

    def test_create_folder_answer(self):
        reply = self.make_controller().handle("Create a folder named AI Projects.")

        self.assertIn("AI Projects", reply)
        self.assertTrue((self.documents / "AI Projects").is_dir())

    def test_rename_needs_confirmation(self):
        controller = self.make_controller()

        reply = controller.handle("Rename notes.txt to todo.txt")

        self.assertIn("Say yes to confirm", reply)
        self.assertTrue((self.documents / "notes.txt").exists())

        self.assertEqual(controller.handle("yes"), "Renamed to 'todo.txt'.")
        self.assertTrue((self.documents / "todo.txt").exists())
        self.assertFalse((self.documents / "notes.txt").exists())

    def test_rename_can_be_cancelled(self):
        controller = self.make_controller()

        controller.handle("Rename notes.txt to todo.txt")
        reply = controller.handle("no")

        self.assertEqual(reply, "Okay, I cancelled that.")
        self.assertTrue((self.documents / "notes.txt").exists())

    def test_move_needs_confirmation(self):
        controller = self.make_controller()

        reply = controller.handle("Move notes.txt to Downloads")

        self.assertIn("Say yes to confirm", reply)
        self.assertTrue((self.documents / "notes.txt").exists())

        controller.handle("yes")

        self.assertTrue((self.downloads / "notes.txt").exists())
        self.assertFalse((self.documents / "notes.txt").exists())

    def test_copy_is_immediate_and_never_overwrites(self):
        controller = self.make_controller()

        self.assertIn("Copied", controller.handle("Copy notes.txt to Downloads"))
        self.assertTrue((self.downloads / "notes.txt").exists())

        second = controller.handle("Copy notes.txt to Downloads")

        self.assertIn("already exists", second)

    def test_outside_folder_is_refused(self):
        reply = self.make_controller().handle("Find files in C:\\Windows")

        self.assertIn("outside the folders", reply)

    def test_vague_file_name_asks_for_details(self):
        reply = self.make_controller().handle("Rename this file.")

        self.assertIn("rename report.txt to final.txt", reply)

    def test_info_answer(self):
        controller = self.make_controller()

        size_reply = controller.handle("How big is notes.txt?")
        self.assertEqual(size_reply, "notes.txt is 5 bytes.")

        date_reply = controller.handle("When was notes.txt modified?")
        self.assertIn("was last modified on", date_reply)

    def test_open_folder_uses_opener(self):
        controller = self.make_controller()

        reply = controller.handle("Open my Documents folder.")

        self.assertEqual(reply, "Opening Documents.")
        self.assertEqual(self.opener.opened, [self.documents])


class JarvisIntegrationTests(FileTestCase):
    def make_jarvis(self):
        jarvis = JARVIS(files=FileController(manager=self.manager))
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "The answer."
        return jarvis

    def test_file_commands_skip_the_llm(self):
        jarvis = self.make_jarvis()

        self.assertIn("script.py", jarvis.ask("Find my Python files."))
        jarvis.llm.generate.assert_not_called()

    def test_normal_questions_reach_the_llm(self):
        jarvis = self.make_jarvis()

        self.assertEqual(jarvis.ask("What is Python?"), "The answer.")
        jarvis.llm.generate.assert_called_once()

    def test_file_reply_is_kept_in_the_conversation(self):
        jarvis = self.make_jarvis()

        jarvis.ask("Find my Python files.")

        self.assertEqual(len(jarvis.conversation), 3)

    def test_plain_answer_cannot_claim_a_file_action(self):
        from app.assistant import HONEST_ACTION_REPLY

        jarvis = self.make_jarvis()
        jarvis.tool_system = None
        jarvis.llm.generate.return_value = (
            "Created file C:\\temp\\main.rs with content:\n```rust\n"
            "fn main() {}\n```\nThe file is ready."
        )

        reply = jarvis.ask("all good")

        self.assertEqual(reply, HONEST_ACTION_REPLY)
        self.assertIn("have not done that", reply.lower())

    def test_make_a_file_is_not_read_as_a_folder_command(self):
        from computer_control.file_commands import parse_file_command

        self.assertIsNone(
            parse_file_command("make a main.rs file in rust folder")
        )

    def test_oppen_typo_is_an_open_command(self):
        from computer_control.file_commands import parse_file_command

        command = parse_file_command("oppen that folder")

        self.assertIsNotNone(command)
        self.assertEqual(command["action"], "open")

    def test_a_file_request_opens_the_tool_gate(self):
        from app.assistant import tools_gate

        self.assertTrue(
            tools_gate("make a x o game and put that file in documents")
        )
        self.assertFalse(tools_gate("what is Python?"))

    def test_open_that_folder_uses_the_last_path(self):
        jarvis = self.make_jarvis()
        jarvis.ask(f"my folder is {self.documents}")

        reply = jarvis.ask("oppen that folder")

        self.assertEqual(reply, "Opening Documents.")
        self.assertEqual(self.opener.opened[-1], self.documents)


class SettingsTests(unittest.TestCase):
    def test_allowed_directories_are_configured(self):
        from config.settings import Settings

        self.assertTrue(Settings.FILE_ALLOWED_DIRECTORIES)

        for directory in Settings.FILE_ALLOWED_DIRECTORIES:
            self.assertTrue(Path(directory).is_absolute(), directory)

        self.assertGreater(Settings.FILE_SEARCH_MAX_RESULTS, 0)
        self.assertGreater(Settings.FILE_SEARCH_MAX_DEPTH, 0)


if __name__ == "__main__":
    unittest.main()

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

    def test_conversation_history_only_gets_normal_turns(self):
        jarvis = self.make_jarvis()

        jarvis.ask("Find my Python files.")

        self.assertEqual(len(jarvis.conversation), 1)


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

"""
Application discovery tests.

No program is started here: the discovery only reads the disk, the
registry and the shortcut files. Tests use fake files in a temp folder.
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from computer_control import app_directory
from config.applications import Application, ApplicationRegistry


class FakeFileTest(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.exe = self.dir / "plain.exe"
        self.exe.write_bytes(b"")

    def tearDown(self):
        self.temp.cleanup()

    def test_quoted_strips_icon_suffix(self):
        value = '"C:/x/My App.exe",0'
        self.assertEqual(app_directory._quoted(value), 'C:/x/My App.exe')

    def test_program_file_from_quoted_path(self):
        path = app_directory._program_file('"%s"' % self.exe)
        self.assertEqual(path, self.exe)

    def test_program_file_from_unquoted_path(self):
        path = app_directory._program_file(str(self.exe))
        self.assertEqual(path, self.exe)

    def test_program_file_from_command_line(self):
        path = app_directory._program_file("%s --arg" % self.exe)
        self.assertEqual(path, self.exe)

    def test_program_file_from_path_with_spaces(self):
        spaced = self.dir / "My App.exe"
        spaced.write_bytes(b"")
        path = app_directory._program_file('"%s"' % spaced)
        self.assertEqual(path, spaced)

    def test_program_file_rejects_missing_file(self):
        path = app_directory._program_file("C:/no/such/file.exe")
        self.assertIsNone(path)

    def test_program_file_rejects_uninstaller(self):
        uninstaller = self.dir / "unins000.exe"
        uninstaller.write_bytes(b"")
        path = app_directory._program_file(str(uninstaller))
        self.assertIsNone(path)

    def test_program_file_rejects_non_program_file(self):
        text = self.dir / "notes.txt"
        text.write_text("hello")
        path = app_directory._program_file(str(text))
        self.assertIsNone(path)

    def test_skip_name_patterns(self):
        for pattern in app_directory.SKIP_NAME_PATTERNS:
            self.assertTrue(pattern.match("Google Update"))


class DirectoryTest(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        exe = Path(temp.name) / "My App.exe"
        exe.write_bytes(b"")
        self.exe = exe

    def test_directory_finds_injected_app(self):
        entry = Application(
            key="my app",
            name="My App",
            executable=str(self.exe),
        )
        directory = app_directory.ApplicationDirectory({"my app": entry})
        found = directory.get("my app")
        self.assertIsNotNone(found)
        self.assertIsNone(directory.get("no such app"))

    def test_registry_finds_app_by_name(self):
        registry = ApplicationRegistry({
            "my app": Application(
                key="my app", name="My App",
                executable=str(self.exe),
            ),
        })
        self.assertIsNotNone(registry.get("my app"))


if __name__ == "__main__":
    unittest.main()

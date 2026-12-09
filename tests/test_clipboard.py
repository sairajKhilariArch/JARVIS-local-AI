"""
Clipboard tests.

A fake backend stands in for the real clipboard, so the user's clipboard is
never read, written or cleared. Saved files go to temporary directories only.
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
from computer_control.clipboard import (
    EMPTY,
    TEXT,
    UNSUPPORTED,
    ClipboardBackend,
    ClipboardManager,
)
from computer_control.clipboard_commands import (
    ClipboardController,
    parse_clipboard_command,
)
from computer_control.file_commands import FileController
from computer_control.files import FileManager


class FakeClipboard(ClipboardBackend):
    """An in-memory clipboard: nothing touches the real one."""

    def __init__(self, text="", kind=None):
        self.text = text
        self.kind = kind
        self.writes = []
        self.clears = 0

    def read(self):
        if self.kind is not None:
            return self.kind, ""

        if self.text:
            return TEXT, self.text

        return EMPTY, ""

    def write(self, text):
        self.writes.append(text)
        self.text = text

    def clear(self):
        self.clears += 1
        self.text = ""


class ClipboardTestCase(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

        self.base = Path(self.folder.name)
        self.documents = self.base / "Documents"
        self.downloads = self.base / "Downloads"
        self.outside = self.base / "Outside"

        for directory in (self.documents, self.downloads, self.outside):
            directory.mkdir()

        self.files = FileManager(
            allowed_directories=[self.documents, self.downloads]
        )

    def make_controller(self, clipboard):
        return ClipboardController(clipboard=clipboard, files=self.files)


class ReadingTests(ClipboardTestCase):

    def test_read_text(self):
        controller = self.make_controller(
            ClipboardManager(backend=FakeClipboard("hello from the clipboard"))
        )

        reply = controller.handle("What's on my clipboard?")

        self.assertEqual(
            reply, "Your clipboard contains: hello from the clipboard"
        )

    def test_read_variations(self):
        for text in [
            "read my clipboard",
            "read clipboard",
            "show me my clipboard",
            "show the clipboard text",
            "what is in my clipboard",
            "clipboard",
        ]:
            backend = FakeClipboard("abc")
            reply = self.make_controller(
                ClipboardManager(backend=backend)
            ).handle(text)

            self.assertIn("abc", reply, text)

    def test_empty_clipboard(self):
        controller = self.make_controller(
            ClipboardManager(backend=FakeClipboard())
        )

        self.assertEqual(
            controller.handle("read my clipboard"), "Your clipboard is empty."
        )

    def test_whitespace_only_clipboard_is_empty(self):
        controller = self.make_controller(
            ClipboardManager(backend=FakeClipboard("   \n  "))
        )

        self.assertEqual(
            controller.handle("read my clipboard"), "Your clipboard is empty."
        )

    def test_unsupported_content(self):
        controller = self.make_controller(
            ClipboardManager(backend=FakeClipboard(kind=UNSUPPORTED))
        )

        reply = controller.handle("read my clipboard")

        self.assertIn("picture or files, not text", reply)

    def test_long_text_is_shortened(self):
        manager = ClipboardManager(
            backend=FakeClipboard("x" * 50), max_chars=10
        )

        reply = self.make_controller(manager).handle("read my clipboard")

        self.assertTrue(reply.endswith("..."))
        self.assertLess(len(reply), 60)

    def test_clipboard_text_is_not_executed_or_saved(self):
        dangerous = "import os; os.remove('everything')"
        controller = self.make_controller(
            ClipboardManager(backend=FakeClipboard(dangerous))
        )

        reply = controller.handle("read my clipboard")

        self.assertIn(dangerous, reply)
        self.assertEqual(list(self.documents.iterdir()), [])
        self.assertEqual(list(self.downloads.iterdir()), [])


class CopyingTests(ClipboardTestCase):

    def test_copy_text(self):
        backend = FakeClipboard()
        controller = self.make_controller(ClipboardManager(backend=backend))

        reply = controller.handle("Copy hello world to my clipboard")

        self.assertEqual(backend.writes, ["hello world"])
        self.assertEqual(reply, "Copied 11 characters to your clipboard.")

    def test_copy_variations(self):
        for text in (
            "copy meeting at four on the clipboard",
            "put buy milk in my clipboard",
            "set my clipboard to buy milk",
            'copy "quoted text" to the clipboard',
        ):
            backend = FakeClipboard()
            self.make_controller(
                ClipboardManager(backend=backend)
            ).handle(text)

            self.assertTrue(backend.writes, text)

    def test_copy_without_text_asks(self):
        backend = FakeClipboard()
        controller = self.make_controller(ClipboardManager(backend=backend))

        reply = controller.handle("copy to my clipboard")

        self.assertIn("What should I copy", reply)
        self.assertEqual(backend.writes, [])


class ClearTests(ClipboardTestCase):

    def test_clear_needs_confirmation(self):
        backend = FakeClipboard("something private")
        controller = self.make_controller(ClipboardManager(backend=backend))

        reply = controller.handle("Clear my clipboard")

        self.assertEqual(reply, "Clear your clipboard? Say yes to confirm.")
        self.assertEqual(backend.clears, 0)
        self.assertEqual(backend.text, "something private")

    def test_clear_after_yes(self):
        backend = FakeClipboard("something private")
        controller = self.make_controller(ClipboardManager(backend=backend))

        controller.handle("clear my clipboard")
        reply = controller.handle("yes")

        self.assertEqual(reply, "Cleared your clipboard.")
        self.assertEqual(backend.clears, 1)
        self.assertEqual(backend.text, "")

    def test_clear_can_be_cancelled(self):
        backend = FakeClipboard("something private")
        controller = self.make_controller(ClipboardManager(backend=backend))

        controller.handle("empty the clipboard")
        reply = controller.handle("no")

        self.assertEqual(reply, "Okay, I cancelled that.")
        self.assertEqual(backend.clears, 0)
        self.assertEqual(backend.text, "something private")

    def test_unrelated_message_does_not_confirm(self):
        backend = FakeClipboard("keep me")
        controller = self.make_controller(ClipboardManager(backend=backend))

        controller.handle("clear my clipboard")
        reply = controller.handle("what is the weather")

        self.assertIsNone(reply)
        self.assertEqual(backend.clears, 0)


class SavingTests(ClipboardTestCase):

    def test_save_to_named_file_in_folder(self):
        backend = FakeClipboard("save this text")
        controller = self.make_controller(ClipboardManager(backend=backend))

        reply = controller.handle("save my clipboard to notes.txt in Downloads")

        saved = self.downloads / "notes.txt"

        self.assertTrue(saved.exists())
        self.assertEqual(saved.read_text(encoding="utf-8"), "save this text")
        self.assertEqual(
            reply, "Saved your clipboard to notes.txt in Downloads."
        )

    def test_save_inside_a_folder(self):
        backend = FakeClipboard("hello")
        controller = self.make_controller(ClipboardManager(backend=backend))

        controller.handle("save my clipboard in Documents")

        saved = list(self.documents.glob("clipboard-*.txt"))

        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_text(encoding="utf-8"), "hello")

    def test_save_with_name_only(self):
        backend = FakeClipboard("named text")
        controller = self.make_controller(ClipboardManager(backend=backend))

        controller.handle("save my clipboard as quick.txt")

        self.assertEqual(
            (self.documents / "quick.txt").read_text(encoding="utf-8"),
            "named text",
        )

    def test_save_without_extension_adds_txt(self):
        backend = FakeClipboard("hello")
        controller = self.make_controller(ClipboardManager(backend=backend))

        controller.handle("save my clipboard as quick")

        self.assertTrue((self.documents / "quick.txt").exists())

    def test_save_refuses_to_overwrite(self):
        (self.documents / "notes.txt").write_text("old", encoding="utf-8")

        backend = FakeClipboard("new text")
        controller = self.make_controller(ClipboardManager(backend=backend))

        reply = controller.handle("save my clipboard to notes.txt")

        self.assertIn("already exists", reply)
        self.assertEqual(
            (self.documents / "notes.txt").read_text(encoding="utf-8"), "old"
        )

    def test_save_outside_allowed_folders_is_refused(self):
        backend = FakeClipboard("secret")
        controller = self.make_controller(ClipboardManager(backend=backend))

        reply = controller.handle(
            f"save my clipboard to {self.outside / 'leak.txt'}"
        )

        self.assertIn("outside the folders", reply)
        self.assertFalse((self.outside / "leak.txt").exists())

    def test_save_empty_clipboard(self):
        controller = self.make_controller(
            ClipboardManager(backend=FakeClipboard())
        )

        reply = controller.handle("save my clipboard to notes.txt")

        self.assertIn("nothing to save", reply)
        self.assertEqual(list(self.documents.iterdir()), [])

    def test_reading_or_copying_never_saves_a_file(self):
        controller = self.make_controller(
            ClipboardManager(backend=FakeClipboard("some text"))
        )

        controller.handle("read my clipboard")
        controller.handle("copy something to my clipboard")

        self.assertEqual(list(self.documents.iterdir()), [])
        self.assertEqual(list(self.downloads.iterdir()), [])


class ParsingTests(unittest.TestCase):

    def test_clipboard_commands_parse(self):
        self.assertEqual(
            parse_clipboard_command("read my clipboard")["action"], "read"
        )
        self.assertEqual(
            parse_clipboard_command("clear the clipboard")["action"], "clear"
        )
        self.assertEqual(
            parse_clipboard_command("copy hello to clipboard")["action"], "copy"
        )
        self.assertEqual(
            parse_clipboard_command("save my clipboard")["action"], "save"
        )

    def test_other_sentences_are_not_clipboard_commands(self):
        for text in [
            "What is Python?",
            "copy notes.txt to Downloads",
            "Find my PDF files.",
            "Open my Documents folder.",
            "",
        ]:
            self.assertIsNone(parse_clipboard_command(text), text)


class JarvisIntegrationTests(ClipboardTestCase):

    def make_jarvis(self, backend):
        jarvis = JARVIS(
            files=FileController(manager=self.files),
            clipboard=ClipboardController(
                clipboard=ClipboardManager(backend=backend),
                files=self.files,
            ),
        )
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "The answer."
        return jarvis

    def test_clipboard_commands_skip_the_llm(self):
        jarvis = self.make_jarvis(FakeClipboard("local text"))

        reply = jarvis.ask("read my clipboard")

        self.assertIn("local text", reply)
        jarvis.llm.generate.assert_not_called()
        # The turn is kept for the next question.
        self.assertEqual(len(jarvis.conversation), 3)

    def test_normal_questions_still_reach_the_llm(self):
        jarvis = self.make_jarvis(FakeClipboard("unused"))

        self.assertEqual(jarvis.ask("What is Python?"), "The answer.")
        jarvis.llm.generate.assert_called_once()

    def test_file_commands_still_work(self):
        jarvis = JARVIS(files=FileController(manager=self.files), clipboard=ClipboardController(
            clipboard=ClipboardManager(backend=FakeClipboard()),
            files=self.files,
        ))
        jarvis.llm = MagicMock()

        reply = jarvis.ask("Copy notes.txt to Downloads")

        # No such file exists here, so the file controller answers instead of
        # the clipboard controller treating it as clipboard text.
        self.assertIn("notes.txt", reply)
        self.assertNotIn("clipboard", reply.lower())
        self.assertEqual(jarvis.llm.generate.call_count, 0)


class SettingsTests(unittest.TestCase):

    def test_clipboard_settings_exist(self):
        from config.settings import Settings

        self.assertGreater(Settings.CLIPBOARD_MAX_CHARS, 0)
        self.assertTrue(Settings.CLIPBOARD_SAVE_FILENAME)
        self.assertIsInstance(Settings.CLIPBOARD_ENABLED, bool)


if __name__ == "__main__":
    unittest.main()

"""
PySide6 GUI tests.

These run with the offscreen Qt platform. They do not open a real window,
touch the microphone, play audio or call LM Studio.
"""

import os
import queue
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QMessageBox,
)

import app.main as entry_point
from app.text_ui import TextUI
from app.ui.prefs import Preferences
from app.ui.qt_render import render_markdown
from app.ui.qt_settings import FolderPathDialog, QtSettingsDialog
from app.ui.qt_window import QtJarvisWindow
from app.ui.store import ConversationStore
from app.ui.services import DesktopService
from computer_control.folder_access import FolderAccessStore


APP = QApplication.instance() or QApplication([])


class FakeAssistant:
    def __init__(self, answer="Hi **JARVIS**.\n\n```python\nprint(1)\n```"):
        self.answer = answer
        self.conversation = [{"role": "system", "content": "system"}]
        self.language = "en"
        self.tool_system = SimpleNamespace(
            audit=SimpleNamespace(records=[])
        )

    def ask(self, message):
        self.conversation.append({"role": "user", "content": message})
        self.conversation.append(
            {"role": "assistant", "content": self.answer}
        )
        return self.answer

    def reset(self):
        self.conversation = [{"role": "system", "content": "system"}]


class FakeVoice:
    recording = False
    speaking = False

    def status(self):
        return {"whisper": True, "piper": True}

    def speak(self, text, language=None):
        return True

    def stop_speaking(self):
        return False

    def stop_all(self):
        pass

    def start_recording(self):
        return True

    def stop_recording(self):
        pass


class FakeWake:
    def start(self):
        return True

    def stop(self):
        return True


class FakeMessage:
    def __init__(self, role, text):
        self.role = role
        self.text = text


class FakeChat:
    def __init__(self):
        self.messages = []

    def send(self, text):
        self.messages.append(FakeMessage("user", text))
        self.messages.append(FakeMessage("assistant", "Fake reply"))
        return "Fake reply"

    def reset(self):
        self.messages = []


def pump(window=None, timeout=4.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if window is not None and not window.busy:
            return True
        time.sleep(0.01)
    return False


class QtWindowTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

        self.store = ConversationStore(
            path=Path(self.folder.name) / "chats.json"
        )
        row = self.store.new("Test chat")
        self.store.append(row["id"], "user", "Hello")
        self.store.append(
            row["id"],
            "assistant",
            "Hi **JARVIS**.\n\n```python\nprint(1)\n```",
        )

        self.access = FolderAccessStore(
            path=Path(self.folder.name) / "access.db"
        )
        allowed = Path(self.folder.name) / "Allowed"
        allowed.mkdir()
        self.access.add(str(allowed), can_read=True, can_modify=True)

        self.service = DesktopService(
            assistant=FakeAssistant(),
            store=self.store,
            events=queue.Queue(),
            folder_access=self.access,
        )
        self.prefs = Preferences(
            path=Path(self.folder.name) / "prefs.json"
        )
        self.window = QtJarvisWindow(
            service=self.service,
            voice=FakeVoice(),
            wake=FakeWake(),
            prefs=self.prefs,
        )
        self.window.events = self.service.events
        self.window.show()
        QApplication.processEvents()
        self.window._status_timer.stop()

    def tearDown(self):
        try:
            self.window.close()
            QApplication.processEvents()
        except Exception:
            pass

    def labels(self):
        from PySide6.QtWidgets import QLabel

        return [
            label.text()
            for label in self.window.chat_view.container.findChildren(QLabel)
        ]

    def test_window_renders_history_and_accepts_a_message(self):
        text = "\n".join(self.labels())
        self.assertIn("JARVIS", text)
        self.assertIn("print(", text)

        self.window.input.setPlainText("hello from Qt")
        self.window.send_text()
        self.assertTrue(pump(self.window))

        text = "\n".join(self.labels())
        self.assertIn("hello from Qt", text)
        self.assertFalse(self.window.busy)

    def test_theme_and_panel_toggles(self):
        self.window.set_theme("blue")
        QApplication.processEvents()
        self.assertEqual(self.window.colors["name"], "Electric blue")

        self.window.toggle_sidebar()
        self.assertFalse(self.window.sidebar.isVisible())
        self.assertFalse(self.prefs.get("sidebar"))

        self.window.toggle_sidebar()
        self.assertTrue(self.window.sidebar.isVisible())

        self.window.toggle_right_panel()
        self.assertFalse(self.window.activity_panel.isVisible())
        self.window.toggle_right_panel()
        self.assertTrue(self.window.activity_panel.isVisible())

    def test_settings_access_add_edit_remove(self):
        dialog = QtSettingsDialog(self.window, access_store=self.access)
        dialog.show()
        QApplication.processEvents()
        dialog.nav.setCurrentRow(4)
        QApplication.processEvents()

        before = dialog.access_table.rowCount()
        self.assertGreater(before, 0)

        new_folder = Path(self.folder.name) / "Added By Test"
        new_folder.mkdir(exist_ok=True)
        dialog.access_path_var.setText(str(new_folder))
        dialog._add_folder()
        QApplication.processEvents()
        self.assertEqual(dialog.access_table.rowCount(), before + 1)

        renamed = Path(self.folder.name) / "Renamed By Test"
        renamed.mkdir(exist_ok=True)
        with patch.object(
            FolderPathDialog,
            "exec",
            return_value=QDialog.DialogCode.Accepted,
        ), patch.object(
            FolderPathDialog, "path", return_value=str(renamed)
        ):
            dialog._edit_selected_path()
        QApplication.processEvents()
        self.assertEqual(dialog.access_table.rowCount(), before + 1)

        with patch(
            "app.ui.qt_settings.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            dialog._remove_selected()
        QApplication.processEvents()
        self.assertEqual(dialog.access_table.rowCount(), before)

        dialog.accept()
        dialog.deleteLater()
        QApplication.processEvents()

    def test_permissions_persist(self):
        dialog = QtSettingsDialog(self.window, access_store=self.access)
        dialog.show()
        QApplication.processEvents()
        dialog.nav.setCurrentRow(4)
        QApplication.processEvents()

        dialog.access_table.setCurrentCell(0, 0)
        modify = dialog.access_table.cellWidget(0, 2)
        self.assertIsInstance(modify, QCheckBox)
        self.assertTrue(modify.isChecked())
        modify.setChecked(False)
        QApplication.processEvents()

        entry = self.access.get(str(Path(self.folder.name) / "Allowed"))
        self.assertIsNotNone(entry)
        self.assertFalse(entry.can_modify)
        self.assertTrue(entry.can_read)

        dialog.accept()
        dialog.deleteLater()
        QApplication.processEvents()

    def test_text_ui_sends_and_resets(self):
        chat = FakeChat()
        window = TextUI(chat=chat)
        window.show()
        QApplication.processEvents()

        window.entry.setPlainText("hello text")
        window.send()
        self.assertTrue(pump(window))

        log = window.chat_box.toPlainText()
        self.assertIn("hello text", log)
        self.assertIn("Fake reply", log)

        window.new_conversation()
        self.assertIn("New conversation started", window.chat_box.toPlainText())
        window._poll_timer.stop()
        window.close()


class EntryPointTests(unittest.TestCase):
    def test_main_creates_qt_before_pyautogui_check(self):
        source = Path(entry_point.__file__).read_text(encoding="utf-8")
        main_source = source[source.index("def main():"):]
        qt_index = main_source.index("QApplication.instance()")
        check_index = main_source.index("check_dependencies()")
        self.assertLess(qt_index, check_index)


class RenderTests(unittest.TestCase):
    def test_markdown_includes_code_and_inline_formatting(self):
        colors = {
            "text": "#eaf2ff",
            "muted": "#8a9bb4",
            "subtle": "#5f7189",
            "accent": "#2fd8ff",
            "warning": "#f4bc55",
            "error": "#ff7186",
            "card": "#111c30",
            "card_hover": "#16243c",
            "border": "#1d2d46",
            "panel_alt": "#0d1728",
        }
        html = render_markdown(
            "## Title\n\nThis is **bold** and `code`.\n\n- one\n- two\n\n"
            "```python\nprint(1)\n```",
            colors,
        )

        self.assertIn("<b>bold</b>", html)
        self.assertIn("<pre", html)
        self.assertIn("print(", html)


if __name__ == "__main__":
    unittest.main()
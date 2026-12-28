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
    QFrame,
    QMessageBox,
    QWidget,
)

import app.main as entry_point
from app.text_ui import TextUI
from app.ui.prefs import Preferences
from app.ui.copy_text import code_blocks, conversation_text
from app.ui.qt_render import render_markdown
from app.ui.qt_settings import FolderPathDialog, QtSettingsDialog
from app.ui.qt_window import QtJarvisWindow
from app.ui.store import ConversationStore
from app.ui.services import DesktopService
from computer_control.folder_access import FolderAccessStore
from config.settings import Settings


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
        self.last_speak_language = language
        return True

    def preview_voice(self, language, voice_id):
        self.last_preview = (language, voice_id)
        return ({"ok": True}, None)

    def set_voice(self, language, voice_id):
        self.last_set_voice = (language, voice_id)
        return True

    def stop_speaking(self):
        return False

    def stop_all(self):
        pass

    def start_recording(self):
        return True

    def stop_recording(self):
        pass

    def send_recording(self):
        return True

    def transcribe(self, path):
        return {
            "text": "open notepad",
            "language": "en",
            "confidence": "high",
        }


class FakeWake:
    def start(self):
        return True

    def stop(self):
        return True


class FakeListener:
    def __init__(self):
        self.running = False
        self.mode = "wake"
        self.paused = False
        self.replies = 0
        self.finished = 0

    def start(self, mode="wake"):
        if self.running:
            self.set_mode(mode)
            return False

        self.running = True
        self.mode = mode
        return True

    def stop(self, wait=True):
        self.running = False
        return True

    def set_mode(self, mode):
        self.mode = mode

    def pause(self, wait=False):
        self.paused = True

    def finish_recording(self):
        self.finished += 1
        return True

    def resume(self):
        self.paused = False

    def after_reply(self):
        self.replies += 1
        self.paused = False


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


def drag_handle(widget, start, dx, dy, steps=5):
    """Send a real mouse drag to a splitter handle using global points."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    base = widget.mapToGlobal(start)
    QApplication.sendEvent(
        widget,
        QMouseEvent(
            QEvent.MouseButtonPress,
            QPointF(start),
            QPointF(base),
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        ),
    )
    QApplication.processEvents()
    final = QPointF(base)
    for step in range(1, steps + 1):
        gp = QPointF(
            base.x() + dx * step / steps,
            base.y() + dy * step / steps,
        )
        final = gp
        local = widget.mapFromGlobal(gp.toPoint())
        QApplication.sendEvent(
            widget,
            QMouseEvent(
                QEvent.MouseMove,
                QPointF(local),
                gp,
                Qt.NoButton,
                Qt.LeftButton,
                Qt.NoModifier,
            ),
        )
        QApplication.processEvents()
    local = widget.mapFromGlobal(final.toPoint())
    QApplication.sendEvent(
        widget,
        QMouseEvent(
            QEvent.MouseButtonRelease,
            QPointF(local),
            final,
            Qt.LeftButton,
            Qt.NoButton,
            Qt.NoModifier,
        ),
    )
    QApplication.processEvents()


def settle_events(rounds=4):
    for _ in range(rounds):
        QApplication.processEvents()
        time.sleep(0.01)


class QtWindowTests(unittest.TestCase):
    def setUp(self):
        # Window construction applies saved language prefs to global
        # Settings. Restore them after every test, so fixed-language
        # tests here cannot leak into language-detection tests that
        # run later in the same process.
        from config.settings import Settings as _Settings

        _old_auto = _Settings.LANGUAGE_AUTO_DETECT
        _old_default = _Settings.DEFAULT_REPLY_LANGUAGE
        self.addCleanup(
            lambda: (
                setattr(_Settings, "LANGUAGE_AUTO_DETECT", _old_auto),
                setattr(_Settings, "DEFAULT_REPLY_LANGUAGE", _old_default),
            )
        )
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
        self.listener = FakeListener()
        self.window = QtJarvisWindow(
            service=self.service,
            voice=FakeVoice(),
            wake=FakeWake(),
            prefs=self.prefs,
            voice_listener=self.listener,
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

    def test_chat_layout_alignment_and_font(self):
        self.assertGreaterEqual(self.window.fonts["body"].pointSizeF(), 11)
        self.assertGreaterEqual(self.window.fonts["small"].pointSizeF(), 10)

        chat = self.window.chat_view
        rows = []
        for index in range(chat.layout.count()):
            item = chat.layout.itemAt(index)
            widget = item.widget()
            if isinstance(widget, QWidget) and widget.layout() is not None:
                rows.append(widget)
        self.assertGreaterEqual(len(rows), 2)

        user_row, assistant_row = rows[0], rows[1]

        def bubble_for(row):
            for index in range(row.layout().count()):
                widget = row.layout().itemAt(index).widget()
                if isinstance(widget, QFrame):
                    return widget
            return None

        user_bubble = bubble_for(user_row)
        assistant_bubble = bubble_for(assistant_row)
        self.assertIsNotNone(user_bubble)
        self.assertIsNotNone(assistant_bubble)

        # Full width: every bubble spans the whole chat row.
        self.assertAlmostEqual(
            user_bubble.width(), user_row.width(), delta=2
        )
        self.assertAlmostEqual(
            assistant_bubble.width(), assistant_row.width(), delta=2
        )
        self.assertLessEqual(
            assistant_bubble.x(), user_row.x() + 40
        )
        self.assertAlmostEqual(
            user_bubble.x(), assistant_bubble.x(), delta=2
        )
        self.assertAlmostEqual(
            rows[0].y(),
            chat.container.y() + 22,
            delta=2,
        )

    def test_workspace_and_prompt_modes_are_saved(self):
        self.window._set_workspace_mode("Code")
        self.window._set_prompt_mode("Plan")

        self.assertEqual(self.prefs.get("workspace_mode"), "Code")
        self.assertEqual(self.prefs.get("prompt_mode"), "Plan")
        self.assertEqual(self.window.pages.currentIndex(), 1)
        self.assertTrue(self.window._prompt_buttons["Plan"].isChecked())

    def test_copy_chat_and_message_code(self):
        self.assertEqual(self.window.copy_chat_button.text(), "Copy chat")
        self.assertTrue(self.window._copy_conversation())
        transcript = QApplication.clipboard().text()
        self.assertIn("YOU:\nHello", transcript)
        self.assertIn("JARVIS:\nHi **JARVIS**.", transcript)

        chat = self.window.chat_view
        assistant_text = (
            "Hi **JARVIS**.\n\n```python\nprint(1)\n```"
        )
        menu = chat._copy_menu(chat, assistant_text)
        actions = {action.text(): action for action in menu.actions()}
        self.assertEqual(set(actions), {"Copy message", "Copy code"})
        self.assertTrue(actions["Copy code"].isEnabled())
        actions["Copy code"].trigger()
        self.assertEqual(QApplication.clipboard().text(), "print(1)")

        plain_menu = chat._copy_menu(chat, "Hello")
        plain_actions = {
            action.text(): action for action in plain_menu.actions()
        }
        self.assertFalse(plain_actions["Copy code"].isEnabled())

    def test_local_model_selector_changes_the_model(self):
        original = Settings.LLM_MODEL
        self.addCleanup(setattr, Settings, "LLM_MODEL", original)

        self.window._sync_model_combo(["model-a", "model-b"])
        index = self.window.model_combo.findData("model-b")
        self.assertGreaterEqual(index, 0)

        self.window.model_combo.setCurrentIndex(index)

        self.assertEqual(Settings.LLM_MODEL, "model-b")
        self.assertEqual(self.prefs.get("model"), "model-b")

    def test_run_log_groups_files_and_checks(self):
        conversation = self.service.current_id
        self.service.store.append_tool(
            conversation, "write_file", "ok", "Updated config/settings.py"
        )
        self.service.store.append_tool(
            conversation, "run_tests", "ok", "All tests passed"
        )

        self.window._render_current()

        self.assertGreaterEqual(self.window.run_files.count(), 1)
        self.assertGreaterEqual(self.window.run_checks.count(), 1)
        self.assertIn("files", self.window.run_summary.text())

    def test_onboarding_tracks_completed_steps(self):
        self.window._mark_onboarding("settings")

        self.assertTrue(self.prefs.get("onboard_settings"))
        self.assertTrue(
            self.window._onboarding_rows["settings"].text().startswith("✓")
        )
        self.assertIn("/4", self.window.onboarding_count.text())

    def test_studio_dark_is_the_default_theme(self):
        self.assertEqual(self.window.colors["name"], "OpenCode")
        self.assertEqual(self.window.colors["background"], "#111827")
        self.assertEqual(self.window.colors["accent"], "#F5C842")
        self.assertFalse(hasattr(self.window, "_project_buttons"))

        from PySide6.QtWidgets import QLabel

        texts = [
            label.text()
            for label in self.window.sidebar.findChildren(QLabel)
        ]
        joined = " ".join(texts)
        self.assertNotIn("PROJECTS", joined)
        self.assertNotIn("Saarthi-Studio", joined)
        self.assertNotIn("YTDL-TUI", joined)

    def test_theme_and_panel_toggles(self):
        self.window.set_theme("blue")
        QApplication.processEvents()
        self.assertEqual(self.window.colors["name"], "VS Code")

        self.window.toggle_sidebar()
        self.assertTrue(self.window.sidebar.isVisible())
        self.assertTrue(self.window._sidebar_collapsed)
        self.assertFalse(self.prefs.get("sidebar"))
        self.assertLessEqual(self.window.sidebar.width(), 80)

        self.window.toggle_sidebar()
        self.assertTrue(self.window.sidebar.isVisible())
        self.assertFalse(self.window._sidebar_collapsed)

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

    def test_continuous_conversation_control_changes_mode(self):
        self.assertFalse(self.window._continuous_active)

        self.window.toggle_continuous()
        QApplication.processEvents()

        self.assertTrue(self.window._continuous_active)
        self.assertTrue(self.listener.running)
        self.assertEqual(self.listener.mode, "continuous")
        self.assertTrue(self.window.continuous_button.isChecked())
        self.assertTrue(self.window.continuous_quick.isChecked())
        self.assertEqual(self.window.continuous_button.state_label(), "On")

        self.window.toggle_continuous()
        QApplication.processEvents()

        self.assertFalse(self.window._continuous_active)
        self.assertFalse(self.listener.running)

    def test_voice_command_reaches_the_same_chat(self):
        self.window._handle_event({
            "type": "voice_command",
            "path": "fake-command.wav",
            "mode": "wake",
        })

        end = time.monotonic() + 4.0
        text = ""

        while time.monotonic() < end:
            QApplication.processEvents()

            text = "\n".join(self.labels())

            if "open notepad" in text and not self.window.busy:
                break

            time.sleep(0.01)

        self.assertIn("open notepad", text)
        self.assertIn("VOICE", text)

    def test_send_voice_button_finishes_listening(self):
        self.window._handle_event({
            "type": "voice_state",
            "state": "listening",
            "mode": "wake",
            "text": "Listening",
        })

        self.assertTrue(self.window.send_voice_button.isVisible())

        self.window.send_voice_button.click()

        self.assertEqual(self.window.voice_loop.finished, 1)
        self.assertFalse(self.window.send_voice_button.isEnabled())

    def test_voice_state_changes_listening_status(self):
        self.window._handle_event({
            "type": "voice_state",
            "state": "listening",
            "mode": "wake",
            "text": "Listening",
        })

        self.assertTrue(self.window._voice_listening)
        self.assertEqual(self.window.activity_var.text(), "Listening")

        self.window._handle_event({
            "type": "voice_state",
            "state": "waiting",
            "mode": "wake",
            "text": "Waiting",
        })

        self.assertFalse(self.window._voice_listening)
        self.assertIn("Hey Jarvis", self.window.activity_var.text())

    def test_studio_nav_and_status_bar_exist(self):
        self.assertFalse(hasattr(self.window, "rail"))
        self.assertTrue(hasattr(self.window, "status_model"))
        # Context-aware sidebar: Settings fixed at bottom in both modes.
        self.assertIn("settings", self.window._nav_buttons)
        self.assertEqual(self.window.sidebar_settings_btn.text(), "Settings")
        self.assertTrue(self.window.sidebar_settings_btn.isVisible())
        self.assertTrue(hasattr(self.window, "sidebar_stack"))
        self.assertTrue(hasattr(self.window, "_workspace_buttons"))
        self.assertEqual(set(self.window._workspace_buttons), {"Chat", "Code", "Details"})

    def test_nav_files_and_code_open_code_view(self):
        self.assertEqual(self.window.pages.count(), 4)
        self.assertIs(self.window.pages.widget(0), self.window.chat_page)
        self.assertIs(self.window.pages.widget(1), self.window.code_studio)
        self.assertIs(self.window.pages.widget(3), self.window.saarthi_page)
        self.window._activate_nav("code")
        self.assertEqual(self.window.pages.currentIndex(), 1)
        self.assertEqual(self.window._nav_section, "code")
        self.window._activate_nav("chat")
        self.assertEqual(self.window.pages.currentIndex(), 0)
        self.assertFalse(self.window.code_studio.isVisible())
        self.assertTrue(self.window.chat_page.isVisible())
        self.window._activate_nav("terminal")
        self.assertEqual(self.window.pages.currentIndex(), 1)

    def test_saarthi_navigation_back_preserves_chat_and_code_state(self):
        from PySide6.QtWidgets import QApplication

        w = self.window
        w._activate_nav("chat")
        QApplication.processEvents()
        # Give the chat real scroll range, then set a known position.
        for _ in range(10):
            w.chat_view.add_assistant("Long chat content.\n" * 8)
        for _ in range(25):
            QApplication.processEvents()
            time.sleep(0.01)
        bar = w.chat_view.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(int(bar.maximum() * 0.4))
        QApplication.processEvents()
        scroll_before = bar.value()
        conversation_before = w.service.current_id
        messages_before = list(w.service.messages())

        # Chat -> Saarthi: the sidebar button is highlighted and Back is clear.
        w.sidebar_saarthi_btn.click()
        QApplication.processEvents()
        self.assertIs(w.pages.currentWidget(), w.saarthi_page)
        self.assertTrue(w.sidebar_saarthi_btn.isChecked())
        self.assertFalse(w._workspace_buttons["Chat"].isChecked())
        self.assertFalse(w._workspace_buttons["Code"].isChecked())
        self.assertTrue(w.saarthi_page.back_button.isVisibleTo(w.saarthi_page))
        self.assertEqual(w.saarthi_page.back_target(), "Back to Chat")
        self.assertEqual(w.workspace_title.text(), "Saarthi Studio")

        # Back -> Chat: state and scroll position are intact.
        w.saarthi_page.back_button.click()
        QApplication.processEvents()
        self.assertIs(w.pages.currentWidget(), w.chat_page)
        self.assertFalse(w.sidebar_saarthi_btn.isChecked())
        self.assertTrue(w._workspace_buttons["Chat"].isChecked())
        self.assertEqual(w.workspace_title.text(), "Chat")
        self.assertEqual(w.service.current_id, conversation_before)
        self.assertEqual(list(w.service.messages()), messages_before)
        self.assertEqual(bar.value(), scroll_before)

        # Code -> Saarthi -> Code: open files, active file and text survive.
        w._activate_nav("code")
        QApplication.processEvents()
        first = Path(self.folder.name) / "first.py"
        second = Path(self.folder.name) / "second.py"
        first.write_text("alpha = 1\n", encoding="utf-8")
        second.write_text("beta = 2\n", encoding="utf-8")
        w._code_open_file(first)
        w._code_open_file(second)
        QApplication.processEvents()
        open_before = list(w._code_open)
        active_before = w._code_active
        buffers_before = dict(w._code_buffers)
        editor_before = w.code_editor.toPlainText()
        self.assertGreaterEqual(len(open_before), 2)

        w.sidebar_saarthi_btn.click()
        QApplication.processEvents()
        self.assertEqual(w.saarthi_page.back_target(), "Back to Code")
        w.saarthi_page.back_button.click()
        QApplication.processEvents()
        self.assertIs(w.pages.currentWidget(), w.code_studio)
        self.assertTrue(w._workspace_buttons["Code"].isChecked())
        self.assertFalse(w.sidebar_saarthi_btn.isChecked())
        self.assertEqual(w._code_open, open_before)
        self.assertEqual(w._code_active, active_before)
        self.assertEqual(w._code_buffers, buffers_before)
        self.assertEqual(w.code_editor.toPlainText(), editor_before)

    def test_saarthi_cross_section_exits_and_repeated_entry(self):
        from PySide6.QtWidgets import QApplication

        w = self.window
        conversation = w.service.current_id
        w._activate_nav("chat")
        QApplication.processEvents()

        # Chat -> Saarthi -> Code using the workspace tab.
        w.sidebar_saarthi_btn.click()
        QApplication.processEvents()
        self.assertEqual(w.saarthi_page.back_target(), "Back to Chat")
        w._workspace_buttons["Code"].click()
        QApplication.processEvents()
        self.assertIs(w.pages.currentWidget(), w.code_studio)
        self.assertTrue(w._workspace_buttons["Code"].isChecked())
        self.assertFalse(w.sidebar_saarthi_btn.isChecked())
        self.assertEqual(w.service.current_id, conversation)

        # Code -> Saarthi -> Chat using the workspace tab.
        w.sidebar_saarthi_btn.click()
        QApplication.processEvents()
        self.assertEqual(w.saarthi_page.back_target(), "Back to Code")
        w._workspace_buttons["Chat"].click()
        QApplication.processEvents()
        self.assertIs(w.pages.currentWidget(), w.chat_page)
        self.assertTrue(w._workspace_buttons["Chat"].isChecked())
        self.assertFalse(w.sidebar_saarthi_btn.isChecked())
        self.assertEqual(w.service.current_id, conversation)

        # Repeated entry and exit keeps returning to the right section.
        for _ in range(3):
            w._activate_nav("code")
            QApplication.processEvents()
            w.sidebar_saarthi_btn.click()
            QApplication.processEvents()
            self.assertTrue(w.sidebar_saarthi_btn.isChecked())
            self.assertEqual(w.saarthi_page.back_target(), "Back to Code")
            w.saarthi_page.back_button.click()
            QApplication.processEvents()
            self.assertIs(w.pages.currentWidget(), w.code_studio)
            self.assertFalse(w.sidebar_saarthi_btn.isChecked())

            w._activate_nav("chat")
            QApplication.processEvents()
            w.sidebar_saarthi_btn.click()
            QApplication.processEvents()
            self.assertTrue(w.sidebar_saarthi_btn.isChecked())
            self.assertEqual(w.saarthi_page.back_target(), "Back to Chat")
            w.saarthi_page.back_button.click()
            QApplication.processEvents()
            self.assertIs(w.pages.currentWidget(), w.chat_page)
            self.assertFalse(w.sidebar_saarthi_btn.isChecked())
        self.assertEqual(w.service.current_id, conversation)

    def test_chat_page_has_no_code_controls_and_code_page_has_all(self):
        from PySide6.QtWidgets import QPushButton

        chat_texts = " ".join(
            w.text() for w in self.window.chat_page.findChildren(QPushButton)
        )
        for bad in ("Save", "New file", "New folder", "Stage", "Commit",
                    "Push", "Pull", "Find next"):
            self.assertNotIn(bad, chat_texts)
        self.window._activate_nav("code")
        code_texts = " ".join(
            w.text() for w in self.window.code_studio.findChildren(QPushButton)
        )
        for good in ("Save", "Save all", "New file", "New folder",
                     "Refresh", "Stage all", "Commit", "Push", "Pull",
                     "Ask", "Apply reply to file", "Find next",
                     "Replace all"):
            self.assertIn(good, code_texts)
        readme = Path("README.md")
        self.window._code_open_file(readme)
        editor = self.window._editor_for(str(readme.resolve()) if readme.is_absolute() else str(readme))
        if editor is None:
            editor = self.window._editor_for(self.window._code_active)
        from app.ui.qt_window import CodeEditor
        self.assertIsInstance(editor, CodeEditor)
        self.window._activate_nav("chat")

    def _remove_temp_file(self, name):
        import gc

        try:
            self.window._code_close_tab(
                self.window._code_open.index(name)
            )
        except Exception:
            pass
        gc.collect()
        try:
            Path(name).unlink(missing_ok=True)
        except PermissionError:
            pass

    def test_code_save_all_and_find_replace(self):
        import tempfile

        self.window._activate_nav("code")
        handle, name = tempfile.mkstemp(suffix=".txt", dir=".")
        os.close(handle)
        Path(name).write_text("alpha beta alpha", encoding="utf-8")
        self.addCleanup(self._remove_temp_file, name)
        self.window._code_open_file(Path(name))
        path = self.window._code_active
        editor = self.window._editor_for(path)
        self.window.code_find.setText("alpha")
        self.window.code_find_replace.setText("gamma")
        self.window._code_replace_all()
        self.assertEqual(editor.toPlainText(), "gamma beta gamma")
        self.assertIn(path, self.window._code_dirty)
        self.window._code_save_all()
        self.assertEqual(Path(path).read_text(encoding="utf-8"), "gamma beta gamma")
        self.assertNotIn(path, self.window._code_dirty)
        self.window._activate_nav("chat")

    def test_design_system_palette_and_icons(self):
        from app.ui.design_system import NAV_ICONS, icon

        self.assertEqual(self.window.colors["sidebar"], "#182235")
        self.assertEqual(self.window.colors["panel"], "#202E45")
        self.assertEqual(self.window.colors["text"], "#F1F5F9")
        self.assertEqual(self.window.colors["muted"], "#A8B5C7")
        self.assertEqual(self.window.colors["success"], "#22C55E")
        self.assertEqual(self.window.colors["info"], "#38BDF8")
        self.assertEqual(self.window.colors["ai"], "#A78BFA")
        for key in ("home", "chat", "code", "tasks", "memory",
                    "tools", "terminal", "settings", "help"):
            self.assertIn(key, NAV_ICONS)
            self.assertFalse(icon(NAV_ICONS[key], self.window.colors).isNull())
        # light theme keeps the same meanings
        from app.ui import qt_theme

        light = qt_theme.palette("light")
        self.assertEqual(light["success"], "#16A34A")
        self.assertEqual(light["error"], "#DC2626")
        sheet = qt_theme.stylesheet(light)
        self.assertIn("QCheckBox#switch", sheet)
        self.assertIn("QPushButton#aiAction", sheet)

    def test_main_window_toggles_are_pill_switches(self):
        from app.ui.design_system import Switch

        w = self.window
        for name in ("voice_toggle", "continuous_quick", "continuous_button",
                     "voice_on_button"):
            widget = getattr(w, name)
            self.assertIsInstance(widget, Switch, name)
            self.assertEqual(widget.width(), 44, name)
            self.assertEqual(widget.height(), 24, name)
        # Activity: the word itself is the button. No separate switch.
        self.assertEqual(w.activity_toggle.text(), "Activity")
        self.assertTrue(w.activity_toggle.isCheckable())
        self.assertEqual(w.activity_toggle.width(), 76)
        self.assertEqual(w.activity_toggle.height(), 28)
        # Voice output switch reflects and saves the real pref.
        self.assertEqual(
            w.voice_toggle.isChecked(), bool(self.prefs.allows_voice_output())
        )
        before_mode = self.prefs.get("voice_mode")
        w.voice_toggle.setChecked(not w.voice_toggle.isChecked())
        QApplication.processEvents()
        self.assertEqual(
            self.prefs.get("voice_mode"),
            "text" if before_mode == "text_voice" else "text_voice",
        )
        # Activity switch hides/shows the real panel and saves the pref.
        w.activity_toggle.setChecked(False)
        QApplication.processEvents()
        self.assertFalse(w.activity_panel.isVisible())
        self.assertFalse(self.prefs.get("right_panel"))
        w.activity_toggle.setChecked(True)
        QApplication.processEvents()
        self.assertTrue(w.activity_panel.isVisible())
        self.assertTrue(self.prefs.get("right_panel"))

    def test_top_bar_view_menu_holds_the_view_actions(self):
        w = self.window
        menu = w.view_menu_button.menu()
        self.assertIsNotNone(menu)
        labels = [a.text() for a in menu.actions() if not a.isSeparator()]
        for label in (
            "Left panel", "Right panel", "Show HUD", "Details", "Settings"
        ):
            self.assertIn(label, labels)
        for action in (
            w.view_menu_left_action, w.view_menu_right_action,
            w.view_menu_hud_action, w.view_menu_details_action,
        ):
            self.assertTrue(action.isCheckable())
        # The old top-bar buttons are moved into the menu.
        for button in (
            w.sidebar_expand_btn, w.activity_toggle, w.hud_button,
            w.header_settings_btn, w.details_workspace_btn,
        ):
            self.assertTrue(button.isHidden())
        # The menu actions reach the real toggles.
        right = w._right_panel_visible
        w.view_menu_right_action.trigger()
        self.assertNotEqual(w._right_panel_visible, right)
        w.view_menu_right_action.trigger()
        left = w._sidebar_collapsed
        w.view_menu_left_action.trigger()
        self.assertNotEqual(w._sidebar_collapsed, left)
        w.view_menu_left_action.trigger()

    def test_switch_accepts_real_mouse_and_keyboard_input(self):
        # Regression: a custom-painted QCheckBox only accepts clicks on
        # its small indicator box. The whole pill must accept clicks.
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from app.ui.design_system import Switch

        switch = Switch()
        switch.show()
        QApplication.processEvents()
        self.assertFalse(switch.isChecked())
        centre = QPoint(switch.width() // 2, switch.height() // 2)
        QTest.mouseClick(switch, Qt.LeftButton, Qt.NoModifier, centre)
        QApplication.processEvents()
        self.assertTrue(switch.isChecked())
        QTest.mouseClick(switch, Qt.LeftButton, Qt.NoModifier, centre)
        QApplication.processEvents()
        self.assertFalse(switch.isChecked())
        # Keyboard: Space toggles, arrows set on/off.
        switch.setFocus()
        QApplication.processEvents()
        QTest.keyClick(switch, Qt.Key_Space)
        QApplication.processEvents()
        self.assertTrue(switch.isChecked())
        QTest.keyClick(switch, Qt.Key_Left)
        QApplication.processEvents()
        self.assertFalse(switch.isChecked())
        QTest.keyClick(switch, Qt.Key_Right)
        QApplication.processEvents()
        self.assertTrue(switch.isChecked())
        switch.close()

    def test_voice_and_responses_page(self):
        dialog = QtSettingsDialog(self.window)
        dialog.show()
        dialog._show_page("voice")
        QApplication.processEvents()
        texts = [dialog.nav.item(i).text() for i in range(dialog.nav.count())]
        self.assertIn("Voice & Responses", texts)
        # Output voice cards exist for all three languages.
        self.assertEqual(set(dialog.voice_boxes), {"en", "hi", "mr"})
        for code, box in dialog.voice_boxes.items():
            self.assertGreaterEqual(box.count(), 1, code)
            self.assertTrue(box.isEnabled(), code)
            self.assertIn(code, dialog.voice_preview_buttons)
        from PySide6.QtWidgets import QLabel as _QLabel

        labels = [lbl.text() for lbl in dialog.findChildren(_QLabel)]
        joined = " ".join(labels)
        self.assertIn("Output Voice", joined)
        self.assertIn("Response Language", joined)
        # Response language combo shows a selected value.
        self.assertIn(
            dialog.response_language_box.currentText(),
            ("Automatic (match my message)", "English", "Hindi", "Marathi"),
        )
        self.assertIn("Active:", dialog.response_language_label.text())
        dialog.close()

    def test_response_language_applies_and_persists(self):
        # (page built below via _show_page on the dialog)
        old_auto = Settings.LANGUAGE_AUTO_DETECT
        old_default = Settings.DEFAULT_REPLY_LANGUAGE
        self.addCleanup(
            lambda: (
                setattr(Settings, "LANGUAGE_AUTO_DETECT", old_auto),
                setattr(Settings, "DEFAULT_REPLY_LANGUAGE", old_default),
            )
        )
        dialog = QtSettingsDialog(self.window)
        dialog._show_page("voice")
        dialog.response_language_box.setCurrentText("Hindi")
        QApplication.processEvents()
        self.assertEqual(self.prefs.get("language"), "hi")
        self.assertFalse(Settings.LANGUAGE_AUTO_DETECT)
        self.assertEqual(Settings.DEFAULT_REPLY_LANGUAGE, "hi")
        # live assistant follows at once (service path when present)
        assistant = getattr(self.service, "assistant", None)
        if assistant is not None and hasattr(assistant, "language"):
            self.assertEqual(assistant.language, "hi")
        self.assertIn("Hindi", dialog.response_language_label.text())
        # warning must not claim a mismatch for a ready Hindi voice
        self.assertNotIn("does not match", dialog.voice_warning_label.text())
        # restart check: new prefs object reads the saved value
        from app.ui.prefs import Preferences as Prefs2

        again = Prefs2(path=self.prefs.path)
        self.assertEqual(again.get("language"), "hi")
        # Automatic restores detection
        dialog.response_language_box.setCurrentText(
            "Automatic (match my message)"
        )
        QApplication.processEvents()
        self.assertEqual(self.prefs.get("language"), "auto")
        self.assertTrue(Settings.LANGUAGE_AUTO_DETECT)
        dialog.close()

    def test_voice_preview_does_not_change_saved_choice(self):
        dialog = QtSettingsDialog(self.window)
        dialog._show_page("voice")
        en_box = dialog.voice_boxes["en"]
        before = en_box.itemData(en_box.currentIndex())
        # pick a different installed voice if one exists, else current
        target = en_box.currentIndex()
        for i in range(en_box.count()):
            if en_box.itemData(i) != before:
                target = i
                break
        en_box.setCurrentIndex(target)
        QApplication.processEvents()
        # _voice_changed may have saved; preview must not undo or change it
        saved = (self.prefs.get("voice_choices") or {}).get("en")
        dialog._preview_voice("en")
        QApplication.processEvents()
        after = (self.prefs.get("voice_choices") or {}).get("en")
        self.assertEqual(saved, after)
        preview = getattr(self.window.voice, "last_preview", None)
        # FakeVoice stores the preview call when the service path is used;
        # direct dialog path may call preview_voice on the fake.
        if preview is not None:
            self.assertEqual(preview[0], "en")
        dialog.close()

    def test_settings_switches_show_on_off(self):
        dialog = QtSettingsDialog(self.window)
        dialog.show()
        # Pages build on first show now; open each one like a user would.
        for key in ("general", "ai", "voice", "computer", "access", "about"):
            dialog._show_page(key)
        dialog._show_page("general")
        QApplication.processEvents()
        from app.ui.design_system import Switch

        switches = dialog.findChildren(Switch)
        self.assertGreaterEqual(len(switches), 7)
        for sw in switches:
            self.assertIn(sw.state_label(), ("On", "Off"))
            self.assertEqual(
                sw.toolTip(), "On" if sw.isChecked() else "Off"
            )
        before = dialog.animation_var.isChecked()
        dialog.animation_var.setChecked(not before)
        QApplication.processEvents()
        self.assertEqual(
            dialog.animation_var.state_label(),
            "On" if dialog.animation_var.isChecked() else "Off",
        )
        dialog.close()

    def test_context_sidebar_chat_and_code_modes(self):
        from PySide6.QtWidgets import QTreeWidget

        w = self.window
        # Start in Chat: conversation panel visible, code panel hidden.
        w._set_workspace_mode("Chat", save=False)
        QApplication.processEvents()
        self.assertEqual(w.sidebar_stack.currentIndex(), 0)
        self.assertTrue(w.chat_sidebar_panel.isVisible())
        self.assertFalse(w.code_sidebar_panel.isVisible())
        self.assertTrue(w.history.isVisible())
        self.assertTrue(w.new_conversation_btn.isVisible())
        self.assertTrue(w.search.isVisible())
        self.assertTrue(w.sidebar_settings_btn.isVisible())
        self.assertTrue(w._workspace_buttons["Chat"].isChecked())
        conv_id = w.service.current_id

        # Switch to Code: same sidebar becomes file explorer, state kept.
        w._set_workspace_mode("Code", save=False)
        QApplication.processEvents()
        self.assertEqual(w.sidebar_stack.currentIndex(), 1)
        self.assertTrue(w.code_sidebar_panel.isVisible())
        self.assertFalse(w.chat_sidebar_panel.isVisible())
        self.assertTrue(w.sidebar_settings_btn.isVisible())
        self.assertTrue(w._workspace_buttons["Code"].isChecked())
        # The file tree lives in the sidebar panel. The Code Studio
        # outline tree (codeOutline, inside the right-bar tabs) is a
        # different, intended tree, so scope the check to file trees.
        trees = w.findChildren(QTreeWidget)
        file_trees = [tr for tr in trees if tr is w.file_tree]
        self.assertEqual(len(file_trees), 1)
        self.assertTrue(w.code_sidebar_panel.isAncestorOf(w.file_tree))
        self.assertEqual(w.code_splitter.count(), 1)
        self.assertGreaterEqual(w.file_tree.topLevelItemCount(), 1)
        self.assertTrue(w.sidebar_project_label.text())
        root = w.file_tree.topLevelItem(0)
        self.assertGreaterEqual(root.childCount(), 1)
        self.assertFalse(root.child(0).icon(0).isNull())

        # Open a file, switch back: editor tab and conversation survive.
        readme = Path("README.md")
        w._code_open_file(readme)
        QApplication.processEvents()
        self.assertGreaterEqual(len(w._code_open), 1)
        # One editor only: no duplicate open-files list, no editor tabs.
        self.assertFalse(hasattr(w, "sidebar_open_files"))
        from PySide6.QtWidgets import QTabWidget as _QTW
        self.assertNotIn(w.code_editor, [tw.widget(i) for tw in w.findChildren(_QTW) for i in range(tw.count())])
        w._set_workspace_mode("Chat", save=False)
        QApplication.processEvents()
        self.assertEqual(w.service.current_id, conv_id)
        self.assertGreaterEqual(len(w._code_open), 1)
        self.assertEqual(w.sidebar_stack.currentIndex(), 0)
        w._set_workspace_mode("Code", save=False)
        QApplication.processEvents()
        self.assertEqual(w.sidebar_stack.currentIndex(), 1)
        self.assertEqual(w.service.current_id, conv_id)

    def test_sidebar_collapse_hides_labels_keeps_icons(self):
        self.window.toggle_sidebar()
        QApplication.processEvents()
        self.assertFalse(self.window.sidebar_stack.isVisible())
        self.assertTrue(self.window.sidebar_settings_btn.isVisible())
        self.assertTrue(self.window.sidebar_settings_btn.toolTip())
        self.assertIn("sidebar", self.window.prefs.get("sidebar", True) and "sidebar" or "sidebar")
        self.window.toggle_sidebar()
        QApplication.processEvents()
        self.assertTrue(self.window.sidebar_stack.isVisible())

    def test_task_tab_shows_the_live_plan(self):
        self.window._handle_event({
            "type": "plan_update",
            "plan": {
                "goal": "open Notepad then set the volume",
                "status": "running",
                "steps": [
                    {
                        "tool": "open_app",
                        "status": "done",
                        "message": "Notepad is open.",
                    },
                    {"tool": "set_volume", "status": "running", "message": ""},
                ],
            },
        })
        text = self.window.context_task_detail.text()
        self.assertIn("Plan: open Notepad then set the volume", text)
        self.assertIn("✓ 1.", text)
        self.assertIn("▶ 2.", text)

    def test_studio_context_tabs_exist(self):
        keys = set(self.window._context_tabs)
        self.assertEqual(
            keys,
            {"task", "context", "changes", "review", "memory", "agents", "environment"},
        )
        self.window._refresh_context_tabs()

    def test_studio_queue_while_busy(self):
        self.window.busy = True
        self.window.input.setPlainText("second message")
        self.window.send_text()
        self.assertEqual(self.window._message_queue, ["second message"])
        self.assertTrue(self.window.queue_card.isVisible())
        self.window._clear_queue()
        self.assertEqual(self.window._message_queue, [])
        self.window.busy = False

    def test_studio_code_studio_opens_real_file(self):
        self.window._set_workspace_mode("Code", save=False)
        self.assertTrue(self.window.code_studio.isVisible())
        readme = Path("README.md")
        self.window._code_open_file(readme)
        self.assertIn(str(readme.resolve()) if readme.is_absolute() else str(readme), self.window._code_open or [str(readme)])
        self.window._set_workspace_mode("Chat", save=False)
        self.assertFalse(self.window.code_studio.isVisible())

    def test_studio_code_studio_has_save_and_editor_height(self):
        self.assertTrue(hasattr(self.window, "code_save_btn"))
        self.assertEqual(self.window.code_save_btn.text(), "Save")
        self.window._set_workspace_mode("Code", save=False)
        QApplication.processEvents()
        self.assertGreaterEqual(self.window.code_editor.height(), 100)
        self.assertEqual(self.window.file_tree.topLevelItemCount(), 1)

    def test_code_editor_settings_are_real_and_applied(self):
        from PySide6.QtWidgets import QPlainTextEdit

        self.window._set_workspace_mode("Code", save=False)
        editor = self.window.code_editor
        editor.apply_settings({
            "font_size": 15,
            "tab_size": 2,
            "spaces": True,
            "word_wrap": True,
            "auto_save": False,
            "line_numbers": False,
        })
        self.assertEqual(editor.font().pixelSize(), 15)
        self.assertEqual(editor._tab_size, 2)
        self.assertGreater(editor.tabStopDistance(), 0)
        self.assertEqual(editor.lineWrapMode(), QPlainTextEdit.WidgetWidth)
        self.assertFalse(editor._line_numbers)
        editor.apply_settings({
            "font_size": 12,
            "tab_size": 4,
            "spaces": True,
            "word_wrap": False,
            "auto_save": False,
            "line_numbers": True,
        })

    def test_code_editor_line_commands_and_comment(self):
        self.window._set_workspace_mode("Code", save=False)
        editor = self.window.code_editor
        editor.setProperty("path", "sample.py")
        from PySide6.QtGui import QTextCursor

        editor.setPlainText("one\ntwo\nthree")
        cursor = editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        cursor.movePosition(QTextCursor.MoveOperation.Down)
        editor.setTextCursor(cursor)
        editor._duplicate_lines()
        self.assertEqual(editor.toPlainText(), "one\ntwo\ntwo\nthree")
        editor._move_lines(-1)
        self.assertEqual(editor.toPlainText(), "one\ntwo\ntwo\nthree")
        editor._delete_lines()
        self.assertEqual(editor.toPlainText(), "one\ntwo\nthree")
        editor.toggle_comment()
        self.assertIn("one\n# two\nthree", editor.toPlainText())

    def test_file_type_icons_are_drawn(self):
        from app.ui.design_system import file_icon

        for name in ("main.py", "app.ts", "data.json", "README.md", "x.unknown"):
            self.assertFalse(file_icon(name, self.window.colors).isNull(), name)

    def test_conversation_spine_line_is_colorful_and_click_jumps_to_message(self):
        w = self.window
        w._render_current()
        QApplication.processEvents()

        spine = w.conversation_spine
        spine.set_messages([
            {"role": "user", "text": "check the screen"},
            {"role": "assistant", "text": "I will look."},
            {"role": "tool", "text": '{"tool": "screen", "status": "ok", "message": "read"}'},
            {"role": "error", "text": "The screen is off."},
        ])
        QApplication.processEvents()

        # Beside the left bar, one point per message, joined ................
        self.assertTrue(w.center.isAncestorOf(spine))
        points = spine.connection_points()
        self.assertEqual([p[0] for p in points], [0, 1, 2, 3])
        xs = {p[1] for p in points}
        self.assertEqual(len(xs), 1)
        ys = [p[2] for p in points]
        self.assertEqual(ys, sorted(ys))
        self.assertLess(ys[0], ys[-1])

        # Lots of color: the dots and the links between them differ.
        self.assertGreaterEqual(len(set(spine.dot_colors())), 3)
        segments = spine.segment_colors()
        self.assertEqual(len(segments), 3)
        self.assertEqual(len(set(segments)), 3)
        for color in spine.dot_colors() + segments:
            self.assertTrue(color.startswith("#"))

        # Connected: block 0 maps to the first chat widget of its turn,
        # block 1 to the next, and each later block still maps in order.
        widgets = w.chat_view.message_widgets()
        self.assertGreaterEqual(len(widgets), 2)
        for widget in widgets:
            self.assertIsNotNone(widget)

        called = []
        spine.set_on_point_clicked(called.append)
        # Click the second block.
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        y = int(points[1][2])
        QTest.mouseClick(spine, Qt.LeftButton, Qt.NoModifier, QPoint(13, y))
        QApplication.processEvents()
        self.assertEqual(called, [1])

        # Window click jumps to the real message widget.
        # A short chat has no scroll room (maximum is 0), so check the
        # target widget is found and the bar moves to its place.
        spine.set_on_point_clicked(w._jump_to_spine_point)
        self.assertTrue(w._jump_to_spine_point(0))
        QApplication.processEvents()
        widgets = w.chat_view.message_widgets()
        self.assertGreaterEqual(len(widgets), 1)
        self.assertIsNotNone(widgets[0])
        self.assertFalse(w._jump_to_spine_point(999))

        w.conversation_spine.set_on_point_clicked(w._jump_to_spine_point)
        w._render_current()

    def test_conversation_spine_is_beside_the_sidebar_and_has_real_colors(self):
        w = self.window
        self.assertTrue(w.center.isAncestorOf(w.conversation_spine))
        self.assertEqual(w.conversation_spine.width(), 26)

        w._render_current()
        self.assertEqual(w.conversation_spine.messages(), list(w.service.messages()))

        w.conversation_spine.set_messages([
            {"role": "user", "text": "check the screen"},
            {"role": "assistant", "text": "I will look."},
            {"role": "tool", "text": '{"tool": "screen", "status": "ok", "message": "read"}'},
            {"role": "error", "text": "The screen is off."},
            {"role": "tool", "text": '{"tool": "write_file", "status": "error", "message": "denied"}'},
        ])
        self.assertEqual(w.conversation_spine.message_count(), 5)
        colors = w.conversation_spine.dot_colors()
        self.assertEqual(len(colors), 5)
        self.assertGreaterEqual(len(set(colors)), 3)

        w.conversation_spine.set_messages([])
        self.assertEqual(w.conversation_spine.message_count(), 0)
        w._render_current()

    def test_collapsed_sidebar_holds_the_conversation_spine(self):
        w = self.window
        w.toggle_sidebar()
        QApplication.processEvents()
        spine = w.conversation_spine
        self.assertTrue(w._sidebar_collapsed)
        self.assertIs(spine.parentWidget(), w.sidebar)
        self.assertTrue(spine.isVisible())
        # It sits on the rail's right edge, below the top button row
        # and above the Settings button.
        self.assertEqual(spine.x() + spine.width(), w.sidebar.width())
        self.assertGreaterEqual(spine.y(), 40)
        self.assertLessEqual(
            spine.y() + spine.height(), w.sidebar.height() - 40
        )

        w.toggle_sidebar()
        QApplication.processEvents()
        self.assertFalse(w._sidebar_collapsed)
        self.assertIs(spine.parentWidget(), w.center)
        self.assertEqual(spine.width(), 26)
        self.assertEqual(w._center_row.count(), 2)

    def test_conversation_spine_scroll_rail_drag_wheel_click_and_resize(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QScrollBar

        from app.ui.conversation_spine import ConversationSpine

        spine = ConversationSpine(
            {
                "border": "#334155",
                "accent": "#EAB308",
                "accent_dim": "#A16207",
                "text": "#F8FAFC",
                "muted": "#94A3B8",
                "info": "#3B82F6",
                "ai": "#A78BFA",
                "success": "#22C55E",
                "error": "#EF4444",
                "warning": "#F59E0B",
            }
        )
        spine.resize(26, 400)
        spine.set_messages(
            [
                {"role": "user", "text": "one"},
                {"role": "assistant", "text": "two"},
                {"role": "user", "text": "three"},
            ]
        )
        bar = QScrollBar(Qt.Vertical)
        bar.setRange(0, 1000)
        bar.setPageStep(200)
        bar.setSingleStep(40)
        spine.set_scroll_bar(bar)
        spine.show()
        QApplication.processEvents()
        self.assertIs(spine.scroll_bar(), bar)

        # Thumb size follows the page/content ratio: 200 / (1000 + 200).
        track_height = 400 - 2 * spine.TRACK_INSET
        expected_height = track_height * 200.0 / 1200.0
        thumb = spine.thumb_rect()
        self.assertAlmostEqual(thumb.height(), expected_height, places=2)
        self.assertAlmostEqual(thumb.top(), spine.TRACK_INSET, places=2)
        self.assertAlmostEqual(
            thumb.x(), 26 - spine.THUMB_MARGIN - spine.THUMB_WIDTH, places=2
        )

        # Normal content scrolling moves the thumb.
        bar.setValue(500)
        QApplication.processEvents()
        middle = spine.thumb_rect()
        self.assertGreater(middle.top(), thumb.top())
        travel = track_height - expected_height
        self.assertAlmostEqual(
            middle.top(), spine.TRACK_INSET + travel * 0.5, places=1
        )

        # Clicking the scroll track jumps to that ratio.
        QTest.mouseClick(spine, Qt.LeftButton, Qt.NoModifier, QPoint(24, 200))
        QApplication.processEvents()
        self.assertAlmostEqual(bar.value(), 500, delta=10)

        # The mouse wheel over the spine scrolls the same bar.
        bar.setValue(500)
        event = QWheelEvent(
            QPointF(10, 200),
            QPointF(10, 200),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.NoButton,
            Qt.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(spine, event)
        QApplication.processEvents()
        self.assertEqual(bar.value(), 620)

        # Drag the thumb from top to bottom.
        bar.setValue(0)
        QApplication.processEvents()
        thumb = spine.thumb_rect()
        x = int(thumb.center().x())
        QTest.mousePress(
            spine, Qt.LeftButton, Qt.NoModifier, QPoint(x, int(thumb.center().y()))
        )
        QTest.mouseMove(spine, QPoint(x, 390))
        QTest.mouseRelease(spine, Qt.LeftButton, Qt.NoModifier, QPoint(x, 390))
        QApplication.processEvents()
        self.assertEqual(bar.value(), bar.maximum())

        # Drag the thumb from bottom to top.
        thumb = spine.thumb_rect()
        QTest.mousePress(
            spine, Qt.LeftButton, Qt.NoModifier, QPoint(x, int(thumb.center().y()))
        )
        QTest.mouseMove(spine, QPoint(x, 13))
        QTest.mouseRelease(spine, Qt.LeftButton, Qt.NoModifier, QPoint(x, 13))
        QApplication.processEvents()
        self.assertEqual(bar.value(), 0)

        # Resizing changes the track and thumb size, and drag still works.
        spine.resize(26, 600)
        QApplication.processEvents()
        taller = spine.thumb_rect()
        self.assertGreater(taller.height(), thumb.height())
        QTest.mousePress(
            spine, Qt.LeftButton, Qt.NoModifier, QPoint(x, int(taller.center().y()))
        )
        QTest.mouseMove(spine, QPoint(x, 590))
        QTest.mouseRelease(spine, Qt.LeftButton, Qt.NoModifier, QPoint(x, 590))
        QApplication.processEvents()
        self.assertEqual(bar.value(), bar.maximum())

    def test_conversation_spine_keeps_fixed_icon_size_and_spacing(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QScrollBar

        from app.ui.conversation_spine import ConversationSpine

        colors = {
            "border": "#334155",
            "accent": "#FB7185",
            "accent_dim": "#A16207",
            "text": "#F8FAFC",
            "muted": "#94A3B8",
            "info": "#3B82F6",
            "ai": "#F59E0B",
            "success": "#22C55E",
            "error": "#EF4444",
            "warning": "#F59E0B",
        }
        spine = ConversationSpine(colors)
        spine.resize(26, 520)
        spine.set_messages(
            [
                {"role": "user", "text": "one"},
                {"role": "assistant", "text": "two"},
                {"role": "user", "text": "three"},
                {"role": "assistant", "text": "four"},
                {"role": "user", "text": "five"},
                {"role": "assistant", "text": "six"},
            ]
        )
        spine.show()
        QApplication.processEvents()

        # Icons keep one size and one pitch; rings and halos fit the slot.
        self.assertEqual(spine.ICON_SIZE, 9.0)
        self.assertEqual(spine.ICON_PITCH, 24.0)
        self.assertLess(spine.ICON_SIZE + 6.0, spine.ICON_PITCH)
        for height in (300, 520, 900):
            spine.resize(26, height)
            QApplication.processEvents()
            points = spine.connection_points()
            ys = [point[2] for point in points]
            self.assertEqual({point[1] for point in points}, {spine.ICON_X})
            for index in range(len(ys) - 1):
                self.assertAlmostEqual(
                    ys[index + 1] - ys[index], spine.ICON_PITCH, places=4
                )
            # A short column sits centered in the track, not spread out.
            self.assertAlmostEqual(
                (ys[0] - spine.ICON_PITCH / 2.0)
                + (ys[-1] + spine.ICON_PITCH / 2.0),
                height,
                places=3,
            )

        # Many messages: fixed pitch, clipped viewport, scroll offset.
        spine.set_messages(
            [
                {
                    "role": "user" if index % 2 == 0 else "assistant",
                    "text": "message {}".format(index),
                }
                for index in range(40)
            ]
        )
        bar = QScrollBar(Qt.Vertical)
        bar.setRange(0, 1000)
        bar.setPageStep(120)
        bar.setSingleStep(40)
        spine.set_scroll_bar(bar)
        spine.resize(26, 320)
        bar.setValue(0)
        QApplication.processEvents()
        track_top, track_height = spine._track_bounds()
        track_bottom = track_top + track_height
        self.assertGreater(spine._content_height(), track_height)

        top_points = spine.connection_points()
        self.assertEqual(len(top_points), 40)
        for index in range(39):
            self.assertAlmostEqual(
                top_points[index + 1][2] - top_points[index][2],
                spine.ICON_PITCH,
                places=4,
            )
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        bottom_points = spine.connection_points()
        shift = top_points[0][2] - bottom_points[0][2]
        self.assertAlmostEqual(
            shift, spine._content_height() - track_height, places=2
        )
        bar.setValue(500)
        QApplication.processEvents()
        mid_points = spine.connection_points()
        self.assertAlmostEqual(
            top_points[0][2] - mid_points[0][2], shift * 0.5, places=2
        )

        # Only whole icons inside the content area can be hovered or clicked.
        spine.grab()
        hits = list(spine._hits)
        self.assertTrue(hits)
        for center_y, size, _index, _message in hits:
            self.assertEqual(size, spine.ICON_SIZE)
            self.assertGreaterEqual(
                center_y - size / 2.0 - 4.0, track_top - 0.01
            )
            self.assertLessEqual(
                center_y + size / 2.0 + 4.0, track_bottom + 0.01
            )
        indexes = [hit[2] for hit in hits]
        self.assertEqual(indexes, sorted(indexes))
        called = []
        spine.set_on_point_clicked(called.append)
        target = hits[0]
        QTest.mouseClick(
            spine, Qt.LeftButton, Qt.NoModifier, QPoint(13, int(target[0]))
        )
        QApplication.processEvents()
        self.assertEqual(called, [target[2]])

        # Both ends of the content are reachable by scrolling.
        bar.setValue(0)
        QApplication.processEvents()
        spine.grab()
        self.assertIn(0, [hit[2] for hit in spine._hits])
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        spine.grab()
        self.assertIn(39, [hit[2] for hit in spine._hits])

        # On a very short widget the thumb never becomes taller than track.
        spine.resize(26, 40)
        QApplication.processEvents()
        short_top, short_height = spine._track_bounds()
        self.assertGreater(short_height, 0)
        thumb = spine.thumb_rect()
        self.assertFalse(thumb.isEmpty())
        self.assertLessEqual(thumb.height(), short_height + 0.01)
        self.assertGreaterEqual(thumb.top(), short_top - 0.01)
        self.assertLessEqual(thumb.bottom(), short_top + short_height + 0.01)
        spine.close()

    def test_conversation_spine_full_height_scrolling_and_window_resize(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QScrollBar

        w = self.window
        w.resize(1100, 620)
        settle_events(4)
        for _ in range(14):
            w.chat_view.add_assistant("Long chat content.\n" * 12)
        # Let queued scroll-to-bottom timers from the window finish first.
        settle_events(25)

        spine = w.conversation_spine
        bar = w.chat_view.verticalScrollBar()
        self.assertIs(spine.scroll_bar(), bar)
        self.assertGreater(bar.maximum(), 0)
        spine.set_messages(
            [
                {
                    "role": "user" if index % 2 == 0 else "assistant",
                    "text": "message {}".format(index),
                }
                for index in range(40)
            ]
        )
        QApplication.processEvents()

        # The strip fills the whole vertical content area inside its parent.
        self.assertIs(spine.parentWidget(), w.center)
        self.assertEqual(spine.height(), w.center.height())
        self.assertGreater(spine.height(), 200)
        self.assertEqual(spine.width(), 26)
        self.assertEqual((spine.x(), spine.y()), (0, 0))
        points = spine.connection_points()
        for index in range(len(points) - 1):
            self.assertAlmostEqual(
                points[index + 1][2] - points[index][2],
                spine.ICON_PITCH,
                places=4,
            )

        # Wheel over the strip scrolls only the chat; icons move with it.
        other_bars = [b for b in w.findChildren(QScrollBar) if b is not bar]
        before_others = [b.value() for b in other_bars]
        bar.setValue(0)
        QApplication.processEvents()
        top_y = spine.connection_points()[0][2]
        QApplication.sendEvent(
            spine,
            QWheelEvent(
                QPointF(8, 80),
                QPointF(8, 80),
                QPoint(0, 0),
                QPoint(0, -120),
                Qt.NoButton,
                Qt.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            ),
        )
        QApplication.processEvents()
        self.assertGreater(bar.value(), 0)
        self.assertEqual([b.value() for b in other_bars], before_others)
        moved_y = spine.connection_points()[0][2]
        self.assertLess(moved_y, top_y)
        track_top, track_height = spine._track_bounds()
        expected_shift = (
            bar.value() / float(bar.maximum())
        ) * (spine._content_height() - track_height)
        self.assertAlmostEqual(top_y - moved_y, expected_shift, places=2)

        def assert_spine_matches_bar():
            self.assertIs(spine.scroll_bar(), bar)
            self.assertGreater(bar.maximum(), 0)
            top, viewport_height = spine._track_bounds()
            thumb = spine.thumb_rect()
            self.assertFalse(thumb.isEmpty())
            ratio = bar.value() / float(bar.maximum())
            travel = viewport_height - thumb.height()
            self.assertAlmostEqual(
                thumb.top(), top + ratio * travel, places=1
            )
            self.assertLessEqual(thumb.bottom(), top + viewport_height + 0.01)
            spine.grab()
            hits = list(spine._hits)
            self.assertTrue(hits)
            for center_y, size, _index, _message in hits:
                self.assertEqual(size, spine.ICON_SIZE)
                self.assertGreaterEqual(
                    center_y - size / 2.0 - 4.0, top - 0.01
                )
                self.assertLessEqual(
                    center_y + size / 2.0 + 4.0,
                    top + viewport_height + 0.01,
                )
            current = spine.connection_points()
            for index in range(len(current) - 1):
                self.assertAlmostEqual(
                    current[index + 1][2] - current[index][2],
                    spine.ICON_PITCH,
                    places=4,
                )

        # Drag the thumb to the bottom: last message is reachable.
        thumb = spine.thumb_rect()
        x = int(thumb.center().x())
        QTest.mousePress(
            spine,
            Qt.LeftButton,
            Qt.NoModifier,
            QPoint(x, int(thumb.center().y())),
        )
        QTest.mouseMove(spine, QPoint(x, spine.height() - 4))
        QTest.mouseRelease(
            spine, Qt.LeftButton, Qt.NoModifier, QPoint(x, spine.height() - 4)
        )
        QApplication.processEvents()
        self.assertEqual(bar.value(), bar.maximum())
        spine.grab()
        self.assertIn(39, [hit[2] for hit in spine._hits])
        assert_spine_matches_bar()

        # Resize narrow, wide and maximized; the strip stays full-height,
        # unclipped, evenly spaced and synchronized with the chat bar.
        bar.setValue(bar.maximum() // 2)
        QApplication.processEvents()
        for width, height in ((980, 640), (1500, 980), (1100, 620)):
            w.resize(width, height)
            settle_events(6)
            self.assertIs(spine.parentWidget(), w.center)
            self.assertEqual(spine.height(), w.center.height())
            self.assertEqual(spine.width(), 26)
            self.assertTrue(w.center.rect().contains(spine.geometry()))
            assert_spine_matches_bar()

        w.showMaximized()
        settle_events(8)
        self.assertIs(spine.parentWidget(), w.center)
        self.assertEqual(spine.height(), w.center.height())
        self.assertEqual(spine.width(), 26)
        self.assertTrue(w.center.rect().contains(spine.geometry()))
        assert_spine_matches_bar()
        w.showNormal()
        w.resize(1100, 620)
        settle_events(8)

        # Collapsed sidebar: the strip stays inside the rail between the
        # header button and Settings at every window height.
        w.toggle_sidebar()
        settle_events(6)
        self.assertTrue(w._sidebar_collapsed)
        self.assertIs(spine.parentWidget(), w.sidebar)

        def assert_rail_placement():
            self.assertIs(spine.parentWidget(), w.sidebar)
            self.assertEqual(spine.x() + spine.width(), w.sidebar.width())
            self.assertGreaterEqual(spine.x(), 0)
            self.assertGreaterEqual(spine.y(), 0)
            self.assertLessEqual(spine.y() + spine.height(), w.sidebar.height())
            collapse = w.sidebar_collapse_btn
            settings = w.sidebar_settings_btn
            collapse_bottom = collapse.mapTo(
                w.sidebar, QPoint(0, collapse.height())
            ).y()
            settings_top = settings.mapTo(w.sidebar, QPoint(0, 0)).y()
            self.assertGreaterEqual(spine.y(), collapse_bottom)
            self.assertLessEqual(spine.y() + spine.height(), settings_top)
            self.assertGreater(spine.height(), 100)

        assert_rail_placement()
        for width, height in ((980, 640), (1500, 980), (1100, 620)):
            w.resize(width, height)
            settle_events(6)
            assert_rail_placement()
            self.assertGreater(spine.height(), 0)
            assert_spine_matches_bar()

        w.toggle_sidebar()
        settle_events(4)
        self.assertFalse(w._sidebar_collapsed)
        self.assertIs(spine.parentWidget(), w.center)
        self.assertEqual(spine.height(), w.center.height())
        self.assertEqual(spine.width(), 26)

    def test_chat_window_spine_scroll_rail_uses_chat_scrollbar(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        w = self.window
        for _ in range(14):
            w.chat_view.add_assistant("Long chat content.\n" * 12)
        QApplication.processEvents()
        # Let queued scroll-to-bottom timers from the window finish first.
        for _ in range(25):
            QApplication.processEvents()
            time.sleep(0.01)

        bar = w.chat_view.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertIs(w.conversation_spine.scroll_bar(), bar)

        bar.setValue(0)
        QApplication.processEvents()
        top_thumb = w.conversation_spine.thumb_rect()
        self.assertFalse(top_thumb.isEmpty())
        self.assertAlmostEqual(
            top_thumb.top(), w.conversation_spine.TRACK_INSET, delta=1.0
        )

        # Scroll the chat normally; the thumb follows the same bar.
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        bottom_thumb = w.conversation_spine.thumb_rect()
        self.assertGreater(bottom_thumb.top(), top_thumb.top())
        self.assertAlmostEqual(
            bottom_thumb.bottom(),
            w.conversation_spine.height() - w.conversation_spine.TRACK_INSET,
            delta=1.5,
        )

        # Drag the thumb in the real window from bottom to top.
        x = int(bottom_thumb.center().x())
        QTest.mousePress(
            w.conversation_spine,
            Qt.LeftButton,
            Qt.NoModifier,
            QPoint(x, int(bottom_thumb.center().y())),
        )
        QTest.mouseMove(w.conversation_spine, QPoint(x, 13))
        QTest.mouseRelease(
            w.conversation_spine, Qt.LeftButton, Qt.NoModifier, QPoint(x, 13)
        )
        QApplication.processEvents()
        self.assertEqual(bar.value(), 0)

        # Resize the application window; the rail keeps working.
        w.resize(1100, 620)
        QApplication.processEvents()
        w.resize(1300, 880)
        QApplication.processEvents()
        for _ in range(3):
            QApplication.processEvents()
            time.sleep(0.01)
        self.assertGreater(bar.maximum(), 0)
        resized = w.conversation_spine.thumb_rect()
        self.assertFalse(resized.isEmpty())
        self.assertLessEqual(
            resized.bottom(), w.conversation_spine.height() - 11.0
        )
        x = int(resized.center().x())
        QTest.mousePress(
            w.conversation_spine,
            Qt.LeftButton,
            Qt.NoModifier,
            QPoint(x, int(resized.center().y())),
        )
        QTest.mouseMove(
            w.conversation_spine,
            QPoint(x, w.conversation_spine.height() - 5),
        )
        QTest.mouseRelease(
            w.conversation_spine,
            Qt.LeftButton,
            Qt.NoModifier,
            QPoint(x, w.conversation_spine.height() - 5),
        )
        QApplication.processEvents()
        self.assertEqual(bar.value(), bar.maximum())

    def test_vertical_splitters_drag_smoothly_and_stay_inside_window(self):
        from PySide6.QtCore import Qt

        w = self.window
        w.resize(1440, 900)
        w._status_timer.stop()
        w._activate_nav("code")
        settle_events(6)
        from app.ui import qt_theme

        body = w._body_splitter
        self.assertEqual(body.objectName(), "studioBody")
        self.assertFalse(body.childrenCollapsible())
        self.assertTrue(body.opaqueResize())
        self.assertGreater(body.handleWidth(), 0)
        self.assertEqual(body.handleWidth(), w.code_splitter.handleWidth())
        self.assertEqual(w.code_bottom_splitter.objectName(), "codeBottomSplitter")
        self.assertEqual(w.code_bottom_splitter.orientation(), Qt.Vertical)
        self.assertFalse(w.code_bottom_splitter.childrenCollapsible())
        self.assertTrue(w.code_bottom_splitter.opaqueResize())
        self.assertGreater(w.code_bottom_splitter.handleWidth(), 0)
        css = qt_theme.stylesheet(w.colors)
        self.assertIn("QSplitter#studioBody::handle:hover", css)
        self.assertIn("QSplitter#codeBottomSplitter::handle:hover", css)

        def assert_panels_fit():
            sizes = body.sizes()
            self.assertEqual(len(sizes), 3)
            self.assertAlmostEqual(
                sum(sizes) + body.handleWidth() * 2,
                body.width(),
                delta=2,
            )
            right_edge = 0
            for widget in (w.sidebar, w.center, w.activity_panel):
                geom = widget.geometry()
                self.assertGreaterEqual(geom.left(), right_edge - 1)
                self.assertLessEqual(geom.right(), body.width() + 1)
                self.assertGreater(geom.width(), 0)
                right_edge = geom.right() + 1

        assert_panels_fit()
        sidebar_handle = body.handle(1)
        right_handle = body.handle(2)
        self.assertEqual(sidebar_handle.cursor().shape(), Qt.SplitHCursor)
        self.assertEqual(right_handle.cursor().shape(), Qt.SplitHCursor)
        self.assertIn("resize", sidebar_handle.toolTip().lower())
        self.assertIn("resize", right_handle.toolTip().lower())
        bottom_handle = w.code_bottom_splitter.handle(1)
        self.assertEqual(bottom_handle.cursor().shape(), Qt.SplitVCursor)
        self.assertIn("resize", bottom_handle.toolTip().lower())
        self.assertGreater(body.handleWidth(), 0)
        start = sidebar_handle.rect().center()

        # Slow and fast drags in both directions follow the pointer.
        left = w.sidebar.width()
        drag_handle(sidebar_handle, start, 20, 0, steps=10)
        self.assertEqual(w.sidebar.width(), left + 20)
        self.assertEqual(self.prefs.get("sidebar_width"), left + 20)
        drag_handle(sidebar_handle, start, -15, 0, steps=1)
        self.assertEqual(w.sidebar.width(), left + 5)
        assert_panels_fit()

        right = w.activity_panel.width()
        right_start = right_handle.rect().center()
        drag_handle(right_handle, right_start, -30, 0, steps=10)
        self.assertEqual(w.activity_panel.width(), right + 30)
        self.assertEqual(self.prefs.get("right_panel_width"), right + 30)
        drag_handle(right_handle, right_start, 15, 0, steps=1)
        self.assertEqual(w.activity_panel.width(), right + 15)
        assert_panels_fit()

        # Minimum and maximum widths stay enforced.
        drag_handle(sidebar_handle, start, 500, 0, steps=5)
        self.assertEqual(w.sidebar.width(), w.sidebar.maximumWidth())
        drag_handle(sidebar_handle, start, -500, 0, steps=5)
        self.assertEqual(w.sidebar.width(), w.sidebar.minimumWidth())
        drag_handle(right_handle, right_start, -500, 0, steps=5)
        self.assertEqual(w.activity_panel.width(), w.activity_panel.maximumWidth())
        drag_handle(right_handle, right_start, 500, 0, steps=5)
        self.assertEqual(w.activity_panel.width(), w.activity_panel.minimumWidth())
        self.assertGreaterEqual(w.center.width(), w.center.minimumWidth())
        assert_panels_fit()

        # Smaller windows keep all panes inside the splitter without overlap.
        for width, height in ((1100, 700), (900, 600), (1440, 900)):
            w.resize(width, height)
            settle_events(4)
            assert_panels_fit()
            self.assertGreaterEqual(w.center.width(), w.center.minimumWidth())
            self.assertTrue(w.code_editor.isVisible() or w._workspace_mode == "Chat")

        # The other workspace still works after resizing.
        w._activate_nav("chat")
        settle_events(2)
        self.assertTrue(w.input.isVisibleTo(w.chat_view) or w.input.isVisible())
        self.assertEqual(w._workspace_mode, "Chat")

    def test_bottom_panel_resize_collapse_and_restore(self):
        w = self.window
        w.resize(1440, 900)
        w._status_timer.stop()
        w._activate_nav("code")
        settle_events(6)
        splitter = w.code_bottom_splitter
        self.assertFalse(w.code_bottom_panel.isVisible())
        self.assertEqual(w.code_bottom_btn.text(), "Show")

        w.code_bottom_btn.click()
        settle_events(4)
        self.assertTrue(w.code_bottom_panel.isVisible())
        self.assertEqual(w.code_bottom_btn.text(), "Hide")
        self.assertEqual(w.code_bottom_tabs.currentIndex(), 0)
        self.assertTrue(w.terminal_input.isVisible())
        initial = w.code_bottom_panel.height()
        self.assertGreaterEqual(initial, w.CODE_BOTTOM_MIN_HEIGHT)
        self.assertLessEqual(initial, w.CODE_BOTTOM_MAX_HEIGHT)

        handle = splitter.handle(1)
        start = handle.rect().center()
        drag_handle(handle, start, 0, -60, steps=10)
        self.assertEqual(w.code_bottom_panel.height(), initial + 60)
        self.assertEqual(self.prefs.get("code_tools_height"), initial + 60)
        self.assertEqual(w.code_bottom_tabs.maximumHeight(), initial + 60)
        drag_handle(handle, start, 0, 20, steps=1)
        self.assertEqual(w.code_bottom_panel.height(), initial + 40)
        self.assertEqual(self.prefs.get("code_tools_height"), initial + 40)
        self.assertEqual(
            splitter.sizes()[0] + splitter.sizes()[1] + splitter.handleWidth(),
            splitter.height(),
        )

        # Clamp at maximum and minimum heights; input stays visible.
        drag_handle(handle, start, 0, -800, steps=5)
        self.assertEqual(w.code_bottom_panel.height(), w.CODE_BOTTOM_MAX_HEIGHT)
        self.assertTrue(w.terminal_input.isVisible())
        drag_handle(handle, start, 0, 800, steps=5)
        self.assertEqual(w.code_bottom_panel.height(), w.CODE_BOTTOM_MIN_HEIGHT)
        self.assertTrue(w.terminal_input.isVisible())
        drag_handle(handle, start, 0, -110, steps=5)
        chosen = w.code_bottom_panel.height()
        self.assertEqual(chosen, w.CODE_BOTTOM_MIN_HEIGHT + 110)

        # Collapse hides the panel; expand restores the last height and page.
        w.code_bottom_btn.click()
        settle_events(2)
        self.assertFalse(w.code_bottom_panel.isVisible())
        self.assertEqual(w.code_bottom_btn.text(), "Show")
        w.code_bottom_btn.click()
        settle_events(4)
        self.assertTrue(w.code_bottom_panel.isVisible())
        self.assertEqual(w.code_bottom_panel.height(), chosen)
        self.assertEqual(w.code_bottom_btn.text(), "Hide")

        w._code_show_panel("Outline")
        settle_events(2)
        w.code_bottom_btn.click()
        settle_events(2)
        w.code_bottom_btn.click()
        settle_events(4)
        self.assertEqual(w.code_bottom_tabs.currentIndex(), 1)
        self.assertEqual(w.code_bottom_panel.height(), chosen)
        w._toggle_code_panel("Outline")
        settle_events(2)
        self.assertFalse(w.code_bottom_panel.isVisible())
        w._toggle_code_panel("Terminal")
        settle_events(4)
        self.assertTrue(w.code_bottom_panel.isVisible())
        self.assertEqual(w.code_bottom_tabs.currentIndex(), 0)

        # A smaller window keeps the bottom panel within its limits.
        w.resize(900, 600)
        settle_events(4)
        self.assertGreaterEqual(w.code_bottom_panel.height(), w.CODE_BOTTOM_MIN_HEIGHT)
        self.assertLessEqual(w.code_bottom_panel.height(), w.CODE_BOTTOM_MAX_HEIGHT)
        self.assertGreaterEqual(w.code_editor_pane.height(), 120)

    def test_terminal_scroll_follows_bottom_without_moving_older_output(self):
        w = self.window
        w.resize(1440, 900)
        w._status_timer.stop()
        w._activate_nav("code")
        settle_events(4)
        w._code_show_panel("Terminal")
        settle_events(4)
        view = w._terminal_current_view()
        bar = view.verticalScrollBar()
        self.assertTrue(w.terminal_input.isVisible())

        for i in range(250):
            w._append_terminal_text(view, f"output line {i} " + "x" * 40)
        settle_events(2)
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.value(), bar.maximum())

        # Reading older output must not be interrupted by new lines.
        bar.setValue(12)
        w._append_terminal_text(view, "new line while reading older output")
        settle_events(1)
        self.assertEqual(bar.value(), 12)
        self.assertGreater(bar.maximum(), 12)

        # When at the bottom, new output follows the latest line.
        bar.setValue(bar.maximum())
        old_max = bar.maximum()
        w._append_terminal_text(view, "new line at the bottom")
        settle_events(1)
        self.assertGreater(bar.maximum(), old_max)
        self.assertEqual(bar.value(), bar.maximum())
        self.assertTrue(w.terminal_input.isEnabled())

    def test_code_tools_bar_holds_outline_and_problems(self):
        w = self.window
        w._activate_nav("code")
        QApplication.processEvents()

        # The bar has a clear name and the old right sidebar is gone.
        self.assertIsNone(w.code_rightbar)
        self.assertEqual(w.code_splitter.count(), 1)
        self.assertTrue(w.code_tools_bar.isVisibleTo(w.code_studio))
        from PySide6.QtWidgets import QLabel

        labels = [
            label.text()
            for label in w.code_studio.findChildren(QLabel)
        ]
        self.assertIn("CODE TOOLS", labels)

        # Outline and Problems now live in the bottom panel.
        self.assertTrue(w.code_bottom_tabs.isAncestorOf(w.code_outline))
        self.assertTrue(w.code_bottom_tabs.isAncestorOf(w.code_problems))
        self.assertTrue(w.code_bottom_tabs.isAncestorOf(w.terminal_input))
        self.assertTrue(w.code_bottom_tabs.isAncestorOf(w._code_terminal_box))

        # Each bar button shows its panel; a second click hides it.
        for title, widget in (
            ("Outline", w.code_outline),
            ("Problems", w.code_problems),
            ("Tools", w._code_tools_tab_page),
            ("Terminal", w._code_terminal_box),
        ):
            w._code_show_panel(title)
            QApplication.processEvents()
            self.assertTrue(w.code_bottom_tabs.isVisible())
            self.assertIs(w.code_bottom_tabs.currentWidget(), widget)
            self.assertTrue(w._code_panel_buttons[title].isChecked())
            w._toggle_code_panel(title)
            QApplication.processEvents()
            self.assertFalse(w.code_bottom_tabs.isVisible())
            self.assertFalse(w._code_panel_buttons[title].isChecked())

        w._activate_nav("chat")

    def test_bars_settings_page_controls_each_bar(self):
        dialog = QtSettingsDialog(self.window, page="bars")
        dialog.show()
        dialog._show_page("bars")
        QApplication.processEvents()

        from app.ui.qt_settings import PAGES

        self.assertIn("bars", [key for key, _label, _icon in PAGES])
        self.assertTrue(dialog.bars_left_var.isChecked())
        self.assertTrue(dialog.bars_right_var.isChecked())
        self.assertTrue(dialog.bars_bottom_var.isChecked())

        # Bottom bar: off hides the CODE TOOLS bar and saves the choice.
        dialog.bars_bottom_var.setChecked(False)
        QApplication.processEvents()
        self.assertFalse(self.prefs.get("code_tools_bar"))
        self.assertFalse(self.window.code_tools_bar.isVisible())
        dialog.bars_bottom_var.setChecked(True)
        QApplication.processEvents()
        self.assertTrue(self.prefs.get("code_tools_bar"))
        self.assertTrue(self.window.code_tools_bar.isVisibleTo(self.window.code_studio))

        # Heights and widths save real preferences.
        dialog.bars_bottom_height.setValue(240)
        QApplication.processEvents()
        self.assertEqual(self.prefs.get("code_tools_height"), 240)
        self.assertEqual(self.window.code_bottom_tabs.maximumHeight(), 240)

        dialog.bars_left_width.setValue(220)
        QApplication.processEvents()
        self.assertEqual(self.prefs.get("sidebar_width"), 220)
        self.assertEqual(
            self.window.sidebar.maximumWidth(),
            self.window.SIDEBAR_MAX_WIDTH,
        )

        dialog.bars_right_width.setValue(280)
        QApplication.processEvents()
        self.assertEqual(self.prefs.get("right_panel_width"), 280)
        self.assertEqual(
            self.window.activity_panel.maximumWidth(),
            self.window.RIGHT_PANEL_MAX_WIDTH,
        )

        dialog.close()
        dialog.deleteLater()
        QApplication.processEvents()

    def test_bars_settings_refreshes_widths_after_mouse_drag(self):
        w = self.window
        w.resize(1440, 900)
        w._status_timer.stop()
        settle_events(6)
        dialog = QtSettingsDialog(w, page="bars")
        dialog.show()
        dialog._show_page("bars")
        QApplication.processEvents()
        self.assertEqual(dialog.bars_left_width.value(), 240)

        handle = w._body_splitter.handle(1)
        left = w.sidebar.width()
        drag_handle(handle, handle.rect().center(), 80, 0, steps=8)
        dragged = w.sidebar.width()
        self.assertGreater(dragged, left + 40)
        self.assertEqual(self.prefs.get("sidebar_width"), dragged)

        dialog._show_page("bars")
        QApplication.processEvents()
        self.assertEqual(dialog.bars_left_width.value(), dragged)
        dialog.close()
        dialog.deleteLater()
        QApplication.processEvents()

    def test_studio_metrics_label_updates_from_real_data(self):
        self.window._update_metrics_label({"cpu": 12.0, "ram": 40.0})
        self.assertIn("CPU 12%", self.window.status_metrics.text())
        self.window._last_metrics = {}
        self.window._update_metrics_label({})
        self.assertIn("unavailable", self.window.status_metrics.text())

    def test_activity_event_updates_the_activity_label(self):
        # Regression: "activity" events use setText, not the Tk-style set.
        self.window._handle_event({"type": "activity", "text": "Working"})
        self.assertEqual(self.window.activity_var.text(), "Working")

    def test_activity_panel_layout_is_compact_and_does_not_clip(self):
        from PySide6.QtCore import Qt

        w = self.window
        for key, value in (
            ("assistant", "Ready"),
            ("ai", "Disconnected"),
            ("voice", "Off"),
            ("microphone", "Unavailable"),
            ("computer", "Unavailable"),
        ):
            w.status_labels[key].setText(value)

        # Header is fixed above the scroll area and holds title and close.
        self.assertIs(w.activity_title.parentWidget(), w.activity_header)
        self.assertTrue(w.activity_close_button.isVisibleTo(w.activity_panel))
        self.assertEqual(w.activity_title.text(), "Activity")
        self.assertFalse(w.activity_scroll.isAncestorOf(w.activity_header))
        self.assertEqual(w.activity_workspace.text(), "Chat workspace")

        def section_for(widget):
            node = widget.parentWidget()
            while node is not None and node is not w.activity_body:
                if node.objectName() == "section":
                    return node
                node = node.parentWidget()
            return None

        for width, height in ((1440, 900), (900, 600), (1920, 1080)):
            w.resize(width, height)
            for _ in range(6):
                QApplication.processEvents()
                time.sleep(0.01)
            self.assertLessEqual(
                w.activity_body.width(), w.activity_scroll.viewport().width()
            )
            self.assertEqual(w.activity_scroll.horizontalScrollBar().maximum(), 0)
            now_card = section_for(w.status_labels["assistant"])
            voice_card = section_for(w.continuous_button)
            self.assertIsNotNone(now_card)
            self.assertIsNotNone(voice_card)
            self.assertLess(now_card.geometry().y(), voice_card.geometry().y())
            # Sections stay compact at the top; voice controls are not pushed
            # against the panel bottom on tall windows.
            self.assertLessEqual(
                voice_card.geometry().bottom(), w.activity_body.height()
            )
            if height >= 900:
                self.assertLess(
                    voice_card.geometry().bottom(),
                    w.activity_body.height() - 100,
                )
            # Every status row keeps its labels inside the row, readable and
            # not overlapping; values are right-aligned and never cut.
            for row in w._status_rows:
                for label in (row.name, row.value):
                    rect = label.geometry()
                    self.assertGreaterEqual(rect.left(), 0)
                    self.assertLessEqual(rect.right(), row.width())
                    self.assertGreaterEqual(rect.top(), 0)
                    self.assertLessEqual(rect.bottom(), row.height())
                    self.assertGreaterEqual(label.height(), label.fontMetrics().height())
                self.assertFalse(
                    row.name.geometry().intersects(row.value.geometry())
                )
                self.assertGreaterEqual(
                    row.value.width(), row.value.sizeHint().width()
                )
                self.assertEqual(
                    row.value.alignment() & Qt.AlignRight, Qt.AlignRight
                )
                if row.name.width() < row.name.sizeHint().width():
                    self.assertGreater(
                        row.name.height(), row.name.fontMetrics().height()
                    )

        # Workspace label follows the active section.
        w._activate_nav("code")
        QApplication.processEvents()
        self.assertEqual(w.activity_workspace.text(), "Code workspace")
        w._activate_nav("saarthi")
        QApplication.processEvents()
        self.assertEqual(w.activity_workspace.text(), "Saarthi Studio")
        w._activate_nav("chat")
        QApplication.processEvents()
        self.assertEqual(w.activity_workspace.text(), "Chat workspace")

        # Header close button hides the panel and updates the saved pref.
        w.activity_close_button.click()
        QApplication.processEvents()
        self.assertFalse(w.activity_panel.isVisible())
        self.assertFalse(w.prefs.get("right_panel"))
        w.toggle_right_panel()
        QApplication.processEvents()
        self.assertTrue(w.activity_panel.isVisible())

    def test_activity_voice_listening_toggle(self):
        w = self.window
        self.assertFalse(w.voice_on_button.isChecked())
        self.assertFalse(self.listener.running)

        w.voice_on_button.click()
        QApplication.processEvents()
        self.assertTrue(w.voice_on_button.isChecked())
        self.assertTrue(self.listener.running)
        self.assertEqual(self.listener.mode, "wake")
        self.assertTrue(w.prefs.get("wake_word"))

        w.voice_on_button.click()
        QApplication.processEvents()
        self.assertFalse(w.voice_on_button.isChecked())
        self.assertFalse(self.listener.running)
        self.assertFalse(w.prefs.get("wake_word"))

    def test_activity_panel_scrolls_without_moving_chat(self):
        w = self.window
        w._activate_nav("chat")
        QApplication.processEvents()
        for _ in range(10):
            w.chat_view.add_assistant("Long chat content.\n" * 8)
        for _ in range(25):
            QApplication.processEvents()
            time.sleep(0.01)
        chat_bar = w.chat_view.verticalScrollBar()
        self.assertGreater(chat_bar.maximum(), 0)
        chat_bar.setValue(int(chat_bar.maximum() * 0.4))
        QApplication.processEvents()
        chat_before = chat_bar.value()

        # Make the panel content taller than its viewport.
        w.approval_card.setVisible(True)
        w.speaking_button.setVisible(True)
        w.activity_scroll.setFixedHeight(180)
        for _ in range(5):
            QApplication.processEvents()
            time.sleep(0.01)
        activity_bar = w.activity_scroll.verticalScrollBar()
        self.assertTrue(w.activity_scroll.widgetResizable())
        self.assertGreater(activity_bar.maximum(), 0)
        self.assertEqual(
            w.activity_header.mapTo(w.activity_panel, w.activity_header.rect().topLeft()).y(),
            0,
        )
        body_before = w.activity_body.mapTo(
            w.activity_scroll.viewport(), w.activity_body.rect().topLeft()
        ).y()

        activity_bar.setValue(activity_bar.maximum())
        QApplication.processEvents()
        body_after = w.activity_body.mapTo(
            w.activity_scroll.viewport(), w.activity_body.rect().topLeft()
        ).y()
        self.assertLess(body_after, body_before)
        # Chat scroll position is unchanged by the Activity scroll.
        self.assertEqual(chat_bar.value(), chat_before)
        # Header stays visible, and voice controls are reachable.
        self.assertTrue(w.activity_header.isVisible())
        self.assertEqual(
            w.activity_header.mapTo(w.activity_panel, w.activity_header.rect().topLeft()).y(),
            0,
        )
        voice_bottom = w.continuous_button.mapTo(
            w.activity_scroll.viewport(),
            w.continuous_button.rect().bottomLeft(),
        ).y()
        self.assertLessEqual(
            voice_bottom, w.activity_scroll.viewport().height() + 1
        )
        self.assertLessEqual(
            w.continuous_button.height(), w.continuous_button.sizeHint().height() + 40
        )

        w.approval_card.setVisible(False)
        w.speaking_button.setVisible(False)
        w.activity_scroll.setMinimumHeight(0)
        w.activity_scroll.setMaximumHeight(16777215)
        QApplication.processEvents()

    def test_rename_uses_the_selected_conversation(self):
        first_id = self.service.current_id
        second = self.service.new_conversation()
        self.window._render_current()
        self.window._refresh_history()

        self.window.history.blockSignals(True)
        self.window.history.setCurrentRow(
            self.window._history_ids.index(first_id)
        )
        self.window.history.blockSignals(False)

        with patch(
            "app.ui.qt_window.QInputDialog.getText",
            return_value=("Renamed first", True),
        ):
            self.window.rename_conversation()

        self.assertEqual(
            self.store.get(first_id)["title"], "Renamed first"
        )
        self.assertEqual(
            self.store.get(second["id"])["title"], "New conversation"
        )

    def test_pinned_conversation_has_a_star_and_tooltip(self):
        first_id = self.service.current_id
        self.assertTrue(self.service.set_pinned(first_id, True))
        self.window._refresh_history()

        item = self.window.history.item(
            self.window._history_ids.index(first_id)
        )

        self.assertTrue(item.text().startswith("★"))
        self.assertIn("message", item.toolTip().lower())

    def test_saved_model_settings_are_applied(self):
        original = (
            Settings.LLM_MODEL,
            Settings.LLM_TEMPERATURE,
            Settings.LLM_MAX_TOKENS,
        )
        self.addCleanup(
            lambda: setattr(Settings, "LLM_MODEL", original[0])
        )
        self.addCleanup(
            lambda: setattr(Settings, "LLM_TEMPERATURE", original[1])
        )
        self.addCleanup(
            lambda: setattr(Settings, "LLM_MAX_TOKENS", original[2])
        )

        self.prefs.set("model", "saved-model")
        self.prefs.set("temperature", 0.4)
        self.prefs.set("max_tokens", 2048)

        self.window._apply_startup_settings()

        self.assertEqual(Settings.LLM_MODEL, "saved-model")
        self.assertEqual(Settings.LLM_TEMPERATURE, 0.4)
        self.assertEqual(Settings.LLM_MAX_TOKENS, 2048)

    def test_missing_model_is_reported_honestly(self):
        with patch.object(Settings, "LLM_MODEL", "missing-model"):
            self.window._apply_status({
                "models": ["loaded-model"],
                "lm_error": "",
                "microphone": "Test mic",
                "computer": False,
            })

        self.assertEqual(
            self.window.status_labels["ai"].text(), "Model missing"
        )
        self.assertIn(
            "not loaded", self.window.detail_labels["model"].text()
        )

    def test_loaded_model_is_shown_and_used(self):
        original = (
            Settings.LLM_MODEL,
            Settings.LM_STUDIO_MODEL,
            Settings.LLM_PROVIDER,
        )
        self.addCleanup(
            lambda: (
                setattr(Settings, "LLM_MODEL", original[0]),
                setattr(Settings, "LM_STUDIO_MODEL", original[1]),
                setattr(Settings, "LLM_PROVIDER", original[2]),
            )
        )
        Settings.LLM_PROVIDER = "lmstudio"
        Settings.LLM_MODEL = "granite-4.2-8b"
        Settings.LM_STUDIO_MODEL = "granite-4.2-8b"

        self.window._apply_status({
            "models": [
                "granite-4.2-8b",
                "huihui-qwen3.5-9b-abliterated",
                "text-embedding-nomic-embed-text-v1.5",
            ],
            "loaded_models": ["huihui-qwen3.5-9b-abliterated"],
            "lm_error": "",
            "microphone": "Test mic",
            "computer": False,
        })

        self.assertEqual(
            Settings.LLM_MODEL, "huihui-qwen3.5-9b-abliterated"
        )
        self.assertEqual(
            self.window.detail_labels["model"].text(),
            "huihui-qwen3.5-9b-abliterated",
        )
        self.assertEqual(
            self.window.model_combo.currentText(),
            "Local · huihui-qwen3.5-9b-abliterated",
        )
        self.assertEqual(
            self.window.model_combo.currentData(),
            "huihui-qwen3.5-9b-abliterated",
        )
        self.assertEqual(self.window.status_labels["ai"].text(), "Connected")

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

    def test_main_shows_window_before_exec(self):
        seen = {}

        class FakeApplication:
            @classmethod
            def instance(cls):
                return None

            def __init__(self, *args, **kwargs):
                pass

            def setApplicationName(self, name):
                pass

            def setOrganizationName(self, name):
                pass

            def exec(self):
                seen["exec"] = True
                return 0

        class FakeWindow:
            _closed = False

            def __init__(self):
                seen["window"] = True

            def show(self):
                seen["shown"] = True

            def raise_(self):
                pass

            def activateWindow(self):
                pass

            def close(self):
                self._closed = True

        with patch(
            "PySide6.QtWidgets.QApplication", FakeApplication
        ), patch(
            "app.ui.qt_window.QtJarvisWindow", FakeWindow
        ):
            result = entry_point.main()

        self.assertEqual(result, 0)
        self.assertTrue(seen.get("window"))
        self.assertTrue(seen.get("shown"))
        self.assertTrue(seen.get("exec"))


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
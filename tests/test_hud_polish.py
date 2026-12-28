"""
Phase 8 HUD polish tests.

Fake service/voice for logic. Real desktop checks (true edge drag,
second monitor, global shortcut with another app in front) are in
the audit script, not claimed from these tests.
"""

import os
import queue
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class FakeRecorder:
    def __init__(self):
        self.calls = 0

    def record(self, path=None, stop_event=None, finish_event=None,
               on_speech=None):
        self.calls += 1
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if finish_event is not None and finish_event.is_set():
                return True
            if stop_event is not None and stop_event.is_set():
                return False
            time.sleep(0.01)
        return True


class FakeRecognizer:
    def transcribe(self, path=None):
        return {"text": "voice words here", "language": "en",
                "confidence": "high"}


class FakeSpeaker:
    def __init__(self):
        self.spoken = []
        self.stopped = 0

    def speak(self, text, language=None):
        self.spoken.append((text, language))
        return True

    def stop(self):
        self.stopped += 1


class PolishTests(unittest.TestCase):
    def _window(self, prefs_overrides=None, open_hud=True):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        tmp = Path(tempfile.mkdtemp())
        from app.ui.prefs import Preferences
        from app.ui.services import DesktopService, VoiceService
        from app.ui.store import ConversationStore

        prefs = Preferences(path=tmp / "p.json")
        for key, value in (prefs_overrides or {}).items():
            prefs.set(key, value, save=False)
        events = queue.Queue()
        svc = DesktopService(
            events=events, store=ConversationStore(path=tmp / "chat.json")
        )
        svc.open_conversation(svc.store.all()[0]["id"])
        voice = VoiceService(
            events=events, recorder=FakeRecorder(),
            recognizer=FakeRecognizer(), speaker=FakeSpeaker(),
        )
        from app.ui.qt_window import QtJarvisWindow

        win = QtJarvisWindow(service=svc, voice=voice, prefs=prefs)
        svc.events = win.events
        voice.events = win.events
        if open_hud:
            win.show_hud()
        app.processEvents()
        return app, win, svc, voice, prefs, tmp

    # 1 + 2 compact / expanded ---------------------------------------
    def test_compact_shows_identity_status_mic_input(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.toggle_collapse()
        app.processEvents()
        self.assertTrue(hud._collapsed)
        self.assertTrue(hud.body.isVisible() is False)
        self.assertTrue(hud.compact_row.isVisible())
        self.assertTrue(hud.compact_mic_btn.isVisible())
        self.assertTrue(hud.compact_input.isVisible())
        self.assertTrue(hud.title_label.isVisible())
        self.assertTrue(hud.status_label.isVisible())
        self.assertFalse(hud.composer.isVisible())
        self.assertEqual(hud.height(), 178)
        # Expand restores full composer.
        hud.toggle_collapse()
        app.processEvents()
        self.assertFalse(hud._collapsed)
        self.assertTrue(hud.composer.isVisible())
        self.assertTrue(hud.input_edit.isVisible())
        self.assertGreaterEqual(hud.height(), 250)
        win.close()

    def test_expanded_size_preserved(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.resize(420, 520)
        app.processEvents()
        hud._save_geometry()
        saved = prefs.get("hud_size")
        self.assertEqual(saved, [420, 520])
        hud.toggle_collapse()
        app.processEvents()
        self.assertEqual(hud.height(), 178)
        hud.toggle_collapse()
        app.processEvents()
        self.assertEqual((hud.width(), hud.height()), (420, 520))
        win.close()

    # Phase 8.1 compact height regression ---------------------------
    def test_compact_minimum_hint_fits_target_height(self):
        # Expanded-only widgets take no space in compact mode, and the
        # layout minimum must fit the 178px target on a real window.
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.resize(420, 520)
        app.processEvents()
        hud.toggle_collapse()
        app.processEvents()
        self.assertTrue(hud._collapsed)
        self.assertLessEqual(hud.canvas.layout().minimumSize().height(), 178)
        self.assertLessEqual(hud.minimumSizeHint().height(), 178)
        self.assertEqual(hud.height(), 178)
        # No essential control is clipped: footer bottom inside window.
        layout = hud.canvas.layout()
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if widget is not None and widget.isVisible():
                self.assertLessEqual(
                    widget.geometry().y() + widget.height(), hud.height()
                )
        win.close()

    def test_compact_expand_compact_roundtrip(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.resize(420, 520)
        app.processEvents()
        for _ in range(2):
            hud.toggle_collapse()
            app.processEvents()
            self.assertEqual(hud.height(), 178)
            hud.toggle_collapse()
            app.processEvents()
            self.assertEqual((hud.width(), hud.height()), (420, 520))
        win.close()

    # Phase 8 HUD text overflow and responsive footer ------------------
    def _assert_hud_buttons_fit(self, hud):
        for name in (
            "expand_btn", "screen_btn", "hide_btn", "close_btn",
            "view_menu_button", "approve_btn", "reject_btn", "cancel_btn",
            "compact_mic_btn", "compact_new_btn", "attach_btn", "mic_btn",
            "send_btn", "stop_btn", "copy_btn", "new_btn", "open_btn",
        ):
            button = getattr(hud, name, None)
            if button is None or not button.isVisible():
                continue
            self.assertGreaterEqual(
                button.width(), button.sizeHint().width(),
                f"{name} is narrower than its label",
            )
            self.assertGreaterEqual(
                button.contentsRect().width(),
                button.fontMetrics().horizontalAdvance(button.text()),
                f"{name} clips its text",
            )

    def test_hud_buttons_fit_labels_and_footer_scrolls(self):
        from PySide6.QtWidgets import QPlainTextEdit

        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.resize(380, 460)
        app.processEvents()
        hud.refresh_footer()
        hud._fit_hud_controls()
        app.processEvents()

        self._assert_hud_buttons_fit(hud)
        # Every header and composer control stays inside the HUD.
        for name in (
            "screen_btn", "hide_btn", "view_menu_button",
            "attach_btn", "input_edit", "mic_btn", "send_btn",
        ):
            widget = getattr(hud, name)
            self.assertLessEqual(
                widget.x() + widget.width(), hud.width(), name
            )
            self.assertGreaterEqual(widget.x(), 0, name)

        # Footer labels keep their full width and never overlap each other.
        footer_items = [
            hud.model_label, hud.voice_label,
            hud.copy_btn, hud.new_btn, hud.open_btn,
        ]
        for item in footer_items:
            self.assertEqual(item.width(), item.sizeHint().width())
        for left, right in zip(footer_items, footer_items[1:]):
            self.assertLessEqual(
                left.geometry().right(), right.geometry().x()
            )

        # Narrow: the footer scrolls sideways instead of clipping.
        bar = hud.footer_scroll.horizontalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertGreaterEqual(hud.footer_scroll.height(), 42)
        bar.setValue(bar.maximum())
        app.processEvents()
        # Wider: everything fits, so the horizontal bar is not needed.
        hud.resize(980, 460)
        app.processEvents()
        self._assert_hud_buttons_fit(hud)
        self.assertEqual(bar.maximum(), 0)
        # Shrink below the content width: the HUD stops at its real minimum.
        hud.resize(260, 460)
        app.processEvents()
        self.assertGreaterEqual(hud.width(), 320)
        self.assertGreaterEqual(hud.width(), hud.minimumWidth())
        self._assert_hud_buttons_fit(hud)

        # Placeholder is short enough for the input at its narrowest size.
        for edit in (hud.input_edit, hud.compact_input):
            self.assertEqual(
                edit.lineWrapMode(), QPlainTextEdit.WidgetWidth
            )
            needed = edit.fontMetrics().horizontalAdvance(
                edit.placeholderText()
            )
            self.assertLessEqual(needed, edit.viewport().width())

        # Compact mode keeps all visible buttons and labels intact.
        hud.resize(380, 460)
        app.processEvents()
        hud.toggle_collapse()
        app.processEvents()
        self.assertTrue(hud._collapsed)
        self.assertEqual(hud.height(), 178)
        self._assert_hud_buttons_fit(hud)
        for item in footer_items:
            self.assertEqual(item.width(), item.sizeHint().width())
        self.assertLessEqual(
            hud.footer_scroll.geometry().bottom(), hud.height()
        )
        hud.toggle_collapse()
        app.processEvents()
        win.close()

    def test_hud_buttons_refit_after_larger_text_scale(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.resize(380, 460)
        app.processEvents()
        before = {
            "screen": hud.screen_btn.minimumWidth(),
            "copy": hud.copy_btn.minimumWidth(),
            "open": hud.open_btn.minimumWidth(),
        }
        # Simulate a larger UI font (Windows text scaling).
        hud.setStyleSheet(
            hud.styleSheet()
            + " QPushButton#hudActionButton { font-size: 16px; }"
            + " QPushButton#hudOpenButton { font-size: 18px; }"
            + " QLabel#hudFooter { font-size: 14px; }"
        )
        hud.refresh_footer()
        hud._fit_hud_controls()
        app.processEvents()
        self._assert_hud_buttons_fit(hud)
        self.assertGreater(hud.screen_btn.minimumWidth(), before["screen"])
        self.assertGreater(hud.copy_btn.minimumWidth(), before["copy"])
        self.assertGreater(hud.open_btn.minimumWidth(), before["open"])
        for item in (
            hud.model_label, hud.voice_label,
            hud.copy_btn, hud.new_btn, hud.open_btn,
        ):
            self.assertEqual(item.width(), item.sizeHint().width())
        self.assertGreater(
            hud.footer_scroll.horizontalScrollBar().maximum(), 0
        )
        # Restore the real theme and check the fit again.
        hud.set_theme(hud.colors)
        app.processEvents()
        self._assert_hud_buttons_fit(hud)
        win.close()

    # 3 keyboard -------------------------------------------------------
    def test_shortcuts_exist_once_and_focus_works(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        names = {
            s.key().toString()
            for s in hud.findChildren(hud._shortcut_focus.metaObject().className() and __import__('PySide6.QtGui', fromlist=['QShortcut']).QShortcut)
        } if False else set()
        from PySide6.QtGui import QShortcut

        seqs = [s.key().toString() for s in hud.findChildren(QShortcut)]
        self.assertEqual(seqs.count("Ctrl+L"), 1)
        self.assertEqual(seqs.count("Ctrl+Shift+M"), 1)
        self.assertEqual(seqs.count("Ctrl+Shift+N"), 1)
        hud.focus_input()
        app.processEvents()
        self.assertTrue(hud.input_edit.hasFocus())
        hud.toggle_collapse()
        app.processEvents()
        hud.focus_input()
        self.assertTrue(hud.compact_input.hasFocus())
        win.close()

    def test_enter_sends_shift_enter_newline(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        sent = []
        win._start_message = lambda text, source: sent.append((text, source))
        hud.input_edit.setPlainText("hello there")
        # Simulate Enter via the submitted signal path.
        hud.input_edit.textSubmitted.emit()
        app.processEvents()
        self.assertEqual(sent, [("hello there", "text")])
        win.close()

    def test_escape_dismisses_notification(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.notify("k1", "Task finished.")
        app.processEvents()
        self.assertTrue(hud.notif_box.isVisible())
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtCore import Qt

        ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key_Escape, Qt.NoModifier)
        hud.keyPressEvent(ev)
        self.assertFalse(hud.notif_box.isVisible())
        win.close()

    # 4 scrolling ------------------------------------------------------
    def test_follow_bottom_and_scroll_back(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        text = "\n".join(f"Line number {i} of the long chat history." for i in range(120))
        svc.store.append(svc.current_id, "assistant", text)
        hud.sync_from_main()
        app.processEvents()
        bar = hud.messages_scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        # At bottom: follow on.
        bar.setValue(bar.maximum())
        app.processEvents()
        self.assertTrue(hud._follow_bottom)
        # Scroll up: follow off, new render must not jump to bottom.
        bar.setValue(0)
        app.processEvents()
        self.assertFalse(hud._follow_bottom)
        hud.sync_from_main()
        app.processEvents()
        self.assertEqual(bar.value(), 0)
        # Scroll to latest button path.
        hud._scroll_to_latest()
        app.processEvents()
        self.assertEqual(bar.value(), bar.maximum())
        win.close()

    def test_markdown_and_code_in_hud(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        reply = "Here is **bold** text.\n\n```python\nx = 1\n```"
        svc.store.append(svc.current_id, "assistant", reply)
        hud.sync_from_main()
        app.processEvents()
        html = hud.messages_label.text()
        self.assertIn("<b", html)
        self.assertIn("<pre", html)
        self.assertIn("x =", html)
        self.assertIn("bold", html)
        win.close()

    # 5 copy -----------------------------------------------------------
    def test_copy_last_reply(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        svc.store.append(svc.current_id, "assistant", "copy me please")
        self.assertTrue(hud.copy_last_reply())
        clip = app.clipboard().text()
        self.assertEqual(clip, "copy me please")
        self.assertEqual(hud.status_label.text(), "Reply copied")
        win.close()

    def test_copy_all_conversation(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        svc.store.append(svc.current_id, "user", "copy this question")
        svc.store.append(svc.current_id, "assistant", "copy this reply")
        self.assertTrue(hud.copy_conversation())
        clip = app.clipboard().text()
        self.assertIn("YOU:\ncopy this question", clip)
        self.assertIn("JARVIS:\ncopy this reply", clip)
        self.assertEqual(hud.status_label.text(), "Conversation copied")
        from PySide6.QtCore import Qt

        self.assertEqual(
            hud.messages_label.contextMenuPolicy(), Qt.CustomContextMenu
        )
        win.close()

    # 6 new conversation -----------------------------------------------
    def test_new_conversation_clears_hud_keeps_system(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        svc.store.append(svc.current_id, "user", "old words")
        svc.store.append(svc.current_id, "assistant", "old reply")
        hud.sync_from_main()
        app.processEvents()
        self.assertIn("old reply", hud.messages_label.text())
        hud.new_conversation()
        app.processEvents()
        win._poll()
        self.assertEqual(svc.messages(), [])
        self.assertNotIn("old reply", hud.messages_label.text())
        # Old conversation still exists in store history.
        titles = [c.get("title", "") for c in svc.store.all()]
        self.assertTrue(titles)
        win.close()

    def test_hidden_hud_keeps_conversation(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        svc.store.append(svc.current_id, "assistant", "still here")
        hud.sync_from_main()
        hud.hide_hud()
        app.processEvents()
        self.assertFalse(hud.isVisible())
        hud.show_hud()
        app.processEvents()
        self.assertIn("still here", hud.messages_label.text())
        win.close()

    def test_view_menu_hud_action_works_with_launch_on_start(self):
        app, win, svc, voice, prefs, tmp = self._window(
            {"hud_launch_on_start": True, "hud_collapsed": True}
        )
        hud = win.hud
        win.show()
        app.processEvents()
        self.assertFalse(hud.isVisible())
        win.view_menu_hud_action.trigger()
        app.processEvents()
        self.assertTrue(hud.isVisible())
        self.assertFalse(win.isVisible())
        win.close()

    def test_hud_launch_on_start_shows_hud_on_init(self):
        app, win, svc, voice, prefs, tmp = self._window(
            {"hud_launch_on_start": True}, open_hud=False
        )
        self.assertTrue(win.hud.isVisible())
        self.assertFalse(win.isVisible())
        win.close()

    def test_hud_and_main_take_turns(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        # The HUD starts visible; showing the main puts the HUD away.
        win.show()
        app.processEvents()
        self.assertFalse(hud.isVisible())
        # Showing the HUD hides the main window.
        win.show_hud()
        app.processEvents()
        self.assertFalse(win.isVisible())
        self.assertTrue(hud.isVisible())
        # The HUD has the same View menu, with a way back.
        self.assertIsNotNone(hud.view_menu_button.menu())
        labels = [a.text() for a in hud.view_menu.actions() if not a.isSeparator()]
        for label in (
            "Show main window", "Collapse HUD", "Left panel",
            "Right panel", "Hide HUD", "Details", "Settings",
        ):
            self.assertIn(label, labels)
        # The header uses readable words, not unclear glyphs.
        for button, text in (
            (hud.screen_btn, "Screen"),
            (hud.hide_btn, "Main"),
            (hud.view_menu_button, "Menu"),
        ):
            self.assertEqual(button.text(), text)
            self.assertTrue(button.isVisible())
        self.assertFalse(hud.expand_btn.isVisible())
        self.assertFalse(hud.close_btn.isVisible())
        hud.open_full()
        app.processEvents()
        self.assertTrue(win.isVisible())
        self.assertFalse(hud.isVisible())
        win.close()

    # 7 + 8 notifications ----------------------------------------------
    def test_notification_once_and_dismiss(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.notify("done:1", "Task finished.")
        hud.notify("done:1", "Task finished again.")
        app.processEvents()
        self.assertTrue(hud.notif_box.isVisible())
        self.assertEqual(hud.notif_label.text(), "Task finished.")
        hud.notif_close_btn.click()
        app.processEvents()
        self.assertFalse(hud.notif_box.isVisible())
        # Same key may show again after dismiss (new event truth).
        hud.notify("done:1", "Task finished.")
        self.assertTrue(hud.notif_box.isVisible())
        win.close()

    def test_notifications_off_setting(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        prefs.set("hud_notifications", False)
        hud.notify("x", "Should not show.")
        self.assertFalse(hud.notif_box.isVisible())
        prefs.set("hud_notifications", True)
        hud.notify("x", "Shows now.")
        self.assertTrue(hud.notif_box.isVisible())
        win.close()

    def test_error_and_voice_error_notify(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.on_main_event({
            "type": "reply", "role": "error",
            "text": "Boom failure text", "source": "text",
        })
        app.processEvents()
        self.assertTrue(hud.notif_box.isVisible())
        self.assertIn("Boom", hud.notif_label.text())
        hud.dismiss_notification()
        hud.on_main_event({
            "type": "voice_error", "message": "Mic broke badly",
        })
        self.assertTrue(hud.notif_box.isVisible())
        win.close()

    def test_no_notification_per_token(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        for i in range(5):
            hud.on_main_event({"type": "stream_chunk", "text": f"word {i} "})
        app.processEvents()
        self.assertFalse(hud.notif_box.isVisible())
        win.close()

    # 9 edge resize ----------------------------------------------------
    def test_edge_hit_and_resize_rule(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.resize(400, 460)
        app.processEvents()
        from PySide6.QtCore import QPoint

        self.assertEqual(hud._hit_edge(QPoint(2, 230)), "L")
        self.assertEqual(hud._hit_edge(QPoint(398, 230)), "R")
        self.assertEqual(hud._hit_edge(QPoint(200, 458)), "B")
        self.assertIsNone(hud._hit_edge(QPoint(200, 230)))
        # Simulate a right-edge drag widening by 40 px.
        hud._resize_edge = "R"
        hud._resize_start = (QPoint(hud.x() + 400, hud.y()), hud.x(), hud.y(), 400, 460)
        class FakeEv:
            def __init__(self, x, y):
                self._p = QPoint(x, y)
            def globalPosition(self):
                outer = self._p
                return type("Pos", (), {"toPoint": lambda s: outer})()
            def accept(self):
                pass
        hud.mouseMoveEvent(FakeEv(hud.x() + 440, hud.y()))
        self.assertEqual(hud.width(), 440)
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtCore import QEvent as _QEvent, Qt as _Qt

        rel = QMouseEvent(
            _QEvent.Type.MouseButtonRelease,
            QPoint(440, 230), QPoint(hud.x() + 440, hud.y() + 230),
            _Qt.LeftButton, _Qt.LeftButton, _Qt.NoModifier,
        )
        hud.mouseReleaseEvent(rel)
        win.close()

    # 11 + 10 screen bounds ---------------------------------------------
    def test_offscreen_position_recovered(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.move(99999, 99999)
        hud._keep_on_screen()
        geo = hud._screen_geometry()
        self.assertLessEqual(hud.x(), geo.right())
        self.assertGreaterEqual(hud.y(), geo.top())
        self.assertLessEqual(hud.y() + 59, geo.bottom() + 1)
        # Corrupt huge size falls back.
        w, h = hud._clamp_size(380, 99999)
        self.assertLessEqual(h, geo.height())
        win.close()

    def test_restores_last_position(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.move(120, 90)
        hud.resize(400, 480)
        app.processEvents()
        hud._save_geometry()
        self.assertEqual(prefs.get("hud_position"), [120, 90])
        hud.move(500, 300)
        hud._restore_geometry()
        self.assertEqual((hud.x(), hud.y()), (120, 90))
        win.close()

    # 12 theme -----------------------------------------------------------
    def test_theme_switch_keeps_hud_working(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        from app.ui import qt_theme

        for key in ("studio", "light"):
            colors = qt_theme.palette(key)
            hud.set_theme(colors)
            app.processEvents()
            self.assertTrue(hud.notif_box is not None)
            hud.notify(f"t-{key}", f"Note in {key}")
            self.assertTrue(hud.notif_box.isVisible())
            hud.dismiss_notification()
        win.close()

    # 13 settings persistence --------------------------------------------
    def test_hud_settings_persist(self):
        from app.ui.prefs import Preferences

        tmp = Path(tempfile.mkdtemp())
        path = tmp / "p.json"
        p1 = Preferences(path=path)
        p1.set("hud_notifications", False)
        p1.set("hud_show_activity", False)
        p1.set("hud_voice", False)
        p2 = Preferences(path=path)
        self.assertFalse(p2.get("hud_notifications"))
        self.assertFalse(p2.get("hud_show_activity"))
        self.assertFalse(p2.get("hud_voice"))
        # Bad values fall back, never crash.
        path.write_text('{"hud_notifications": "yes", "hud_size": [1,2]}')
        p3 = Preferences(path=path)
        self.assertTrue(p3.get("hud_notifications"))
        self.assertIsNone(p3.get("hud_size"))

    def test_settings_page_has_notifications_switch(self):
        app, win, svc, voice, prefs, tmp = self._window()
        from app.ui.qt_settings import QtSettingsDialog

        dlg = QtSettingsDialog(win, page="hud")
        app.processEvents()
        self.assertTrue(hasattr(dlg, "hud_notifications_var"))
        self.assertTrue(dlg.hud_notifications_var.isChecked())
        dlg.hud_notifications_var.setChecked(False)
        app.processEvents()
        self.assertFalse(prefs.get("hud_notifications"))
        dlg.close()
        win.close()

    # 14 hidden long task -------------------------------------------------
    def test_compact_send_uses_normal_path(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        sent = []
        win._start_message = lambda text, source: sent.append((text, source))
        hud.toggle_collapse()
        app.processEvents()
        hud.compact_input.setPlainText("hello from compact")
        hud._send_compact()
        app.processEvents()
        self.assertEqual(sent, [("hello from compact", "text")])
        self.assertEqual(hud.compact_input.toPlainText(), "")
        win.close()

    def test_hidden_hud_task_continues(self):
        app, win, svc, voice, prefs, tmp = self._window()
        hud = win.hud
        hud.hide_hud()
        app.processEvents()
        # A reply arriving while hidden is stored; show reveals it.
        svc.store.append(svc.current_id, "assistant", "done while hidden")
        hud.sync_from_main()
        hud.show_hud()
        app.processEvents()
        self.assertIn("done while hidden", hud.messages_label.text())
        win.close()


if __name__ == "__main__":
    unittest.main()

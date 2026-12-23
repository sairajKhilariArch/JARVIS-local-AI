"""Automated checks for the shared typography, sizing and layout system.

Run offscreen like the other Qt tests:
    QT_QPA_PLATFORM=offscreen QT_QPA_FONTDIR="C:/Windows/Fonts" \
        .venv/Scripts/python.exe -m unittest tests.test_ui_quality

These tests cover the reusable design-system pieces (tokens, theme QSS,
FlowLayout, ElidedLabel/ElidedButton, markdown rendering) and the responsive
behaviour of Chat, Code Studio, Saarthi, Settings and the floating HUD.
"""

import os
import queue
import re
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.ui import design_tokens as tok
from app.ui import qt_render, qt_theme
from app.ui.design_system import (
    Button,
    ElidedButton,
    ElidedLabel,
    FlowWidget,
    icon,
)
from app.ui.hud_window import JarvisHud
from app.ui.prefs import Preferences
from app.ui.qt_settings import QtSettingsDialog
from app.ui.qt_window import QtJarvisWindow
from app.ui.services import DesktopService
from app.ui.store import ConversationStore
from computer_control.folder_access import FolderAccessStore
from tests.test_qt_app import (
    APP,
    FakeAssistant,
    FakeListener,
    FakeVoice,
    FakeWake,
)

LONG_TITLE = (
    "A very long conversation title that must elide cleanly in the sidebar "
    "and header without pushing any control out of place"
)
LONG_REPLY = (
    "This is a long answer with **bold text**, `inline code` and a list so "
    "that wrapping and code blocks are exercised inside the bubble. " * 8
    + "\n\n- item one\n- item two\n\n```python\nprint('hello world')\n```"
)


def settle(rounds=6):
    for _ in range(rounds):
        QApplication.processEvents()
        time.sleep(0.01)


def fits_inside(widget, ancestor, margin=1):
    pos = widget.mapTo(ancestor, QPoint(0, 0))
    return (
        pos.x() >= -margin
        and pos.y() >= -margin
        and pos.x() + widget.width() <= ancestor.width() + margin
        and pos.y() + widget.height() <= ancestor.height() + margin
    )


def label_fits(button):
    needed = button.fontMetrics().horizontalAdvance(button.text())
    return needed <= button.contentsRect().width() + 2


class TypographyTokenTests(unittest.TestCase):
    def test_qss_font_sizes_are_tokenized_and_never_below_floor(self):
        template = qt_theme._STYLESHEET.template
        self.assertIsNone(
            re.search(r"font-size:\s*\d", template),
            "QSS template must use font size tokens, not raw px values",
        )
        palette = qt_theme.palette("studio")
        css = qt_theme.stylesheet(palette)
        sizes = [int(value) for value in re.findall(r"font-size:\s*(\d+)px", css)]
        self.assertTrue(sizes)
        self.assertGreaterEqual(min(sizes), tok.FONT_META_PX)
        self.assertGreaterEqual(tok.FONT_META_PX, 11)
        self.assertLess(tok.FONT_META_PX, tok.FONT_SMALL_PX)
        self.assertLess(tok.FONT_SMALL_PX, tok.FONT_BODY_PX)
        self.assertLess(tok.FONT_BODY_PX, tok.FONT_PROSE_PX)
        self.assertLess(tok.FONT_PROSE_PX, tok.FONT_HEADING_PX)
        self.assertLess(tok.FONT_HEADING_PX, tok.FONT_TITLE_PX)
        self.assertLess(tok.FONT_TITLE_PX, tok.FONT_HERO_PX)

    def test_theme_font_object_follows_tokens(self):
        fonts = qt_theme.fonts()
        self.assertEqual(fonts["title"].pointSize(), tok.FONT_TITLE)
        self.assertEqual(fonts["code"].pointSize(), tok.FONT_CODE)
        self.assertEqual(fonts["brand"].pointSize(), tok.FONT_BRAND)
        self.assertGreaterEqual(fonts["small"].pointSizeF(), 10)
        self.assertGreaterEqual(fonts["body"].pointSizeF(), 11)

    def test_all_themes_share_the_same_typography_structure(self):
        signatures = set()
        for key in qt_theme.THEMES:
            css = qt_theme.stylesheet(qt_theme.palette(key))
            sizes = tuple(
                re.findall(r"font-size:\s*\d+px", css)
            )
            weights = tuple(
                re.findall(r"font-weight:\s*\d+", css)
            )
            signatures.add((sizes, weights))
        self.assertEqual(
            len(signatures),
            1,
            "every theme must use the same font sizes and weights",
        )

    def test_shared_geometry_and_control_tokens_are_centralised(self):
        for name in (
            "CONTROL_PAD_Y",
            "CONTROL_PAD_X",
            "CONTROL_INNER_HEIGHT",
            "CONTROL_HEIGHT",
            "CONTROL_HEIGHT_COMPACT",
            "PANEL_PAD",
            "PANEL_GAP",
            "FLOW_SPACING",
            "FLOW_ROW_SPACING",
            "SCROLLBAR_WIDTH",
            "SCROLLBAR_RADIUS",
            "BREAKPOINT_COMPACT",
            "BREAKPOINT_CONTENT_COMPACT",
            "BREAKPOINT_WIDE",
            "HUD_HEADER_BUTTON_HEIGHT",
            "HUD_COMPACT_HEIGHT",
            "HUD_COMPOSER_HEIGHT",
            "HUD_COLLAPSED_HEIGHT",
            "RADIUS_SMALL",
            "RADIUS_MEDIUM",
            "RADIUS_LARGE",
        ):
            self.assertTrue(
                hasattr(tok, name), f"missing design token {name}"
            )
        self.assertEqual(
            tok.CONTROL_HEIGHT,
            tok.CONTROL_INNER_HEIGHT + 2 * tok.CONTROL_PAD_Y,
        )
        resolved = tok.tokens_for(qt_theme.palette("studio"))
        for key in (
            "control_pad_y",
            "flow_spacing",
            "scrollbar_width",
            "breakpoint_content_compact",
            "hud_collapsed_height",
        ):
            self.assertIn(key, resolved)
        self.assertLess(tok.BREAKPOINT_COMPACT, tok.BREAKPOINT_WIDE)

    def test_markdown_rendering_uses_typography_tokens(self):
        palette = qt_theme.palette("studio")
        html = qt_render.render_markdown(
            "# Heading\n\nBody text.\n\n```python\nprint(1)\n```",
            palette,
            "Segoe UI",
            "Consolas",
        )
        sizes = [int(value) for value in re.findall(r"font-size:\s*(\d+)px", html)]
        self.assertTrue(sizes)
        self.assertGreaterEqual(min(sizes), tok.FONT_META_PX)
        self.assertIn(tok.FONT_CODE_PX, sizes)


class FlowAndElidedControlTests(unittest.TestCase):
    def test_flow_layout_wraps_and_keeps_every_button_label_unclipped(self):
        container = QWidget()
        container.resize(300, 420)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        flow = FlowWidget(spacing=6, row_spacing=6)
        layout.addWidget(flow)
        buttons = []
        for index in range(9):
            button = Button(
                f"Control {index}", kind="secondary",
                colors=qt_theme.palette("studio"),
            )
            flow.flow.addWidget(button)
            buttons.append(button)
        container.show()
        settle(4)

        self.assertGreaterEqual(flow.height(), flow.heightForWidth(flow.width()) - 1)
        rows_narrow = {button.y() for button in buttons}
        self.assertGreaterEqual(len(rows_narrow), 2)
        for button in buttons:
            self.assertGreaterEqual(button.width(), button.sizeHint().width() - 1)
            self.assertTrue(label_fits(button), button.text())
            pos = button.geometry()
            self.assertLessEqual(pos.right(), flow.width())
            self.assertLessEqual(pos.bottom(), flow.height())
        self.assertGreaterEqual(
            flow.minimumHeight(), max(button.geometry().bottom() for button in buttons)
        )

        container.resize(900, 420)
        settle(4)
        rows_wide = {button.y() for button in buttons}
        self.assertLess(len(rows_wide), len(rows_narrow))
        self.assertGreaterEqual(flow.height(), flow.heightForWidth(flow.width()) - 1)
        container.close()
        container.deleteLater()

    def test_elided_label_and_button_keep_full_text_and_tooltip(self):
        colors = qt_theme.palette("studio")
        long_text = "A very long label " * 12
        label = ElidedLabel(long_text)
        label.resize(130, 26)
        label.show()
        settle(2)
        self.assertEqual(label.text(), long_text)
        self.assertEqual(label.toolTip(), long_text)
        self.assertLessEqual(label.minimumSizeHint().width(), 60)
        self.assertLess(label.width(), label.sizeHint().width())

        button = ElidedButton(long_text)
        button.setObjectName("codeTabButton")
        button.setIcon(icon("file-text", colors, 14))
        button.setIconSize(QSize(14, 14))
        button.resize(130, tok.CONTROL_HEIGHT)
        button.show()
        settle(2)
        self.assertEqual(button.text(), long_text)
        self.assertEqual(button.toolTip(), long_text)
        self.assertGreater(button.sizeHint().width(), button.width())
        button.grab()  # custom paint path must not fail
        label.close()
        button.close()
        label.deleteLater()
        button.deleteLater()


class WindowUiQualityTests(unittest.TestCase):
    def setUp(self):
        from config.settings import Settings as _Settings

        old_auto = _Settings.LANGUAGE_AUTO_DETECT
        old_default = _Settings.DEFAULT_REPLY_LANGUAGE
        self.addCleanup(
            lambda: (
                setattr(_Settings, "LANGUAGE_AUTO_DETECT", old_auto),
                setattr(_Settings, "DEFAULT_REPLY_LANGUAGE", old_default),
            )
        )
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base = Path(self.folder.name)

        self.store = ConversationStore(path=self.base / "chats.json")
        self.chat_id = self.store.new(LONG_TITLE)["id"]
        self.store.append(self.chat_id, "user", "Please explain this long project in detail.")
        self.store.append(self.chat_id, "assistant", LONG_REPLY)

        self.access = FolderAccessStore(path=self.base / "access.db")
        allowed = self.base / "Allowed"
        allowed.mkdir()
        self.access.add(str(allowed), can_read=True, can_modify=True)
        self.service = DesktopService(
            assistant=FakeAssistant(answer=LONG_REPLY),
            store=self.store,
            events=queue.Queue(),
            folder_access=self.access,
        )
        self.prefs = Preferences(path=self.base / "prefs.json")
        self.window = QtJarvisWindow(
            service=self.service,
            voice=FakeVoice(),
            wake=FakeWake(),
            prefs=self.prefs,
            voice_listener=FakeListener(),
        )
        self.window.events = self.service.events
        self.window.show()
        self.window._status_timer.stop()
        settle(6)
        self.addCleanup(self._close_window)

    def _close_window(self):
        try:
            self.window.close()
            settle(2)
        except Exception:
            pass

    def _resize(self, width, height):
        self.window.resize(width, height)
        settle(6)

    def test_chat_composer_wraps_and_keeps_controls_inside_at_1280_and_900(self):
        bar = self.window.findChild(FlowWidget, "chatBar")
        self.assertIsNotNone(bar)
        shell = self.window.input_shell
        row_counts = {}
        for width, height in ((1280, 720), (900, 640)):
            self._resize(width, height)
            self.assertTrue(shell.isVisible())
            self.assertGreaterEqual(
                bar.height(), bar.heightForWidth(bar.width()) - 2
            )
            direct = [
                child
                for child in bar.findChildren(QWidget)
                if child.parentWidget() is bar and child.isVisible()
            ]
            self.assertGreaterEqual(len(direct), 6)
            rows = set()
            for widget in direct:
                self.assertTrue(
                    fits_inside(widget, bar),
                    f"{widget.objectName() or type(widget).__name__} clipped at {width}",
                )
                self.assertGreaterEqual(
                    widget.width(),
                    min(widget.sizeHint().width(), widget.minimumWidth()) - 1
                    if isinstance(widget, QComboBox)
                    else widget.sizeHint().width() - 1,
                )
                rows.add(widget.y())
            row_counts[width] = len(rows)
            for control in (
                self.window.attach_button,
                self.window.screen_button,
                self.window.mic_button,
                self.window.model_combo,
                self.window.send_button,
            ):
                self.assertTrue(control.isVisible())
                self.assertTrue(
                    fits_inside(control, bar),
                    f"composer control clipped at {width}",
                )
            for name, chip in self.window._prompt_buttons.items():
                self.assertTrue(chip.isVisible(), name)
                self.assertTrue(label_fits(chip), name)
                self.assertTrue(fits_inside(chip, bar), name)
            for button in (
                self.window.attach_button,
                self.window.screen_button,
                self.window.mic_button,
                self.window.send_button,
            ):
                self.assertGreaterEqual(button.width(), button.sizeHint().width() - 1)
                self.assertTrue(label_fits(button), button.text())
            self.assertGreaterEqual(
                self.window.model_combo.width(),
                self.window.model_combo.minimumSizeHint().width() - 1,
            )
            self.assertLessEqual(
                shell.mapTo(self.window.chat_page, QPoint(0, shell.height())).y(),
                self.window.chat_page.height() + 1,
            )
        self.assertGreaterEqual(row_counts[900], row_counts[1280])

    def test_chat_bubbles_and_action_buttons_fit_at_narrow_width(self):
        self._resize(900, 640)
        chat_view = self.window.chat_view
        action_hosts = chat_view.container.findChildren(FlowWidget, "messageActions")
        self.assertEqual(len(action_hosts), 2)
        for host in action_hosts:
            buttons = [
                child
                for child in host.findChildren(QPushButton)
                if child.parentWidget() is host and child.isVisible()
            ]
            self.assertGreaterEqual(len(buttons), 2)
            self.assertGreaterEqual(
                host.height(), host.heightForWidth(host.width()) - 2
            )
            for button in buttons:
                self.assertGreaterEqual(button.height(), tok.CONTROL_HEIGHT_COMPACT)
                self.assertGreaterEqual(button.width(), button.sizeHint().width() - 1)
                self.assertTrue(label_fits(button), button.text())
                self.assertTrue(fits_inside(button, host))
        bubbles = [
            frame
            for frame in chat_view.container.findChildren(QFrame)
            if frame.objectName() in ("bubbleUser", "bubbleAssistant")
            and frame.isVisible()
        ]
        self.assertEqual(len(bubbles), 2)
        viewport_width = chat_view.viewport().width()
        for bubble in bubbles:
            self.assertLessEqual(bubble.width(), viewport_width + 1)
            self.assertLessEqual(
                bubble.mapTo(chat_view.viewport(), QPoint(bubble.width(), 0)).x(),
                viewport_width + 2,
            )
        for label in chat_view.container.findChildren(QLabel):
            if label.wordWrap() and label.isVisible():
                self.assertLessEqual(
                    label.width(),
                    max(
                        (b.width() for b in bubbles if b.isAncestorOf(label)),
                        default=viewport_width,
                    ),
                )

    def test_long_titles_elide_with_full_tooltips_and_header_reflows(self):
        self._resize(900, 640)
        title = self.window.title_var
        self.assertIsInstance(title, ElidedLabel)
        self.assertEqual(title.text(), LONG_TITLE)
        self.assertEqual(title.toolTip(), LONG_TITLE)
        self.assertLessEqual(title.minimumSizeHint().width(), 60)
        self.assertLess(title.width(), title.sizeHint().width())
        self.assertFalse(self.window._center_header_wide)
        center = self.window.pages.parentWidget()
        header = self.window.findChild(QFrame, "headerBar")
        for widget in (
            title,
            self.window.subtitle_label,
            self.window.workspace_title,
        ):
            self.assertTrue(fits_inside(widget, center), widget.objectName())
            self.assertTrue(fits_inside(widget, header), widget.objectName())

        self._resize(1440, 900)
        self.assertTrue(self.window._center_header_wide)
        self.assertLessEqual(header.height(), 84)
        for widget in (
            title,
            self.window.subtitle_label,
            self.window.workspace_title,
            self.window._workspace_buttons["Chat"],
            self.window._workspace_buttons["Code"],
            self.window.view_menu_button,
        ):
            self.assertTrue(widget.isVisible())
            self.assertTrue(fits_inside(widget, header), type(widget).__name__)
        project_label = self.window.sidebar_project_label
        self.assertIsInstance(project_label, ElidedLabel)
        self.assertTrue(project_label.toolTip())
        items = [self.window.history.item(i) for i in range(self.window.history.count())]
        self.assertTrue(items)
        self.assertIn(LONG_TITLE, items[0].toolTip())
        self.assertIn("message", items[0].toolTip())

    def test_code_studio_toolbar_and_tabs_fit_at_900(self):
        self._resize(900, 640)
        self.window._set_workspace_mode("Code", save=False)
        settle(6)
        files = []
        for index in range(4):
            path = self.base / f"a_very_long_module_filename_for_tab_layout_checks_{index:02d}.py"
            path.write_text(f"def sample_{index}():\n    return {index}\n", encoding="utf-8")
            files.append(path)
        for path in files:
            self.window._code_open_file(path)
            settle(2)
        self.assertEqual(self.window._code_active, str(files[-1]))

        tools = getattr(self.window, "code_tools_bar", None)
        if tools is not None:
            self.assertGreaterEqual(tools.height(), tools.heightForWidth(tools.width()) - 2)
            for button in tools.findChildren(QPushButton):
                if not button.isVisible():
                    continue
                self.assertTrue(fits_inside(button, tools), button.text())
                self.assertGreaterEqual(button.width(), button.sizeHint().width() - 1)
                self.assertTrue(label_fits(button), button.text())

        tabs = [tab for tab in self.window._code_tab_buttons.values() if tab.isVisible()]
        self.assertEqual(len(tabs), 4)
        for tab in tabs:
            self.assertIsInstance(tab, ElidedButton)
            self.assertEqual(tab.objectName(), "codeTabButton")
            self.assertGreaterEqual(tab.width(), 44)
            self.assertLessEqual(tab.width(), 180)
            self.assertTrue(tab.toolTip())
            self.assertTrue(fits_inside(tab, self.window.code_tabs_bar))
            self.assertGreaterEqual(tab.height(), tok.CONTROL_HEIGHT)
        self.assertIsInstance(self.window.code_file_label, ElidedLabel)
        self.assertIn("a_very_long_module_filename", self.window.code_file_label.toolTip())
        self.assertEqual(self.window.code_file_label.property("role"), "muted")

    def test_saarthi_header_reflows_between_compact_and_wide(self):
        self._resize(900, 640)
        self.window.sidebar_saarthi_btn.click()
        settle(6)
        page = self.window.saarthi_page
        header = page._header
        self.assertTrue(page._header_compact)
        for widget in (
            page._header_title,
            page._header_subtitle,
            page.connection_badge,
            page.check_button,
        ):
            self.assertTrue(widget.isVisible())
            self.assertTrue(fits_inside(widget, header), type(widget).__name__)
        self.assertTrue(page._header_subtitle.wordWrap())
        self.assertGreaterEqual(
            page._header_subtitle.height(),
            page._header_subtitle.fontMetrics().height() - 1,
        )
        self.assertGreaterEqual(page.check_button.width(), page.check_button.sizeHint().width() - 1)
        self.assertGreater(
            page._header_title.geometry().top(),
            page.check_button.geometry().bottom(),
        )

        self._resize(1600, 900)
        self.assertFalse(page._header_compact)
        self.assertGreaterEqual(page.width(), tok.BREAKPOINT_CONTENT_COMPACT)
        for widget in (
            page._header_title,
            page._header_subtitle,
            page.connection_badge,
            page.check_button,
        ):
            self.assertTrue(fits_inside(widget, header), type(widget).__name__)
        self.assertLessEqual(
            abs(page._header_title.geometry().top() - page.check_button.geometry().top()),
            8,
        )

        self._resize(900, 640)
        self.assertTrue(page._header_compact)

    def test_hud_shows_one_input_area_in_expanded_and_collapsed_states(self):
        hud = JarvisHud(self.window)
        self.addCleanup(hud.shutdown)
        self.addCleanup(hud.close)
        hud.resize(320, 460)
        hud.show()
        settle(6)

        self.assertTrue(hud.composer.isVisible())
        self.assertEqual(hud.compact_row.height(), 0)
        self.assertFalse(hud.compact_mic_btn.isVisible())
        self.assertFalse(hud.compact_new_btn.isVisible())
        for widget in (
            hud.attach_btn,
            hud.mic_btn,
            hud.send_btn,
            hud.input_edit,
        ):
            if widget.isVisible():
                self.assertTrue(fits_inside(widget, hud.composer))
                if isinstance(widget, QPushButton):
                    self.assertGreaterEqual(widget.width(), widget.sizeHint().width() - 1)
                    self.assertTrue(label_fits(widget), widget.text())
        for button in (hud.screen_btn, hud.hide_btn, hud.view_menu_button):
            if button.isVisible():
                self.assertGreaterEqual(button.width(), button.sizeHint().width() - 1)
                self.assertTrue(fits_inside(button, hud))

        hud.toggle_collapse()
        settle(6)
        self.assertTrue(hud._collapsed)
        self.assertEqual(hud.height(), tok.HUD_COLLAPSED_HEIGHT)
        self.assertFalse(hud.composer.isVisible())
        self.assertTrue(hud.compact_row.isVisible())
        self.assertTrue(hud.compact_mic_btn.isVisible())
        self.assertTrue(hud.compact_new_btn.isVisible())
        self.assertTrue(fits_inside(hud.compact_mic_btn, hud))
        self.assertTrue(fits_inside(hud.compact_input, hud))
        self.assertGreaterEqual(
            hud.compact_input.viewport().width(),
            hud.compact_input.fontMetrics()
            .horizontalAdvance(hud.compact_input.placeholderText()) - 1,
        )
        self.assertGreaterEqual(
            hud.compact_mic_btn.width(), hud.compact_mic_btn.sizeHint().width() - 1
        )
        self.assertGreaterEqual(
            hud.compact_new_btn.width(), hud.compact_new_btn.sizeHint().width() - 1
        )

        hud.toggle_collapse()
        settle(6)
        self.assertFalse(hud._collapsed)
        self.assertTrue(hud.composer.isVisible())
        self.assertFalse(hud.compact_mic_btn.isVisible())
        self.assertEqual(hud.compact_row.height(), 0)

    def test_settings_pages_do_not_overflow_at_narrow_size(self):
        dialog = QtSettingsDialog(self.window, access_store=self.access)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.resize(900, 640)
        dialog.show()
        settle(4)
        for key in ("general", "ai", "voice", "access", "hud", "code", "saarthi", "bars", "about"):
            if key not in dialog._pages:
                continue
            dialog._show_page(key)
            settle(3)
            scroll = dialog.stack.currentWidget()
            inner = scroll.widget()
            self.assertLessEqual(
                inner.width(), scroll.viewport().width() + 1, key
            )
            for widget in inner.findChildren(QWidget):
                if not widget.isVisible():
                    continue
                if isinstance(widget, ElidedButton):
                    self.assertTrue(widget.toolTip(), f"{key}: elided button needs tooltip")
                    continue
                if isinstance(widget, (QPushButton, QComboBox)):
                    self.assertLessEqual(
                        widget.mapTo(inner, QPoint(widget.width(), 0)).x(),
                        inner.width() + 2,
                        f"{key}: {widget.objectName() or type(widget).__name__} overflows",
                    )
                    if isinstance(widget, QPushButton) and widget.text():
                        self.assertGreaterEqual(
                            widget.width(),
                            min(widget.sizeHint().width(), inner.width()) - 1,
                            f"{key}: {widget.text()} squeezed",
                        )
        self.assertEqual(dialog.width(), 900)

    def test_theme_switch_refreshes_icons_and_role_based_labels(self):
        colors = self.window.colors
        self.assertEqual(self.window.screen_button.property("dsIconName"), "eye")
        before_icon = self.window.screen_button.icon().cacheKey()
        self.assertEqual(self.window.title_var.property("role"), None)
        self.assertEqual(self.window.subtitle_label.property("role"), "subtle")
        self.assertEqual(self.window.workspace_title.property("role"), None)
        self.assertEqual(self.window.sidebar_project_label.property("role"), "sidebarProject")

        self.window.set_theme("light")
        settle(4)
        self.assertNotEqual(self.window.colors["name"], colors["name"])
        self.assertNotEqual(
            self.window.screen_button.icon().cacheKey(),
            before_icon,
            "theme switch must retint applied icons",
        )
        self.assertEqual(self.window.screen_button.property("dsIconName"), "eye")
        self.assertEqual(self.window.subtitle_label.property("role"), "subtle")
        self.assertEqual(self.window.sidebar_project_label.property("role"), "sidebarProject")
        self.window.set_theme("studio")
        settle(2)


if __name__ == "__main__":
    unittest.main()

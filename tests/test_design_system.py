"""
Universal design system tests (Phase: unified UI).

Components are tested independently offscreen: token values, button
kinds, icon button sizing, card kinds, badge, segmented control,
switch geometry/states, and that every palette produces a working
stylesheet with no leftover $token placeholders. Theme switching and
switch persistence go through the real Preferences defaults.
"""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.ui import design_tokens as tok
from app.ui import qt_theme
from app.ui.design_system import (
    Badge, Button, Card, IconButton, SegmentedControl, Switch,
    apply_switch_theme, heading_label, icon,
)


class TokenTests(unittest.TestCase):
    def test_token_values_are_one_scale(self):
        self.assertEqual(
            (tok.SPACE_1, tok.SPACE_2, tok.SPACE_3, tok.SPACE_4),
            (4, 8, 12, 16),
        )
        self.assertLess(tok.RADIUS_SMALL, tok.RADIUS_MEDIUM)
        self.assertLess(tok.RADIUS_MEDIUM, tok.RADIUS_LARGE)
        self.assertEqual(tok.CONTROL_HEIGHT_SMALL, 28)
        self.assertEqual(tok.ICON_BUTTON_SIZE, 34)
        tokens = tok.tokens_for(qt_theme.palette("studio"))
        self.assertEqual(tokens["accent"], "#F5C842")
        self.assertEqual(tokens["radius_medium"], tok.RADIUS_MEDIUM)
        self.assertEqual(tokens["control_height"], tok.CONTROL_HEIGHT)

    def test_every_palette_stylesheet_has_no_placeholders(self):
        for key in qt_theme.DARK_THEMES + qt_theme.LIGHT_THEMES:
            css = qt_theme.stylesheet(qt_theme.palette(key))
            self.assertNotIn("$", css, key)
            self.assertIn("workspaceButton", css)
            self.assertIn("border-radius: 8px", css)


class ComponentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_button_kinds_and_icon(self):
        colors = qt_theme.palette("studio")
        primary = Button("Save", kind="primary", colors=colors)
        self.assertEqual(primary.objectName(), "primary")
        self.assertEqual(primary.minimumHeight(), tok.CONTROL_HEIGHT)
        danger = Button("Delete", kind="danger", colors=colors)
        self.assertEqual(danger.objectName(), "danger")
        ghost = Button("More", kind="tertiary", icon_name="settings",
                       colors=colors)
        self.assertEqual(ghost.objectName(), "ghost")
        self.assertFalse(ghost.icon().isNull())
        self.assertEqual(ghost.focusPolicy(), Qt.StrongFocus)

    def test_icon_button_size_and_tip(self):
        colors = qt_theme.palette("studio")
        btn = IconButton("settings", colors=colors, tool_tip="Settings")
        self.assertEqual(btn.objectName(), "iconButton")
        self.assertEqual(btn.width(), tok.ICON_BUTTON_SIZE)
        self.assertEqual(btn.height(), tok.ICON_BUTTON_SIZE)
        self.assertEqual(btn.toolTip(), "Settings")
        self.assertFalse(btn.icon().isNull())

    def test_card_kinds(self):
        self.assertEqual(Card().objectName(), "section")
        self.assertEqual(Card("alt").objectName(), "runCard")
        self.assertEqual(Card("elevated").objectName(), "inputCard")

    def test_badge_and_heading(self):
        badge = Badge("Ready", kind="ok")
        self.assertEqual(badge.objectName(), "statusPill")
        self.assertEqual(badge.property("kind"), "ok")
        label = heading_label("Settings", level=2)
        self.assertEqual(label.objectName(), "settingTitle")
        self.assertEqual(label.text(), "Settings")

    def test_segmented_control(self):
        seg = SegmentedControl([("chat", "Chat"), ("code", "Code")])
        self.assertEqual(seg.current_key(), "chat")
        self.assertTrue(seg.set_current("code"))
        self.assertEqual(seg.current_key(), "code")
        self.assertFalse(seg.set_current("nope"))
        checked = [b for b in seg.buttons() if b.isChecked()]
        self.assertEqual(len(checked), 1)

    def test_switch_geometry_and_states(self):
        colors = qt_theme.palette("studio")
        apply_switch_theme(colors)
        sw = Switch(parent=None, colors=colors)
        self.assertEqual(sw.width(), tok.SWITCH_WIDTH)
        self.assertEqual(sw.height(), tok.SWITCH_HEIGHT)
        self.assertEqual(sw.state_label(), "Off")
        self.assertEqual(sw.toolTip(), "Off")
        sw.setChecked(True)
        self.assertEqual(sw.state_label(), "On")
        self.assertEqual(sw.toolTip(), "On")
        self.assertEqual(sw.focusPolicy(), Qt.StrongFocus)
        sw.setEnabled(False)
        self.assertFalse(sw.isEnabled())

    def test_icons_exist_for_all_palettes(self):
        for key in ("studio", "light_blue", "dark_rose"):
            colors = qt_theme.palette(key)
            for name in ("home", "settings", "mic", "code"):
                self.assertFalse(icon(name, colors, 18).isNull(), name)

    def test_hud_button_kinds_keep_object_names(self):
        for kind, object_name in (
            ("hud_primary", "hudSendButton"),
            ("hud_text", "hudOpenButton"),
            ("hud_attach", "hudAttachButton"),
            ("ai", "aiAction"),
            ("code_tab", "codeTabButton"),
        ):
            button = Button("X", kind=kind)
            self.assertEqual(button.objectName(), object_name)

    def test_theme_switch_keeps_switch_working(self):
        # Simulate Settings theme switch: new palette, apply, toggle.
        for key in ("light_teal", "dark_violet"):
            colors = qt_theme.palette(key)
            qt_theme.apply(self.app, colors)
            apply_switch_theme(colors)
            sw = Switch(colors=colors)
            sw.setChecked(True)
            self.assertTrue(sw.isChecked())
            self.assertEqual(sw.state_label(), "On")


if __name__ == "__main__":
    unittest.main()

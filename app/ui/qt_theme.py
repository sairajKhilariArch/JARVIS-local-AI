"""
Qt theme for the PySide6 desktop application.

The Tk theme file still powers the legacy window. This module holds the same
palettes (light by default) plus the stylesheet and font helpers used by the
Qt UI.
"""

from string import Template

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication


# One design system. Same colour meaning in every theme.
# Dark = new default. Light keeps the same meanings on a light base.
# Functional colours stay the same in both.

_DARK = {
    "name": "Studio dark",
    "background": "#111827",
    "sidebar": "#182235",
    "panel": "#202E45",
    "panel_alt": "#293B55",
    "card": "#202E45",
    "card_hover": "#293B55",
    "elevated": "#293B55",
    "border": "#42536C",
    "border_soft": "#33445E",
    "text": "#F1F5F9",
    "muted": "#A8B5C7",
    "subtle": "#7E90A8",
    "accent": "#F5C842",
    "accent_dark": "#B78A12",
    "accent_soft": "#3D3212",
    "accent_dim": "#8A6D1F",
    "success": "#22C55E",
    "info": "#38BDF8",
    "warning": "#F59E0B",
    "error": "#EF4444",
    "danger": "#EF4444",
    "ai": "#A78BFA",
    "ai_soft": "#342E52",
    "user": "#F5C842",
    "assistant": "#A78BFA",
    "selection": "#26365A",
    "on_accent": "#111827",
    "on_success": "#052E16",
    "on_danger": "#FFFFFF",
    "on_ai": "#1E1840",
    "primary_text": "#111827",
    "secondary": "#42536C",
    "error_bg": "#3A1D22",
    "error_border": "#7F2D33",
    "error_text": "#FECACA",
    "code_keyword": "#7EE787",
    "code_string": "#F5C842",
    "code_number": "#FF9F68",
    "code_comment": "#8AA0B8",
    "focus": "#38BDF8",
}

_LIGHT = {
    "name": "Light",
    "background": "#F1F5F9",
    "sidebar": "#E2E8F0",
    "panel": "#FFFFFF",
    "panel_alt": "#E8EEF5",
    "card": "#FFFFFF",
    "card_hover": "#E8EEF5",
    "elevated": "#FFFFFF",
    "border": "#94A3B8",
    "border_soft": "#CBD5E1",
    "text": "#172231",
    "muted": "#475569",
    "subtle": "#64748B",
    "accent": "#B78A12",
    "accent_dark": "#8A6D1F",
    "accent_soft": "#FEF3C7",
    "accent_dim": "#F5C842",
    "success": "#16A34A",
    "info": "#0284C7",
    "warning": "#D97706",
    "error": "#DC2626",
    "danger": "#DC2626",
    "ai": "#7C3AED",
    "ai_soft": "#EDE9FE",
    "user": "#B45309",
    "assistant": "#7C3AED",
    "selection": "#DBEAFE",
    "on_accent": "#FFFFFF",
    "on_success": "#FFFFFF",
    "on_danger": "#FFFFFF",
    "on_ai": "#FFFFFF",
    "primary_text": "#FFFFFF",
    "secondary": "#64748B",
    "error_bg": "#FEF2F2",
    "error_border": "#FECACA",
    "error_text": "#7F1D1D",
    "code_keyword": "#15803D",
    "code_string": "#B45309",
    "code_number": "#C2410C",
    "code_comment": "#64748B",
    "focus": "#0284C7",
}

PALETTES = {
    "studio": _DARK,
    "dark": _DARK,
    "light": _LIGHT,
    "cyan": {
        **_DARK,
        "name": "Midnight cyan",
        "background": "#0B1220",
        "sidebar": "#111C30",
        "panel": "#16243C",
        "panel_alt": "#1E2F4D",
        "card": "#16243C",
        "card_hover": "#1E2F4D",
        "elevated": "#1E2F4D",
        "border": "#2E4A6B",
        "border_soft": "#23405E",
        "accent": "#38BDF8",
        "accent_soft": "#0F2F3D",
        "accent_dim": "#0369A1",
        "assistant": "#38BDF8",
        "user": "#38BDF8",
        "selection": "#173A52",
    },
    "blue": {
        **_DARK,
        "name": "Electric blue",
        "background": "#0D1526",
        "sidebar": "#141F38",
        "panel": "#1B2947",
        "panel_alt": "#24365C",
        "card": "#1B2947",
        "card_hover": "#24365C",
        "elevated": "#24365C",
        "border": "#35507C",
        "border_soft": "#2A4066",
        "accent": "#60A5FA",
        "accent_soft": "#1E2A4A",
        "accent_dim": "#2563EB",
        "assistant": "#60A5FA",
        "user": "#60A5FA",
        "selection": "#1B2B58",
    },
}

THEMES = tuple(PALETTES)

# Derived code colours keep syntax highlighting readable in both themes.
_CODE_KEYWORD = {
    "studio": "#7ee787",
    "light": "#15803d",
    "cyan": "#7ee787",
    "blue": "#9ee7a8",
}
_CODE_STRING = {
    "studio": "#f2c94c",
    "light": "#b45309",
    "cyan": "#f4bc55",
    "blue": "#f4bc55",
}
_CODE_NUMBER = {
    "studio": "#ff9f68",
    "light": "#c2410c",
    "cyan": "#ff9f68",
    "blue": "#ffb86b",
}
_CODE_COMMENT = {
    "studio": "#8b8796",
    "light": "#66788d",
    "cyan": "#6f8ba8",
    "blue": "#7f92b8",
}


def palette(name="studio"):
    """Return a copy of a named palette, or the studio dark default."""

    return dict(PALETTES.get(name, PALETTES["studio"]))


def _family():
    """Pick a real, modern Windows font family when available."""

    try:
        families = set(QFontDatabase.families())
    except Exception:
        return "Segoe UI"

    for name in ("Segoe UI", "Segoe UI Variable Text", "Inter", "Helvetica Neue"):
        if name in families:
            return name

    return "Segoe UI"


def _code_family():
    try:
        families = set(QFontDatabase.families())
    except Exception:
        return "Cascadia Mono"

    for name in ("Cascadia Mono", "Consolas", "JetBrains Mono", "Courier New"):
        if name in families:
            return name

    return "Courier New"


def fonts():
    """A consistent set of QFont objects for the Qt window and dialogs."""

    family = _family()
    code_family = _code_family()

    def make(size, weight="normal", italic=False, family_name=None):
        font = QFont(family_name or family)
        font.setPointSize(size)
        if weight == "bold":
            font.setBold(True)
        if italic:
            font.setItalic(True)
        return font

    return {
        "tiny": make(9, family_name=family),
        "small": make(10, family_name=family),
        "body": make(11, family_name=family),
        "bold": make(11, "bold", family_name=family),
        "heading": make(15, "bold", family_name=family),
        "brand": make(20, "bold", family_name=family),
        "title": make(18, "bold", family_name=family),
        "hero": make(24, "bold", family_name=family),
        "code": make(11, family_name=code_family),
        "family": family,
        "code_family": code_family,
    }


def _palette_object(colors):
    palette = QPalette()
    window = QColor(colors["background"])
    base = QColor(colors["panel"])
    alt = QColor(colors["panel_alt"])
    text = QColor(colors["text"])
    muted = QColor(colors["muted"])
    accent = QColor(colors["accent"])
    selection = QColor(colors["selection"])

    palette.setColor(QPalette.ColorRole.Window, window)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, base)
    palette.setColor(QPalette.ColorRole.AlternateBase, alt)
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.Button, alt)
    palette.setColor(QPalette.ColorRole.ButtonText, text)
    palette.setColor(QPalette.ColorRole.Highlight, selection)
    palette.setColor(QPalette.ColorRole.HighlightedText, text)
    palette.setColor(QPalette.ColorRole.ToolTipBase, base)
    palette.setColor(QPalette.ColorRole.ToolTipText, text)
    palette.setColor(QPalette.ColorRole.PlaceholderText, muted)
    palette.setColor(QPalette.ColorRole.Link, accent)
    return palette


_STYLESHEET = Template(
    """
QWidget {
    color: $text;
    font-family: "Segoe UI", "Segoe UI Variable Text", sans-serif;
    font-size: 11px;
}
QMainWindow, QDialog {
    background: $background;
}
QDialog QLabel {
    background: transparent;
}
QFrame#sidebar {
    background: $sidebar;
    border: none;
}
QFrame#activityPanel {
    background: $panel;
    border: none;
}
QFrame#sidebar {
    border-right: 1px solid $border_soft;
}
QPushButton#navButton, QPushButton#navLabel {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: $muted;
    text-align: left;
}
QPushButton#navButton {
    font-size: 15px;
    padding: 4px;
    text-align: center;
}
QPushButton#navLabel {
    font-size: 12px;
    padding: 4px 8px;
}
QPushButton#navButton:hover, QPushButton#navLabel:hover {
    background: $panel_alt;
    color: $text;
}
QPushButton#navButton:checked, QPushButton#navLabel:checked {
    background: $selection;
    border: 1px solid $info;
    color: $text;
    font-weight: bold;
}
QPushButton#navButton:focus, QPushButton#navLabel:focus {
    border: 2px solid $focus;
}
QPushButton#sidebarCollapse {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: $muted;
    font-size: 14px;
}
QPushButton#sidebarCollapse:hover {
    background: $panel_alt;
    color: $text;
}
QFrame#statusBar {
    background: $sidebar;
    border: none;
    border-top: 1px solid $border_soft;
}
QFrame#queueCard {
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 10px;
}
QLineEdit#contextSearch {
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 8px;
    padding: 6px 10px;
}
QTreeWidget#fileTree {
    background: $panel;
    border: 1px solid $border_soft;
    border-radius: 8px;
    alternate-background-color: $panel_alt;
    outline: none;
}
QTreeWidget#fileTree::item {
    padding: 3px 6px;
    color: $text;
}
QTreeWidget#fileTree::item:selected {
    background: $selection;
    color: $text;
}
QPlainTextEdit#codeEditor {
    background: $panel;
    border: 1px solid $border_soft;
    border-radius: 8px;
    padding: 8px 10px;
    selection-background-color: $selection;
    selection-color: $text;
}
QPlainTextEdit#gitStatus, QPlainTextEdit#codeAiReply {
    background: $panel;
    border: 1px solid $border_soft;
    border-radius: 8px;
    padding: 6px 8px;
    selection-background-color: $selection;
    selection-color: $text;
}
QStackedWidget#workspacePages {
    background: $background;
}
QWidget#lineNumberArea {
    background: $panel_alt;
    color: $subtle;
}
QPlainTextEdit#terminalView {
    background: $background;
    border: 1px solid $border_soft;
    border-radius: 8px;
    padding: 8px 10px;
    selection-background-color: $selection;
    selection-color: $text;
}
QFrame#activityPanel QScrollArea {
    background: transparent;
    border: none;
}
QFrame#activityPanel QScrollArea QWidget {
    background: transparent;
}
QFrame#center {
    background: $background;
}
QFrame#headerBar {
    background: $background;
    border: none;
    border-bottom: 1px solid $border_soft;
}
QFrame#searchShell {
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 9px;
}
QFrame#statusPill {
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 10px;
}
QLabel#statusPillText {
    color: $muted;
}
QFrame#logo, QFrame#logoLarge {
    background: $accent;
    border-radius: 12px;
}
QFrame#logoLarge {
    border-radius: 20px;
}
QFrame#section {
    background: $panel;
    border: 1px solid $border_soft;
    border-radius: 10px;
}
QFrame#row {
    background: transparent;
    border: none;
}
QFrame#inputCard {
    background: $card;
    border: 1px solid $border;
    border-radius: 14px;
}
QFrame#recordingBar {
    background: $panel_alt;
    border: none;
}
QFrame#welcomeCard {
    background: $panel;
    border: 1px solid $border_soft;
    border-radius: 16px;
}
QFrame#runCard {
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 10px;
}
QFrame#bubbleUser {
    background: $selection;
    border: 1px solid $accent_dim;
    border-radius: 16px;
}
QFrame#bubbleAssistant {
    background: $card;
    border: 1px solid $border_soft;
    border-radius: 16px;
}
QFrame#bubbleError {
    background: $error_bg;
    border: 1px solid $error_border;
    border-radius: 16px;
}
QLabel#chatUser {
    color: $user;
    font-weight: bold;
}
QLabel#chatAssistant {
    color: $assistant;
    font-weight: bold;
}
QLabel#chatError {
    color: $error;
    font-weight: bold;
}
QLabel#chatTool {
    color: $muted;
}
QLabel#chatTool[ok="true"] {
    color: $success;
}
QLabel#chatTool[ok="false"] {
    color: $error;
}
QLabel#chatTool[ok="wait"] {
    color: $warning;
}
QLabel#bubbleTextUser {
    color: $text;
}
QLabel#bubbleTextAssistant {
    color: $text;
}
QLabel#bubbleTextError {
    color: $error_text;
}
QLabel#thinking {
    color: $accent;
    font-weight: bold;
}
QLabel#statusPill {
    color: $muted;
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 10px;
    padding: 4px 10px;
}
QLabel#activityNow {
    color: $accent;
    font-weight: bold;
}
QPushButton {
    background: $elevated;
    color: $text;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 7px 12px;
}
QPushButton:hover {
    background: $card_hover;
    border: 1px solid $info;
}
QPushButton:pressed {
    background: $selection;
}
QPushButton:focus {
    border: 2px solid $focus;
}
QPushButton:disabled {
    color: $subtle;
    background: $panel;
    border: 1px solid $border_soft;
}
QPushButton#primary {
    background: $accent;
    color: $primary_text;
    border: 1px solid $accent_dark;
    font-weight: bold;
}
QPushButton#primary:hover {
    background: $accent_dim;
    border: 1px solid $accent_dark;
}
QPushButton#primary:pressed {
    background: $accent_dark;
    color: $on_accent;
}
QPushButton#secondary {
    background: $secondary;
    color: $text;
    border: 1px solid $border;
    font-weight: bold;
}
QPushButton#secondary:hover {
    background: $elevated;
    border: 1px solid $info;
}
QPushButton#success {
    background: $success;
    color: $on_success;
    border: 1px solid $success;
    font-weight: bold;
}
QPushButton#success:hover {
    background: $success;
    border: 1px solid $text;
}
QPushButton#aiAction {
    background: $ai;
    color: $on_ai;
    border: 1px solid $ai;
    font-weight: bold;
}
QPushButton#aiAction:hover {
    background: $ai;
    border: 1px solid $text;
}
QPushButton#danger {
    background: $danger;
    color: $on_danger;
    border: 1px solid $danger;
    font-weight: bold;
}
QPushButton#danger:hover {
    background: $danger;
    border: 2px solid $text;
}
QPushButton#danger:pressed {
    background: $error;
}
QPushButton#ghost {
    background: transparent;
    border: 1px solid transparent;
    color: $muted;
}
QPushButton#ghost:hover {
    background: $panel_alt;
    border: 1px solid $border_soft;
    color: $text;
}
QFrame#modeSwitch {
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 9px;
}
QPushButton#modeSegment {
    background: transparent;
    border: none;
    border-radius: 6px;
    color: $muted;
    padding: 4px 12px;
    font-weight: bold;
}
QPushButton#modeSegment:hover {
    color: $text;
}
QPushButton#modeSegment:checked {
    background: $accent_soft;
    color: $accent;
}
QPushButton#promptChip {
    background: transparent;
    border: 1px solid $border_soft;
    border-radius: 7px;
    color: $muted;
    padding: 2px 9px;
}
QPushButton#promptChip:hover {
    color: $text;
    border: 1px solid $border;
}
QPushButton#promptChip:checked {
    background: $accent_soft;
    border: 1px solid $accent_dim;
    color: $accent;
}
QComboBox#modelCombo {
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 7px;
    padding: 3px 8px;
}
QPushButton#fileBadge {
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 7px;
    color: $accent;
    padding: 3px 7px;
    text-align: left;
    font-size: 9px;
}
QPushButton#fileBadge:hover {
    background: $card_hover;
    border: 1px solid $accent_dim;
}
QPushButton#iconButton {
    background: transparent;
    border: 1px solid transparent;
    color: $muted;
    font-weight: bold;
    padding: 4px 8px;
}
QPushButton#iconButton:hover {
    background: $panel_alt;
    border: 1px solid $border_soft;
    color: $text;
}
QPushButton#copyButton {
    background: transparent;
    border: 1px solid transparent;
    color: $subtle;
    font-size: 9px;
    padding: 1px 6px;
}
QPushButton#copyButton:hover {
    background: $panel_alt;
    border: 1px solid $border_soft;
    color: $text;
}
QLineEdit, QPlainTextEdit {
    background: $panel;
    color: $text;
    border: 1px solid $border;
    border-radius: 9px;
    padding: 8px 10px;
    selection-background-color: $selection;
    selection-color: $text;
}
QLineEdit:focus, QPlainTextEdit:focus {
    border: 2px solid $focus;
}
QComboBox:focus {
    border: 2px solid $focus;
}
QLineEdit:disabled, QPlainTextEdit:disabled {
    color: $subtle;
    background: $panel;
}
QPlainTextEdit#input {
    background: $card;
    border: 1px solid $border;
    border-radius: 10px;
    padding: 10px 12px;
}
QPlainTextEdit#input:focus {
    border: 1px solid $accent;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 0px;
}
QScrollBar::handle:vertical {
    background: $border;
    min-height: 30px;
    border-radius: 5px;
}
QScrollBar::handle:vertical:hover {
    background: $accent_dim;
}
QScrollBar::add-line, QScrollBar::sub-line {
    height: 0px;
    background: transparent;
}
QScrollBar::add-page, QScrollBar::sub-page {
    background: transparent;
}
QListWidget#history {
    background: transparent;
    border: none;
    outline: none;
}
QListWidget#history::item {
    padding: 8px 10px;
    margin: 1px 4px;
    border-radius: 7px;
    color: $muted;
}
QListWidget#history::item:hover {
    background: $panel_alt;
    color: $text;
}
QListWidget#history::item:selected {
    background: $selection;
    color: $text;
}
QCheckBox {
    spacing: 8px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid $border;
    background: $panel;
}
QCheckBox::indicator:checked {
    background: $accent;
    border: 1px solid $accent;
}
QCheckBox#switch {
    spacing: 0px;
}
QCheckBox#switch::indicator {
    width: 38px;
    height: 20px;
    border-radius: 10px;
    border: 1px solid $border;
    background: $secondary;
}
QCheckBox#switch::indicator:unchecked {
    background: $secondary;
    border: 1px solid $border;
}
QCheckBox#switch::indicator:checked {
    background: $success;
    border: 1px solid $success;
}
QCheckBox#switch::indicator:hover {
    border: 2px solid $info;
}
QCheckBox#switch::indicator:focus {
    border: 2px solid $focus;
}
QCheckBox#switch::indicator:disabled {
    background: $panel;
    border: 1px solid $border_soft;
}
QLabel#switchState {
    color: $muted;
    font-weight: bold;
    min-width: 28px;
}
QLabel#settingTitle {
    color: $text;
    font-weight: bold;
}
QLabel#settingNote {
    color: $subtle;
}
QComboBox {
    background: $panel;
    color: $text;
    border: 1px solid $border;
    border-radius: 7px;
    padding: 6px 8px;
    min-width: 140px;
}
QComboBox::drop-down {
    width: 24px;
    border: none;
}
QComboBox::down-arrow {
    width: 10px;
    height: 10px;
}
QComboBox QAbstractItemView::item:selected {
    background: $selection;
    color: $text;
}
QComboBox QAbstractItemView {
    background: $panel;
    color: $text;
    border: 1px solid $border;
    selection-background-color: $selection;
    selection-color: $text;
    outline: none;
}
QTableWidget {
    background: $panel;
    alternate-background-color: $panel_alt;
    gridline-color: $border_soft;
    border: 1px solid $border;
    border-radius: 8px;
    selection-background-color: $selection;
}
QTableWidget::item {
    padding: 6px;
    color: $text;
}
QHeaderView::section {
    background: $panel_alt;
    color: $muted;
    border: none;
    padding: 8px;
    font-weight: bold;
}
QTabWidget::pane {
    border: 1px solid $border_soft;
    border-radius: 10px;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    color: $muted;
    padding: 8px 14px;
    margin-right: 2px;
    border-top: 2px solid transparent;
}
QTabBar::tab:selected {
    color: $text;
    background: $panel_alt;
    border-top: 2px solid $accent;
}
QToolTip {
    background: $panel_alt;
    color: $text;
    border: 1px solid $border;
}
"""
)


def stylesheet(colors):
    """Return the full stylesheet for a palette."""

    # Fill any missing keys from the cyan palette so a partial colour dict
    # can never leave a raw $placeholder in the stylesheet.
    merged = dict(PALETTES["cyan"])
    merged.update(colors)
    return _STYLESHEET.substitute(merged)


def apply(app, colors):
    """Set the Fusion style, palette, font and stylesheet on an app."""

    app.setStyle("Fusion")
    app.setFont(QFont(_family(), 10))
    app.setPalette(_palette_object(colors))
    app.setStyleSheet(stylesheet(colors))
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

from app.ui import design_tokens as _tokens


# One design system. Same colour meaning in every palette.
# 6 dark palettes + 6 light palettes. Each palette uses at least 6 strong
# colours: accent (main action), success, info, warning, error, ai.
# The functional colours keep the same meaning in every palette, so a user
# never has to relearn what green / blue / red / purple mean.

def _mk(name, bg, sidebar, panel, panel_alt, card, card_hover, elevated,
        border, border_soft, text, muted, subtle, accent, accent_dark,
        accent_soft, accent_dim, success, info, warning, error, ai,
        ai_soft, user, assistant, selection, on_accent, on_success,
        on_danger, on_ai, primary_text, secondary, error_bg, error_border,
        error_text, code_keyword, code_string, code_number, code_comment,
        focus):
    return {
        "name": name, "background": bg, "sidebar": sidebar, "panel": panel,
        "panel_alt": panel_alt, "card": card, "card_hover": card_hover,
        "elevated": elevated, "border": border, "border_soft": border_soft,
        "text": text, "muted": muted, "subtle": subtle, "accent": accent,
        "accent_dark": accent_dark, "accent_soft": accent_soft,
        "accent_dim": accent_dim, "success": success, "info": info,
        "warning": warning, "error": error, "danger": error, "ai": ai,
        "ai_soft": ai_soft, "user": user, "assistant": assistant,
        "selection": selection, "on_accent": on_accent,
        "on_success": on_success, "on_danger": on_danger, "on_ai": on_ai,
        "primary_text": primary_text, "secondary": secondary,
        "error_bg": error_bg, "error_border": error_border,
        "error_text": error_text, "code_keyword": code_keyword,
        "code_string": code_string, "code_number": code_number,
        "code_comment": code_comment, "focus": focus,
    }


# --------------------------------------------------------------- DARK (6)
_DARK_GOLD = _mk(
    "OpenCode", "#111827", "#182235", "#202E45", "#293B55",
    "#202E45", "#293B55", "#293B55", "#42536C", "#33445E",
    "#F1F5F9", "#A8B5C7", "#7E90A8",
    "#F5C842", "#B78A12", "#3D3212", "#8A6D1F",
    "#22C55E", "#38BDF8", "#F59E0B", "#EF4444", "#A78BFA", "#342E52",
    "#F5C842", "#A78BFA", "#26365A",
    "#111827", "#052E16", "#FFFFFF", "#1E1840",
    "#111827", "#42536C", "#3A1D22", "#7F2D33", "#FECACA",
    "#7EE787", "#F5C842", "#FF9F68", "#8AA0B8", "#38BDF8",
)
_DARK_TEAL = _mk(
    "Tokyonight", "#071417", "#0C2226", "#102E33", "#163C42",
    "#102E33", "#163C42", "#163C42", "#23525A", "#1B424A",
    "#E6FFF9", "#9FD4CB", "#6FA8A0",
    "#2DD4BF", "#0F766E", "#0B2E2A", "#115E59",
    "#4ADE80", "#22D3EE", "#FBBF24", "#FB7185", "#C4B5FD", "#2E2447",
    "#2DD4BF", "#38BDF8", "#134E4A",
    "#04211D", "#052E16", "#FFFFFF", "#1E1840",
    "#04211D", "#23525A", "#3A1D22", "#7F2D33", "#FECACA",
    "#7EE787", "#FDE68A", "#FCA5A5", "#7FA8A0", "#22D3EE",
)
_DARK_VIOLET = _mk(
    "Dracula", "#17102B", "#211840", "#2A2050", "#372B63",
    "#2A2050", "#372B63", "#372B63", "#4C3F85", "#3A3170",
    "#F3EFFF", "#C4B5FD", "#9A8AC7",
    "#A78BFA", "#7C3AED", "#2E1E5C", "#4C1D95",
    "#34D399", "#60A5FA", "#F59E0B", "#F87171", "#F472B6", "#4A1240",
    "#F472B6", "#A78BFA", "#3B2A72",
    "#FFFFFF", "#052E16", "#FFFFFF", "#2A0A2E",
    "#17102B", "#4C3F85", "#3A1D22", "#7F2D33", "#FECACA",
    "#86EFAC", "#FDE68A", "#FCA5A5", "#9A8AC7", "#60A5FA",
)
_DARK_ROSE = _mk(
    "Rose Pine", "#1C0F14", "#2A1620", "#371D2A", "#4A2638",
    "#371D2A", "#4A2638", "#4A2638", "#6B354E", "#552A40",
    "#FFF1F2", "#F3B8C6", "#C48AA0",
    "#FB7185", "#BE123C", "#4A0E1E", "#881337",
    "#4ADE80", "#38BDF8", "#FBBF24", "#F87171", "#F59E0B", "#4A2C0A",
    "#FB7185", "#F59E0B", "#571C2E",
    "#FFFFFF", "#052E16", "#FFFFFF", "#3A2205",
    "#1C0F14", "#6B354E", "#3A1D22", "#7F2D33", "#FECACA",
    "#7EE787", "#FDE68A", "#FF9F68", "#C48AA0", "#38BDF8",
)
_DARK_BLUE = _mk(
    "VS Code", "#0D1526", "#141F38", "#1B2947", "#24365C",
    "#1B2947", "#24365C", "#24365C", "#35507C", "#2A4066",
    "#EFF6FF", "#BFDBFE", "#93A8CC",
    "#60A5FA", "#2563EB", "#1E2A4A", "#1D4ED8",
    "#4ADE80", "#22D3EE", "#FBBF24", "#F87171", "#A78BFA", "#342E52",
    "#60A5FA", "#A78BFA", "#1B2B58",
    "#FFFFFF", "#052E16", "#FFFFFF", "#1E1840",
    "#0D1526", "#35507C", "#3A1D22", "#7F2D33", "#FECACA",
    "#9EE7A8", "#F4BC55", "#FFB86B", "#7F92B8", "#22D3EE",
)
_DARK_GREEN = _mk(
    "Everforest", "#0B1710", "#12241A", "#183322", "#21452E",
    "#183322", "#21452E", "#21452E", "#2F5C40", "#274C36",
    "#ECFDF5", "#A7D7B8", "#7FA98F",
    "#4ADE80", "#16A34A", "#0C2B1B", "#166534",
    "#22C55E", "#2DD4BF", "#FACC15", "#F87171", "#FBBF24", "#4A2C0A",
    "#4ADE80", "#FBBF24", "#14532D",
    "#052E16", "#052E16", "#FFFFFF", "#3A2205",
    "#0B1710", "#2F5C40", "#3A1D22", "#7F2D33", "#FECACA",
    "#BBF7D0", "#FDE68A", "#FCA5A5", "#7FA98F", "#2DD4BF",
)

# -------------------------------------------------------------- LIGHT (6)
_LT_GOLD = _mk(
    "Alabaster", "#F7F3EA", "#EFE7D3", "#FFFFFF", "#F3EDDD",
    "#FFFFFF", "#F3EDDD", "#FFFFFF", "#D8C9A3", "#EADFC6",
    "#241B08", "#6B5B33", "#8A7A52",
    "#B78A12", "#8A6D1F", "#FEF3C7", "#F5C842",
    "#16A34A", "#0284C7", "#D97706", "#DC2626", "#7C3AED", "#EDE9FE",
    "#B45309", "#7C3AED", "#FDE68A",
    "#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF",
    "#FFFFFF", "#8A7A52", "#FEF2F2", "#FECACA", "#7F1D1D",
    "#15803D", "#B45309", "#C2410C", "#8A7A52", "#0284C7",
)
_LT_TEAL = _mk(
    "GitHub", "#EFFAF8", "#DDF3EE", "#FFFFFF", "#E2F5F0",
    "#FFFFFF", "#E2F5F0", "#FFFFFF", "#9FD4CB", "#C4EAE2",
    "#06302B", "#2F6B62", "#5C8A82",
    "#0F766E", "#115E59", "#CCFBF1", "#2DD4BF",
    "#16A34A", "#0284C7", "#D97706", "#DC2626", "#7C3AED", "#EDE9FE",
    "#0F766E", "#0284C7", "#A5F3FC",
    "#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF",
    "#FFFFFF", "#5C8A82", "#FEF2F2", "#FECACA", "#7F1D1D",
    "#15803D", "#B45309", "#C2410C", "#5C8A82", "#0284C7",
)
_LT_VIOLET = _mk(
    "Catppuccin", "#F5F0FF", "#EADFFC", "#FFFFFF", "#F0E8FE",
    "#FFFFFF", "#F0E8FE", "#FFFFFF", "#C4B5FD", "#DDD0FA",
    "#2A1245", "#6D28D9", "#8B7BC7",
    "#7C3AED", "#5B21B6", "#EDE9FE", "#A78BFA",
    "#16A34A", "#0284C7", "#D97706", "#DC2626", "#DB2777", "#FCE7F3",
    "#DB2777", "#7C3AED", "#DDD6FE",
    "#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF",
    "#FFFFFF", "#8B7BC7", "#FEF2F2", "#FECACA", "#7F1D1D",
    "#15803D", "#B45309", "#C2410C", "#8B7BC7", "#7C3AED",
)
_LT_ROSE = _mk(
    "Sakura", "#FFF5F7", "#FFE3E9", "#FFFFFF", "#FFEDF1",
    "#FFFFFF", "#FFEDF1", "#FFFFFF", "#F3B8C6", "#FBD3DC",
    "#4A0E24", "#9D2449", "#B87A8F",
    "#E11D48", "#9F1239", "#FFE4E6", "#FB7185",
        "#16A34A", "#0284C7", "#D97706", "#DC2626", "#9333EA", "#F3E8FF",
    "#E11D48", "#9333EA", "#FECDD3",
    "#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF",
    "#FFFFFF", "#B87A8F", "#FEF2F2", "#FECACA", "#7F1D1D",
    "#15803D", "#B45309", "#C2410C", "#B87A8F", "#E11D48",
)
_LT_BLUE = _mk(
    "Vercel", "#EFF6FF", "#DBEAFE", "#FFFFFF", "#EAF3FF",
    "#FFFFFF", "#EAF3FF", "#FFFFFF", "#93C5FD", "#BFDBFE",
    "#172554", "#1D4ED8", "#64748B",
    "#2563EB", "#1D4ED8", "#DBEAFE", "#60A5FA",
    "#16A34A", "#0891B2", "#D97706", "#DC2626", "#7C3AED", "#EDE9FE",
    "#2563EB", "#7C3AED", "#BFDBFE",
    "#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF",
    "#FFFFFF", "#64748B", "#FEF2F2", "#FECACA", "#7F1D1D",
    "#15803D", "#B45309", "#C2410C", "#64748B", "#2563EB",
)
_LT_GREEN = _mk(
    "Flexoki", "#F0FDF4", "#DCFCE7", "#FFFFFF", "#E9FBEF",
    "#FFFFFF", "#E9FBEF", "#FFFFFF", "#86EFAC", "#BBF7D0",
    "#052E16", "#166534", "#5F8F6E",
    "#15803D", "#14532D", "#DCFCE7", "#4ADE80",
    "#16A34A", "#0F766E", "#CA8A04", "#DC2626", "#D97706", "#FEF3C7",
    "#16A34A", "#D97706", "#BBF7D0",
    "#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF",
    "#FFFFFF", "#5F8F6E", "#FEF2F2", "#FECACA", "#7F1D1D",
    "#15803D", "#B45309", "#C2410C", "#5F8F6E", "#16A34A",
)

PALETTES = {
    "OpenCode": _DARK_GOLD,
    "studio": _DARK_GOLD,
    "dark": _DARK_GOLD,
    "dark_teal": _DARK_TEAL,
    "dark_violet": _DARK_VIOLET,
    "dark_rose": _DARK_ROSE,
    "blue": _DARK_BLUE,
    "dark_green": _DARK_GREEN,
    "light": _LT_GOLD,
    "light_teal": _LT_TEAL,
    "light_violet": _LT_VIOLET,
    "light_rose": _LT_ROSE,
    "light_blue": _LT_BLUE,
    "light_green": _LT_GREEN,
    "cyan": _DARK_TEAL,
}

THEMES = tuple(PALETTES)
# Dark/light groups for the Settings lists.
DARK_THEMES = ("studio", "dark_teal", "dark_violet", "dark_rose", "blue", "dark_green")
LIGHT_THEMES = ("light", "light_teal", "light_violet", "light_rose", "light_blue", "light_green")


def palette(name="studio"):
    """Return a copy of a named palette, or the studio dark default."""

    return dict(PALETTES.get(name, PALETTES["studio"]))


def palette_group(name="studio"):
    """Return "dark" or "light" for a palette key."""
    return "light" if name in LIGHT_THEMES else "dark"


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
        font.setPointSizeF(float(size))
        if weight == "bold":
            font.setBold(True)
        if italic:
            font.setItalic(True)
        return font

    return {
        "tiny": make(_tokens.FONT_TINY, family_name=family),
        "small": make(_tokens.FONT_SMALL, family_name=family),
        "body": make(_tokens.FONT_BODY, family_name=family),
        "bold": make(_tokens.FONT_BODY, "bold", family_name=family),
        "label": make(_tokens.FONT_LABEL, family_name=family),
        "heading": make(_tokens.FONT_HEADING, "bold", family_name=family),
        "brand": make(_tokens.FONT_BRAND, "bold", family_name=family),
        "title": make(_tokens.FONT_TITLE, "bold", family_name=family),
        "hero": make(_tokens.FONT_HERO, "bold", family_name=family),
        "code": make(_tokens.FONT_CODE, family_name=code_family),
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
    font-size: ${font_body_px}px;
}
QMainWindow, QDialog {
    background: $background;
}
QDialog QLabel {
    background: transparent;
}
QLabel[role="subtle"] {
    color: $subtle;
    background: transparent;
}
QLabel[role="muted"] {
    color: $muted;
    background: transparent;
}
QLabel[role="text"] {
    color: $text;
    background: transparent;
}
QLabel[role="error"] {
    color: $error_text;
    background: transparent;
}
QLabel[role="caption"] {
    color: $subtle;
    background: transparent;
    padding: 0px 2px;
}
QLabel[role="sidebarProject"] {
    color: $text;
    background: transparent;
    padding: 2px 4px 0px 4px;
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
    border: none;
}
QPushButton#navButton, QPushButton#navLabel {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: $muted;
    text-align: left;
}
QPushButton#navButton {
    font-size: ${font_heading_px}px;
    padding: 4px;
    text-align: center;
}
QPushButton#navLabel {
    font-size: ${font_small_px}px;
    padding: 4px 8px;
}
QPushButton#navButton:hover, QPushButton#navLabel:hover {
    background: $panel_alt;
    color: $text;
}
QPushButton#navButton:checked, QPushButton#navLabel:checked {
    background: $selection;
    color: $text;
    font-weight: bold;
}
QPushButton#navButton:focus, QPushButton#navLabel:focus {
    background: $panel_alt;
}
QPushButton#sidebarCollapse {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: $muted;
    font-size: ${font_heading_px}px;
    padding: 0px;
    min-height: 0px;
}
QPushButton#sidebarCollapse:hover {
    background: $panel_alt;
    color: $text;
}
QFrame#statusBar {
    background: $sidebar;
    border: none;
    border: none;
}
QFrame#queueCard {
    background: $panel_alt;
    border: none;
    border-radius: 10px;
}
QLineEdit#contextSearch {
    background: $panel_alt;
    border: none;
    border-radius: 8px;
    padding: 6px 10px;
}
QTreeWidget#fileTree {
    background: $panel;
    border: none;
    border-radius: 8px;
    alternate-background-color: $panel_alt;
    outline: none;
}
QTreeWidget#fileTree::item {
    padding: 2px 4px;
    border-radius: 5px;
    color: $text;
}
QTreeWidget#fileTree::item:hover {
    background: $panel_alt;
}
QTreeWidget#fileTree::item:selected {
    background: $selection;
    color: $text;
}
QDialog#quickPick, QDialog#codeSettingsDialog {
    background: $panel;
}
QLineEdit#quickPickSearch {
    background: $panel_alt;
    border: none;
    border-radius: 8px;
    padding: 8px 10px;
    color: $text;
}
QListWidget#quickPickList {
    background: transparent;
    border: none;
    outline: none;
}
QListWidget#quickPickList::item {
    color: $text;
    padding: 7px 9px;
    border-radius: 6px;
}
QListWidget#quickPickList::item:selected {
    background: $selection;
    color: $text;
}
QSplitter#codeSplitter {
    background: transparent;
}
QSplitter#codeSplitter::handle {
    background: transparent;
    width: 6px;
}
QSplitter#codeSplitter::handle:hover {
    background: $accent;
}
QSplitter#studioBody {
    background: transparent;
}
QSplitter#studioBody::handle {
    background: $border_soft;
    width: 6px;
}
QSplitter#studioBody::handle:hover, QSplitter#studioBody::handle:pressed {
    background: $accent;
}
QSplitter#codeBottomSplitter {
    background: transparent;
}
QSplitter#codeBottomSplitter::handle {
    background: $border_soft;
    height: 8px;
}
QSplitter#codeBottomSplitter::handle:hover, QSplitter#codeBottomSplitter::handle:pressed {
    background: $accent;
}
QWidget#codeExplorer {
    background: $panel;
    border: none;
    border-radius: 10px;
}
QWidget#codeRightbar {
    background: $panel;
    border: none;
    border-radius: 10px;
}
QWidget#codeTabsBar {
    background: transparent;
    border: none;
}
QToolButton#codeTabButton, QPushButton#codeTabButton {
    background: $panel;
    border: none;
    border-radius: 8px 8px 0 0;
    color: $muted;
    font-size: ${font_small_px}px;
    font-weight: bold;
    padding: ${control_pad_y}px 10px;
    min-height: ${control_inner_height}px;
}
QToolButton#codeTabButton:hover, QPushButton#codeTabButton:hover {
    background: $panel_alt;
    color: $text;
}
QToolButton#codeTabButton:checked, QToolButton#codeTabButton[active="true"],
QPushButton#codeTabButton:checked, QPushButton#codeTabButton[active="true"] {
    background: $accent;
    color: $on_accent;
}
QTabWidget#codeRightbarTabs::pane {
    background: transparent;
    border: none;
}
QTabWidget#codeRightbarTabs QTabBar::tab {
    background: transparent;
    border: none;
    border-radius: 8px;
    color: $muted;
    font-size: ${font_small_px}px;
    font-weight: bold;
    padding: 5px 10px;
    margin-right: 2px;
}
QTabWidget#codeRightbarTabs QTabBar::tab:selected {
    background: $selection;
    color: $text;
}
QTabWidget#codeRightbarTabs QTabBar::tab:hover {
    color: $text;
}
QTreeWidget#codeOutline {
    background: transparent;
    border: none;
    color: $text;
}
QPlainTextEdit#codeProblems {
    background: transparent;
    border: none;
    color: $text;
    font-size: ${font_code_px}px;
}
QPlainTextEdit#codeEditor {
    background: $panel;
    border: none;
    border-radius: 8px;
    padding: 8px 10px;
    selection-background-color: $selection;
    selection-color: $text;
}
QPlainTextEdit#gitStatus, QPlainTextEdit#codeAiReply {
    background: $panel;
    border: none;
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
    border: none;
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
    border: none;
}
QFrame#searchShell {
    background: $panel_alt;
    border: none;
    border-radius: 9px;
}
QFrame#statusPill {
    background: $panel_alt;
    border: none;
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
    border: none;
    border-radius: 10px;
}
QLabel#hudLogo {
    background: $accent;
    color: $on_accent;
    border-radius: 7px;
    font-weight: 700;
}
QLabel#hudTitle {
    color: $text;
    font-weight: 700;
    font-size: ${font_body_px}px;
}
QLabel#hudStatus {
    color: $muted;
    font-size: ${font_meta_px}px;
}
QLabel#hudMessages {
    color: $text;
    background: transparent;
}
QLabel#hudActivity {
    color: $accent;
    background: transparent;
    font-size: ${font_small_px}px;
}
QLabel#hudError {
    color: $error_text;
    background: $error_bg;
    border-radius: 6px;
    padding: 4px 6px;
}
QLabel#hudFooter {
    color: $muted;
    font-size: ${font_meta_px}px;
}
QWidget#hudHeader {
    background: transparent;
}
QPushButton#hudIconButton {
    background: transparent;
    border: none;
    border-radius: 6px;
    color: $muted;
    padding: 0px;
    min-height: 0px;
}
QPushButton#hudIconButton:hover {
    background: $card;
    color: $text;
}
QPushButton#hudActionButton {
    background: $panel_alt;
    border: 1px solid $border_soft;
    border-radius: 7px;
    color: $text;
    font-size: ${font_meta_px}px;
    font-weight: 700;
    padding: 1px 8px;
    min-height: 0px;
}
QPushButton#hudActionButton:hover {
    background: $card_hover;
    border-color: $border;
}
QPushButton#hudActionButton:pressed {
    background: $selection;
}
QPushButton#hudActionButton:disabled {
    background: transparent;
    color: $subtle;
}
QPushButton#hudSendButton {
    background: $accent;
    color: $on_accent;
    border: none;
    border-radius: 8px;
    font-weight: 700;
}
QPushButton#hudSendButton:hover {
    background: $accent_soft;
}
QPushButton#hudOpenButton {
    background: transparent;
    border: none;
    border-radius: 6px;
    color: $accent;
    font-weight: 700;
}
QPushButton#hudOpenButton:hover {
    background: $card;
    color: $text;
}
QLineEdit#hudInput {
    background: $card;
    border: none;
    border-radius: 8px;
    padding: 4px 8px;
    color: $text;
}
QLineEdit#hudInput:focus {
    background: $elevated;
}
QPlainTextEdit#hudInput {
    background: $card;
    border: none;
    border-radius: 8px;
    padding: 4px 8px;
    color: $text;
}
QPlainTextEdit#hudInput:focus {
    background: $elevated;
}
QPushButton#hudAttachButton {
    background: $card;
    color: $text;
    border: none;
    border-radius: 8px;
    padding: 4px 8px;
    min-height: 0px;
}
QPushButton#hudAttachButton:hover {
    background: $elevated;
    color: $text;
}
QPushButton#hudAttachButton:disabled {
    color: $muted;
}
QWidget#hudNotif {
    background: $card;
    border: 1px solid $border;
    border-radius: 8px;
}
QLabel#hudNotifText {
    color: $text;
    font-size: ${font_small_px}px;
    background: transparent;
}
QWidget#hudCompactRow {
    background: transparent;
}
QWidget#hudFooterBar, QWidget#hudFooterContent {
    background: transparent;
}
QScrollArea#hudFooterScroll {
    background: transparent;
    border: none;
}
QScrollArea#hudFooterScroll > QWidget > QWidget {
    background: transparent;
}
QScrollArea#hudFooterScroll QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 0px;
}
QScrollArea#hudFooterScroll QScrollBar::handle:horizontal {
    background: $border;
    min-width: 24px;
    border-radius: 4px;
}
QScrollArea#hudFooterScroll QScrollBar::handle:horizontal:hover {
    background: $accent_dim;
}
QScrollArea#hudFooterScroll QScrollBar::add-line:horizontal,
QScrollArea#hudFooterScroll QScrollBar::sub-line:horizontal {
    width: 0px;
    background: transparent;
}
QScrollArea#hudFooterScroll QScrollBar::add-page:horizontal,
QScrollArea#hudFooterScroll QScrollBar::sub-page:horizontal {
    background: transparent;
}
QPlainTextEdit:focus {
    outline: 2px solid $accent;
    outline-offset: 1px;
}
QLabel#hudChip {
    color: $muted;
    background: transparent;
}
QFrame#row {
    background: transparent;
    border: none;
}
QFrame#inputCard {
    background: $card;
    border: none;
    border-radius: 14px;
}
QFrame#recordingBar {
    background: $panel_alt;
    border: none;
}
QFrame#welcomeCard {
    background: $panel;
    border: none;
    border-radius: 16px;
}
QFrame#runCard {
    background: $panel_alt;
    border: none;
    border-radius: 10px;
}
QFrame#bubbleUser {
    background: $selection;
    border: none;
    border-radius: 16px;
}
QFrame#bubbleAssistant {
    background: $card;
    border: none;
    border-radius: 16px;
}
QFrame#bubbleError {
    background: $error_bg;
    border: none;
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
    border: none;
    border-radius: 10px;
    padding: 4px 10px;
}
QLabel#statusPill[kind="ok"] { color: $on_success; background: $success; }
QLabel#statusPill[kind="warning"] { color: $text; background: $warning; }
QLabel#statusPill[kind="error"] { color: $on_danger; background: $error; }
QLabel#statusPill[kind="info"] { color: $text; background: $info; }
QLabel#statusPill[kind="muted"]:disabled { color: $subtle; }
QLabel#activityNow {
    color: $accent;
    font-weight: bold;
}
QPushButton {
    background: $elevated;
    color: $text;
    border: none;
    border-radius: ${radius_medium}px;
    padding: ${control_pad_y}px ${control_pad_x}px;
    min-height: ${control_inner_height}px;
}
QPushButton:hover {
    background: $card_hover;
}
QPushButton:pressed {
    background: $selection;
}
QPushButton:focus {
    background: $card_hover;
}
QPushButton:disabled {
    color: $subtle;
    background: $panel;
    border: none;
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
    border: none;
    font-weight: bold;
}
QPushButton#secondary:hover {
    background: $elevated;
}
QPushButton#secondary:checked {
    background: $accent_soft;
    color: $accent;
}
QPushButton#success {
    background: $success;
    color: $on_success;
    border: 1px solid $success;
    font-weight: bold;
}
QPushButton#success:hover {
    background: $success;
}
QPushButton#aiAction {
    background: $ai;
    color: $on_ai;
    border: 1px solid $ai;
    font-weight: bold;
}
QPushButton#aiAction:hover {
    background: $ai;
}
QPushButton#danger {
    background: $danger;
    color: $on_danger;
    border: 1px solid $danger;
    font-weight: bold;
}
QPushButton#danger:hover {
    background: $danger;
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
    border: none;
    color: $text;
}
QFrame#modeSwitch {
    background: $panel_alt;
    border: none;
    border-radius: 9px;
}
QPushButton#modeSegment {
    background: transparent;
    border: none;
    border-radius: 6px;
    color: $muted;
    padding: 4px 12px;
    min-height: 0px;
    font-weight: bold;
}
QPushButton#modeSegment:hover {
    color: $text;
}
QPushButton#workspaceButton {
    background: transparent;
    border: none;
    border-radius: ${radius_small}px;
    color: $muted;
    padding: 4px 12px;
    font-weight: bold;
    min-height: ${control_height_small}px;
}
QPushButton#workspaceButton:hover {
    color: $text;
    background: $panel_alt;
}
QPushButton#workspaceButton:checked {
    background: $accent_soft;
    color: $accent;
}
QPushButton#modeSegment:checked {
    background: $accent_soft;
    color: $accent;
}
QPushButton#promptChip {
    background: transparent;
    border: none;
    border-radius: 7px;
    color: $muted;
    font-size: ${font_small_px}px;
    padding: 3px 10px;
    min-height: 18px;
}
QPushButton#promptChip:hover {
    color: $text;
    border: none;
}
QPushButton#promptChip:checked {
    background: $accent_soft;
    border: none;
    color: $accent;
}
QComboBox#modelCombo {
    background: $panel_alt;
    border: none;
    border-radius: 7px;
    padding: 4px 8px;
    min-height: 22px;
}
QPushButton#fileBadge {
    background: $panel_alt;
    border: none;
    border-radius: 7px;
    color: $accent;
    padding: 3px 7px;
    text-align: left;
    font-size: ${font_meta_px}px;
}
QPushButton#fileBadge:hover {
    background: $card_hover;
    border: none;
}
QPushButton#iconButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: $muted;
    font-weight: bold;
    padding: 0px;
    min-height: 0px;
}
QPushButton#iconButton:hover {
    background: $panel_alt;
    border: none;
    color: $text;
}
QPushButton#settingToggle {
    background: transparent;
    border: none;
    border-radius: 6px;
    color: $text;
    font-size: ${font_button_px}px;
    font-weight: bold;
    padding: 3px 6px;
    min-height: 20px;
    text-align: left;
}
QPushButton#settingToggle:hover {
    background: $panel_alt;
    color: $text;
}
QPushButton#settingToggle:checked {
    background: $selection;
    color: $accent;
}
QPushButton#settingToggle:focus {
    background: $panel_alt;
}
QPushButton#activityButton {
    background: transparent;
    border: none;
    border-radius: 14px;
    color: $muted;
    font-size: ${font_small_px}px;
    font-weight: bold;
    padding: 0px;
    min-height: 0px;
}
QPushButton#activityButton:hover {
    background: $panel_alt;
    color: $text;
}
QPushButton#activityButton:checked {
    background: $selection;
    color: $text;
}
QPushButton#activityButton:focus {
    background: $panel_alt;
}
QPushButton#copyButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: $muted;
    font-size: ${font_meta_px}px;
    padding: 2px 8px;
    min-height: 20px;
}
QPushButton#copyButton:hover {
    background: $panel_alt;
    border: none;
    color: $text;
}
QLineEdit, QPlainTextEdit {
    background: $panel;
    color: $text;
    border: none;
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
    border: none;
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
    width: ${scrollbar_width}px;
    margin: 0px;
}
QScrollBar:horizontal {
    background: transparent;
    height: ${scrollbar_width}px;
    margin: 0px;
}
QScrollBar::handle:vertical {
    background: $border;
    min-height: ${scrollbar_min_handle}px;
    border-radius: ${scrollbar_radius}px;
}
QScrollBar::handle:horizontal {
    background: $border;
    min-width: ${scrollbar_min_handle}px;
    border-radius: ${scrollbar_radius}px;
}
QScrollBar::handle:horizontal:hover {
    background: $accent_dim;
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
    border: none;
    background: $panel;
}
QCheckBox::indicator:checked {
    background: $accent;
    border: 1px solid $accent;
}
QCheckBox#switch {
    spacing: 0px;
}
QCheckBox#switch {
    background: transparent;
    border: none;
    spacing: 0px;
}
QCheckBox#switch::indicator {
    width: 40px;
    height: 20px;
    border: none;
    background: transparent;
}
QCheckBox#switch:hover {
    background: transparent;
}
QCheckBox#switch:focus {
    outline: none;
}
QCheckBox#switch:disabled {
    background: transparent;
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
    border: none;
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
    border: none;
    selection-background-color: $selection;
    selection-color: $text;
    outline: none;
}
QTableWidget {
    background: $panel;
    alternate-background-color: $panel_alt;
    gridline-color: $border_soft;
    border: none;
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
    border: none;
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
    border: 1px solid $border_soft;
    border-radius: 6px;
    padding: 4px 8px;
    font-size: ${font_small_px}px;
}
QMenu {
    background: $panel;
    color: $text;
    border: 1px solid $border_soft;
    border-radius: 8px;
    padding: 4px;
    font-size: ${font_small_px}px;
}
QMenu::item {
    padding: 6px 16px;
    border-radius: 6px;
}
QMenu::item:selected {
    background: $selection;
    color: $text;
}
QMenu::separator {
    height: 1px;
    background: $border_soft;
    margin: 4px 8px;
}
"""
)


def stylesheet(colors):
    """Return the full stylesheet for a palette."""

    # Fill any missing keys from the cyan palette so a partial colour dict
    # can never leave a raw $placeholder in the stylesheet.
    merged = dict(PALETTES["cyan"])
    merged.update(colors)
    merged.update(_tokens.tokens_for(merged))
    return _STYLESHEET.substitute(merged)


def apply(app, colors):
    """Set the Fusion style, palette, font and stylesheet on an app."""

    app.setStyle("Fusion")
    app.setFont(QFont(_family(), _tokens.FONT_SMALL))
    app.setPalette(_palette_object(colors))
    app.setStyleSheet(stylesheet(colors))
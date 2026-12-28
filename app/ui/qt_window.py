"""
PySide6 desktop window for JARVIS.

This is the primary GUI. It uses the same DesktopService, VoiceService,
ContinuousVoiceListener and conversation store as the legacy Tk window, so
text and voice keep sharing one assistant and one history. The UI is a
three-column layout: conversations, chat/activity controls and a live status
panel.
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path


def format_message_time(value):
    """Local HH:MM for a message time stamp, or empty when not valid."""

    try:
        stamp = float(value)
    except (TypeError, ValueError):
        return ""

    if stamp <= 0:
        return ""

    from datetime import datetime

    try:
        return datetime.fromtimestamp(stamp).strftime("%H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontDatabase,
    QPainter,
    QKeySequence,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.saarthi.event_log import EventDeduplicator
from app.ui import design_tokens, qt_theme, qt_render
from app.ui.copy_text import code_blocks, conversation_text
from app.ui.design_system import (
    NAV_ICONS, Button, Card, ElidedButton, ElidedLabel, FlowWidget,
    IconButton, SegmentedControl, Switch, apply_icon, apply_switch_theme,
    file_icon, heading_label, icon as ds_icon, refresh_icons, refresh_switches,
)
from app.ui.code_tools import CodeSettingsDialog, QuickPickDialog
from app.ui.saarthi_panel import SaarthiPage
from app.wt_bridge.config import BridgeConfig, BridgeConfigError
from app.wt_bridge.handoff import BridgeHandoffCoordinator
from app.wt_bridge.server import BridgeServer, BridgeServerError
from app.wt_bridge.service import BridgeService
from app.ui.conversation_spine import ConversationSpine
from app.ui.prefs import Preferences, VOICE_MODES
from app.llm_providers import (
    FREELLMAPI as PROVIDER_FREELLMAPI,
    LMSTUDIO as PROVIDER_LMSTUDIO,
    STATUS_LABELS as PROVIDER_STATUS_LABELS,
    apply_preferences as apply_provider_preferences,
    normalize_provider,
    probe_active_provider,
    save_selected_model,
    set_provider as set_active_provider,
)
from app.ui.services import (
    DesktopService,
    VoiceService,
    microphone_name,
    probe_lmstudio,
    tool_label,
)
from app.bounded_queue import DropOldQueue
from app.crash_log import heartbeat
from config.settings import PROJECT_ROOT, Settings
from speech.continuous_listener import ContinuousVoiceListener
from tools.lifecycle import DuplicateGuard


APP_TITLE = "JARVIS"
from app.ui._version import APP_VERSION  # noqa: E402,F401
PLACEHOLDER = "Ask JARVIS anything…"
HINT = "Enter to send  ·  Shift + Enter for a new line"

SUGGESTIONS = (
    ("Open Visual Studio Code", "Open Visual Studio Code"),
    ("Read my screen", "Read my screen"),
    ("What's the weather today?", "What's the weather today?"),
    ("List my Downloads folder", "List the files in my Downloads folder"),
)

STATUS_OK = "ok"
STATUS_BAD = "bad"

WORKSPACE_MODES = ("Code", "Chat")


class ResizeSplitter(QSplitter):
    """Splitter with resize cursors on its divider handles."""

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self._handle_cursor = (
            Qt.SplitHCursor if orientation == Qt.Horizontal else Qt.SplitVCursor
        )

    def createHandle(self):
        handle = super().createHandle()
        handle.setCursor(self._handle_cursor)
        handle.setAttribute(Qt.WA_Hover, True)
        return handle
NAV_SECTIONS = (
    ("home", "\u2302", "Home"),
    ("chat", "\u25c8", "Chat"),
    ("code", "</>", "Code Studio"),
    ("saarthi", "*", "Saarthi"),
    ("tasks", "\u2630", "Tasks"),
    ("memory", "\u2665", "Memory"),
    ("tools", "\u2692", "Tools & Skills"),
    ("terminal", "\u203a_", "Terminal"),
    ("settings", "\u2699", "Settings"),
    ("help", "?", "Help & Guide"),
)
CONTEXT_TABS = (
    ("task", "Task"),
    ("context", "Context"),
    ("changes", "Changes"),
    ("review", "Review"),
    ("memory", "Memory"),
    ("agents", "Agents"),
    ("environment", "Environment"),
)
PROMPT_MODES = ("Build", "Plan", "Mission", "Skills")
FILE_PATTERN = re.compile(
    r"[A-Za-z0-9_.\\/-]+\.(?:py|md|json|txt|ts|tsx|js|jsx|html|css|qss|"
    r"yml|yaml|toml|ini|cfg|bat|ps1|sh)"
)
CHECK_HINTS = ("test", "check", "verify", "health", "lint")


def greeting():
    hour = time.localtime().tm_hour

    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"

    return "Good evening"


class CodeEditor(QPlainTextEdit):
    """Plain editor with a line-number gutter and light highlighting."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("codeEditor")
        # These must exist before the first gutter sync.
        self._tab_size = 4
        self._use_spaces = True
        self._line_numbers = True
        self._gutter = QWidget(self)
        self._gutter.setObjectName("lineNumberArea")
        self._gutter.paintEvent = self._paint_gutter
        self.blockCountChanged.connect(lambda _c: self._sync_gutter())
        self.updateRequest.connect(self._on_update)
        self._sync_gutter()
        self._hl_timer = QTimer(self)
        self._hl_timer.setSingleShot(True)
        self._hl_timer.setInterval(300)
        self._hl_timer.timeout.connect(self._highlight)
        self.textChanged.connect(lambda: self._hl_timer.start())

        # Editor choices (real values, applied by apply_settings).
        self._apply_font(12)

    def _apply_font(self, size):
        families = set(QFontDatabase.families()) if QFontDatabase else set()
        family = "Cascadia Code" if "Cascadia Code" in families else "Consolas"
        font = QFont(family, int(size))
        font.setStyleHint(QFont.Monospace)
        self.setFont(font)
        # The app style sheet sets a global UI font. A widget-level font
        # rule is the reliable way to keep the code font and its size.
        self.setStyleSheet(
            f"font-family: '{family}'; font-size: {int(size)}px;"
        )
        self.ensurePolished()
        self.setTabStopDistance(
            self.fontMetrics().horizontalAdvance(" ") * self._tab_size
        )

    def apply_settings(self, values):
        """Apply the saved editor choices to the real editor."""
        data = dict(values or {})
        self._tab_size = max(1, min(8, int(data.get("tab_size", 4) or 4)))
        self._use_spaces = bool(data.get("spaces", True))
        size = max(9, min(24, int(data.get("font_size", 12) or 12)))
        self._apply_font(size)
        self.setLineWrapMode(
            QPlainTextEdit.WidgetWidth
            if data.get("word_wrap")
            else QPlainTextEdit.NoWrap
        )
        self.set_line_numbers(bool(data.get("line_numbers", True)))

    def set_line_numbers(self, visible):
        self._line_numbers = bool(visible)
        self._gutter.setVisible(self._line_numbers)
        self._sync_gutter()

    def _gutter_width(self):
        if not self._line_numbers:
            return 0
        digits = max(1, len(str(max(1, self.blockCount()))))
        return 22 + self.fontMetrics().horizontalAdvance("9") * digits

    def _sync_gutter(self):
        w = self._gutter_width()
        rect = self.contentsRect()
        self._gutter.setGeometry(rect.x(), rect.y(), w, rect.height())
        self.setViewportMargins(w, 0, 0, 0)
        self._gutter.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_gutter()

    def _on_update(self, rect, dy):
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(
                0, rect.y(), self._gutter.width(), rect.height()
            )
        if rect.contains(self.viewport().rect()):
            self._sync_gutter()

    def _paint_gutter(self, event):
        painter = QPainter(self._gutter)
        base = self.palette().base().color()
        painter.fillRect(self._gutter.rect(), base.darker(112))
        painter.setPen(self.palette().placeholderText().color())
        block = self.firstVisibleBlock()
        number = block.blockNumber() + 1
        offset = self.contentOffset()
        while block.isValid():
            top = self.blockBoundingGeometry(block).translated(offset).top()
            painter.drawText(
                2, int(top), self._gutter.width() - 6,
                self.fontMetrics().height(), Qt.AlignRight, str(number),
            )
            block = block.next()
            number += 1
            if top > self._gutter.height():
                break
        painter.end()

    # ---------- small editor commands (VS Code keys) ----------

    def _selected_blocks(self):
        cursor = self.textCursor()
        doc = self.document()
        start = cursor.selectionStart()
        end = cursor.selectionEnd()
        first = doc.findBlock(start).blockNumber()
        last = doc.findBlock(end).blockNumber()

        if cursor.hasSelection() and end == doc.findBlock(end).position() and last > first:
            last -= 1

        return first, last

    def _select_blocks(self, first, last):
        doc = self.document()
        top = doc.findBlockByNumber(first)
        bottom = doc.findBlockByNumber(last)
        cursor = QTextCursor(top)
        cursor.setPosition(
            bottom.position() + bottom.length() - 1, QTextCursor.KeepAnchor
        )
        self.setTextCursor(cursor)

    def _indent_selection(self):
        first, last = self._selected_blocks()
        unit = " " * self._tab_size if self._use_spaces else "\t"
        doc = self.document()
        edit = QTextCursor(doc)
        edit.beginEditBlock()

        for number in range(first, last + 1):
            QTextCursor(doc.findBlockByNumber(number)).insertText(unit)

        edit.endEditBlock()
        self._select_blocks(first, last)

    def _outdent_selection(self):
        first, last = self._selected_blocks()
        doc = self.document()
        edit = QTextCursor(doc)
        edit.beginEditBlock()

        for number in range(first, last + 1):
            block = doc.findBlockByNumber(number)
            text = block.text()
            count = 0

            if text.startswith("\t"):
                count = 1
            else:
                while count < self._tab_size and text[count:count + 1] == " ":
                    count += 1

            if count:
                cursor = QTextCursor(block)
                cursor.setPosition(block.position() + count, QTextCursor.KeepAnchor)
                cursor.removeSelectedText()

        edit.endEditBlock()
        self._select_blocks(first, last)

    def _move_lines(self, direction):
        first, last = self._selected_blocks()
        doc = self.document()

        if direction < 0 and first == 0:
            return
        if direction > 0 and last >= doc.blockCount() - 1:
            return

        lines = [doc.findBlockByNumber(n).text() for n in range(first, last + 1)]
        chunk = "\n".join(lines)

        if direction < 0:
            neighbour = doc.findBlockByNumber(first - 1)
            start = neighbour.position()
            end_block = doc.findBlockByNumber(last)
            end = end_block.position() + end_block.length() - 1
            new_text = chunk + "\n" + neighbour.text()
            new_first = first - 1
        else:
            neighbour = doc.findBlockByNumber(last + 1)
            start = doc.findBlockByNumber(first).position()
            end = neighbour.position() + neighbour.length() - 1
            new_text = neighbour.text() + "\n" + chunk
            new_first = first + 1

        edit = QTextCursor(doc)
        edit.beginEditBlock()
        edit.setPosition(start)
        edit.setPosition(end, QTextCursor.KeepAnchor)
        edit.insertText(new_text)
        edit.endEditBlock()
        cursor = QTextCursor(doc.findBlockByNumber(new_first))
        cursor.movePosition(QTextCursor.EndOfBlock)
        self.setTextCursor(cursor)

    def _duplicate_lines(self):
        first, last = self._selected_blocks()
        doc = self.document()
        chunk = "\n".join(
            doc.findBlockByNumber(n).text() for n in range(first, last + 1)
        )
        edit = QTextCursor(doc.findBlockByNumber(last))
        edit.movePosition(QTextCursor.EndOfBlock)
        edit.insertText("\n" + chunk)
        count = last - first + 1
        self._select_blocks(last + 1, last + count)

    def _delete_lines(self):
        first, last = self._selected_blocks()
        doc = self.document()
        block = doc.findBlockByNumber(first)
        start = block.position()

        if last + 1 < doc.blockCount():
            end = doc.findBlockByNumber(last + 1).position()
        else:
            end = block.position() + block.length() - 1

        edit = QTextCursor(doc)
        edit.beginEditBlock()
        edit.setPosition(start)
        edit.setPosition(end, QTextCursor.KeepAnchor)
        edit.removeSelectedText()

        if last + 1 >= doc.blockCount() and first > 0:
            # The last line leaves its newline behind. Remove it too.
            leftover = QTextCursor(doc)
            leftover.setPosition(max(0, start - 1))
            leftover.setPosition(start, QTextCursor.KeepAnchor)
            leftover.removeSelectedText()

        edit.endEditBlock()
        cursor = QTextCursor(doc.findBlockByNumber(min(first, doc.blockCount() - 1)))
        self.setTextCursor(cursor)

    def _comment_marks(self):
        suffix = Path(str(self.property("path") or "")).suffix.lower()

        if suffix in (
            ".py", ".pyw", ".sh", ".ps1", ".yml", ".yaml", ".toml",
            ".ini", ".cfg", ".bat", ".cmd",
        ):
            return "#"

        if suffix in (
            ".js", ".jsx", ".mjs", ".ts", ".tsx", ".c", ".h", ".cpp",
            ".hpp", ".java", ".cs", ".go", ".rs", ".css", ".scss",
        ):
            return "//"

        if suffix == ".sql":
            return "--"

        if not suffix:
            return "#"

        return ""

    def toggle_comment(self):
        token = self._comment_marks()

        if not token:
            return False

        first, last = self._selected_blocks()
        doc = self.document()
        filled = [
            doc.findBlockByNumber(n)
            for n in range(first, last + 1)
            if doc.findBlockByNumber(n).text().strip()
        ]

        if not filled:
            return False

        commented = all(
            block.text().lstrip().startswith(token) for block in filled
        )
        edit = QTextCursor(doc)
        edit.beginEditBlock()

        for block in filled:
            text = block.text()
            indent = len(text) - len(text.lstrip())
            start = block.position() + indent

            if commented:
                length = len(token)
                if text[indent:].startswith(token + " "):
                    length += 1
                cursor = QTextCursor(doc)
                cursor.setPosition(start)
                cursor.setPosition(start + length, QTextCursor.KeepAnchor)
                cursor.removeSelectedText()
            else:
                cursor = QTextCursor(doc)
                cursor.setPosition(start)
                cursor.insertText(token + " ")

        edit.endEditBlock()
        self._select_blocks(first, last)
        return True

    def keyPressEvent(self, event):
        key = event.key()
        mods = event.modifiers()

        if key == Qt.Key_Tab and mods == Qt.NoModifier:
            if self.textCursor().hasSelection():
                self._indent_selection()
            elif self._use_spaces:
                cursor = self.textCursor()
                column = cursor.positionInBlock()
                count = self._tab_size - (column % self._tab_size)
                cursor.insertText(" " * count)
            else:
                self.textCursor().insertText("\t")
            event.accept()
            return

        if key == Qt.Key_Backtab or (
            key == Qt.Key_Tab and mods == Qt.ShiftModifier
        ):
            self._outdent_selection()
            event.accept()
            return

        if key in (Qt.Key_Up, Qt.Key_Down) and mods == Qt.AltModifier:
            self._move_lines(-1 if key == Qt.Key_Up else 1)
            event.accept()
            return

        if key in (Qt.Key_Up, Qt.Key_Down) and mods == (
            Qt.AltModifier | Qt.ShiftModifier
        ):
            self._duplicate_lines()
            event.accept()
            return

        if key == Qt.Key_Slash and mods == Qt.ControlModifier:
            self.toggle_comment()
            event.accept()
            return

        if key == Qt.Key_K and mods == (Qt.ControlModifier | Qt.ShiftModifier):
            self._delete_lines()
            event.accept()
            return

        if key in (Qt.Key_Return, Qt.Key_Enter) and mods == Qt.NoModifier:
            cursor = self.textCursor()
            if not cursor.hasSelection():
                line = cursor.block().text()
                before = line[:cursor.positionInBlock()]
                indent = before[:len(before) - len(before.lstrip())]
                extra = ""
                if cursor.atBlockEnd() and before.rstrip().endswith(
                    ("{", "[", "(", ":")
                ):
                    extra = " " * self._tab_size
                super().keyPressEvent(event)
                if indent or extra:
                    self.textCursor().insertText(indent + extra)
                return

        super().keyPressEvent(event)

    def _highlight(self):
        text = self.toPlainText()[:60000]
        doc = self.document()
        cursor = QTextCursor(doc)
        cursor.select(QTextCursor.SelectionType.Document)
        normal = QTextCharFormat()
        normal.setForeground(self.palette().text().color())
        cursor.mergeCharFormat(normal)
        pattern = re.compile(
            r"(#[^\n]*)"
            r"|(\"(?:\\.|[^\"\\])*\"|'[^'\n]*')"
            r"|(\b\d+(?:\.\d+)?\b)"
            r"|\b(def|class|return|if|elif|else|for|while|import|from|"
            r"function|const|let|var|new|async|await|try|except|with|as|"
            r"pass|break|continue|lambda|True|False|None)\b"
        )
        accent = self.palette().link().color()
        muted = self.palette().placeholderText().color()
        for match in pattern.finditer(text):
            fmt = QTextCharFormat()
            if match.group(1):
                fmt.setForeground(muted)
                fmt.setFontItalic(True)
            elif match.group(2):
                fmt.setForeground(accent.lighter(115))
            elif match.group(3):
                fmt.setForeground(accent)
            else:
                fmt.setForeground(accent)
                fmt.setFontWeight(QFont.Bold)
            cur = QTextCursor(doc)
            cur.setPosition(match.start())
            cur.setPosition(match.end(), QTextCursor.KeepAnchor)
            cur.mergeCharFormat(fmt)


class ChatInput(QPlainTextEdit):
    """A multi-line input that sends on Enter and keeps Shift+Enter as newline."""

    textSubmitted = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Return or event.key() == Qt.Key_Enter:
            if event.modifiers() & Qt.ShiftModifier:
                super().keyPressEvent(event)
                return

            self.textSubmitted.emit()
            event.accept()
            return

        super().keyPressEvent(event)


class ChatView(QScrollArea):
    """A scrollable stack of user, assistant, error and tool bubbles."""

    def __init__(self, parent, colors, fonts):
        super().__init__(parent)

        self.colors = colors
        self.fonts = fonts
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        container = QWidget()
        self.container = container
        self.layout = QVBoxLayout(container)
        self.layout.setContentsMargins(22, 22, 22, 22)
        self.layout.setSpacing(12)
        self.layout.setAlignment(Qt.AlignTop)

        self.setWidget(container)
        # One widget per message, in order. The dotted line beside the
        # left bar uses this list to jump the chat to a message.
        self._message_widgets = []
        self._run_card = None
        self._run_layout = None
        self._run_count = 0
        self._run_title = None
        self._live_label = None
        self._live_row = None
        self._on_scroll_callback = None
        self._action_handler = None
        self.verticalScrollBar().valueChanged.connect(self._on_scroll_value)

    def _on_scroll_value(self, _value):
        if self._on_scroll_callback is not None:
            self._on_scroll_callback()

    def set_on_scroll(self, callback):
        self._on_scroll_callback = callback

    def set_action_handler(self, handler):
        """The window handles Edit, Delete, Regenerate and feedback."""

        self._action_handler = handler

    def _fire_action(self, action, index, role, text, source, value=None):
        if self._action_handler is None:
            return False

        message = {"role": role, "text": text, "source": source}
        if action.startswith("feedback"):
            message["value"] = value
        return bool(self._action_handler(action, index, message))

    def _set_button_active(self, button, active):
        if active:
            button.setStyleSheet(
                f"color:{self.colors.get('accent', '#fff')};"
            )
        else:
            button.setStyleSheet("")

    # ------------------------------------------------------------------
    # Phase 6 live streaming bubble (one bubble, updated in place)
    # ------------------------------------------------------------------

    def start_live(self):
        """Create the live bubble. Called once per streamed reply."""
        if self._live_label is not None:
            return
        self._end_run()
        row = QWidget()
        row.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)
        bubble = QFrame()
        bubble.setObjectName("bubbleAssistant")
        bubble.setMinimumWidth(0)
        bubble.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(14, 12, 14, 13)
        bubble_layout.setSpacing(5)
        name_label = QLabel("JARVIS  ·  WRITING", )
        name_label.setObjectName("chatAssistant")
        name_label.setFont(self.fonts["bold"])
        bubble_layout.addWidget(name_label)
        self._live_label = QLabel("")
        self._live_label.setTextFormat(Qt.RichText)
        self._live_label.setWordWrap(True)
        self._live_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )
        self._live_label.setFont(self.fonts["body"])
        bubble_layout.addWidget(self._live_label)
        row_layout.addWidget(bubble, 1, Qt.AlignTop)
        self.layout.addWidget(row)
        self._live_row = row

    def update_live(self, text):
        if self._live_label is None:
            self.start_live()
        html_text = qt_render.render_markdown(
            str(text or ""),
            self.colors,
            self.fonts["family"],
            self.fonts["code_family"],
        )
        self._live_label.setText(html_text)

    def finish_live(self, final_text=None):
        """Turn the live bubble into the final bubble, or drop it."""
        if self._live_label is None:
            return False
        label = self._live_label
        row = self._live_row
        self._live_label = None
        self._live_row = None
        if row is not None:
            self.layout.removeWidget(row)
            widget = row
            widget.setParent(None)
            widget.deleteLater()
        if final_text is not None and str(final_text).strip():
            self.add_assistant(
                str(final_text), stamp=format_message_time(time.time())
            )
            return True
        return False

    def clear_live(self):
        self.finish_live(None)

    # ------------------------------------------------------------------

    def _end_run(self):
        self._run_card = None
        self._run_layout = None
        self._run_count = 0
        self._run_title = None

    def clear(self):
        self._live_label = None
        self._live_row = None
        self._message_widgets = []
        self._end_run()
        while self.layout.count():
            item = self.layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _bubble(
        self,
        name,
        name_object,
        html_text,
        bubble_object,
        align_right=False,
        raw_text=None,
        copyable=False,
        stamp=None,
        index=None,
        role=None,
        source="text",
        feedback=None,
    ):
        row = QWidget()
        row.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)

        bubble = QFrame()
        bubble.setObjectName(bubble_object)
        # Full width: the bubble spans the whole row, like width:100% in
        # CSS. No maximum width, so short and long messages both stretch
        # across the chat area. Qt includes padding in the widget width,
        # so there is no extra overflow to guard against.
        bubble.setMinimumWidth(0)
        bubble.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(14, 12, 14, 13)
        bubble_layout.setSpacing(5)

        name_label = ElidedLabel(name)
        name_label.setObjectName(name_object)
        name_label.setFont(self.fonts["bold"])
        name_label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)

        header = QWidget()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(2)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(6)
        meta_row.addWidget(name_label)

        if stamp:
            time_label = QLabel(str(stamp))
            time_label.setObjectName("messageTime")
            time_label.setFont(self.fonts["tiny"])
            time_label.setProperty("role", "subtle")
            meta_row.addWidget(time_label)

        meta_row.addStretch(1)

        if copyable:
            copy_button = QPushButton("Copy")
            copy_button.setObjectName("copyButton")
            copy_button.setFixedHeight(design_tokens.CONTROL_HEIGHT_COMPACT)
            copy_button.setToolTip("Copy this message")
            copy_button.clicked.connect(
                lambda: QApplication.clipboard().setText(str(raw_text or ""))
            )
            meta_row.addWidget(copy_button)

        header_layout.addLayout(meta_row)

        actions_host = FlowWidget(spacing=4, row_spacing=2)
        actions_host.setObjectName("messageActions")
        actions_layout = actions_host.flow

        if self._action_handler is not None and role in ("user", "assistant"):
            def add_action(label, tooltip, action, active=False):
                button = QPushButton(label)
                button.setObjectName("copyButton")
                button.setFixedHeight(design_tokens.CONTROL_HEIGHT_COMPACT)
                button.setToolTip(tooltip)
                if active:
                    button.setStyleSheet(
                        f"color:{self.colors.get('accent', '#fff')};"
                    )
                button.clicked.connect(
                    lambda _checked=False, a=action: self._fire_action(
                        a, index, role, str(raw_text or ""), source
                    )
                )
                actions_layout.addWidget(button)

            if role == "user":
                add_action("Edit", "Change this message and send it again", "edit")
                add_action("Delete", "Remove this message", "delete")
            else:
                add_action("Regenerate", "Ask JARVIS to answer again", "regenerate")
                state = {
                    "value": feedback if feedback in ("up", "down") else None
                }
                up_button = QPushButton("Like")
                down_button = QPushButton("Dislike")
                for button, tooltip in (
                    (up_button, "Mark this reply as helpful"),
                    (down_button, "Mark this reply as not helpful"),
                ):
                    button.setObjectName("copyButton")
                    button.setFixedHeight(design_tokens.CONTROL_HEIGHT_COMPACT)
                    button.setToolTip(tooltip)
                    actions_layout.addWidget(button)
                self._set_button_active(up_button, state["value"] == "up")
                self._set_button_active(down_button, state["value"] == "down")

                def set_feedback_state(value):
                    state["value"] = value
                    self._set_button_active(up_button, value == "up")
                    self._set_button_active(down_button, value == "down")

                def on_feedback(value):
                    new_value = None if state["value"] == value else value
                    ok = self._fire_action(
                        "feedback_up" if value == "up" else "feedback_down",
                        index, role, str(raw_text or ""), source, new_value,
                    )
                    if ok:
                        set_feedback_state(new_value)

                up_button.clicked.connect(
                    lambda _checked=False: on_feedback("up")
                )
                down_button.clicked.connect(
                    lambda _checked=False: on_feedback("down")
                )
                add_action("Delete", "Remove this reply", "delete")

        if actions_layout.count():
            header_layout.addWidget(actions_host)

        text_label = QLabel(html_text)
        text_label.setTextFormat(Qt.RichText)
        text_label.setWordWrap(True)
        text_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )
        text_label.setFont(self.fonts["body"])
        self._add_copy_menu(bubble, raw_text)
        self._add_copy_menu(text_label, raw_text)

        bubble_layout.addWidget(header)
        bubble_layout.addWidget(text_label)

        # Stretch the bubble to the full row width. align_right is kept
        # in the signature for callers; both replies now span the chat.
        row_layout.addWidget(bubble, 1, Qt.AlignTop)

        self.layout.addWidget(row)
        self._message_widgets.append(row)
        return row

    def _add_copy_menu(self, widget, raw_text):
        """Right-click a message to copy its text or its code."""

        widget.setContextMenuPolicy(Qt.CustomContextMenu)
        widget.customContextMenuRequested.connect(
            lambda pos, target=widget, text=str(raw_text or ""): (
                self._open_copy_menu(target, pos, text)
            )
        )

    def _copy_menu(self, parent, raw_text):
        """Build the right-click copy menu for one message."""

        menu = QMenu(parent)
        copy_message = menu.addAction("Copy message")
        code = code_blocks(raw_text)
        copy_code = menu.addAction("Copy code")
        copy_code.setEnabled(bool(code))

        copy_message.triggered.connect(
            lambda: QApplication.clipboard().setText(str(raw_text or ""))
        )
        copy_code.triggered.connect(
            lambda: QApplication.clipboard().setText(code)
        )
        return menu

    def _open_copy_menu(self, widget, pos, raw_text):
        self._copy_menu(widget, raw_text).exec(widget.mapToGlobal(pos))

    def add_user(self, text, source="text", stamp=None, index=None):
        self._end_run()
        name = "YOU  ·  VOICE" if source == "voice" else "YOU"
        return self._bubble(
            name,
            "chatUser",
            text,
            "bubbleUser",
            align_right=True,
            raw_text=text,
            copyable=True,
            stamp=stamp,
            index=index,
            role="user",
            source=source,
        )

    def add_assistant(self, text, stamp=None, index=None, feedback=None):
        self._end_run()
        html_text = qt_render.render_markdown(
            text,
            self.colors,
            self.fonts["family"],
            self.fonts["code_family"],
        )
        return self._bubble(
            "JARVIS",
            "chatAssistant",
            html_text,
            "bubbleAssistant",
            align_right=False,
            raw_text=text,
            copyable=True,
            stamp=stamp,
            index=index,
            role="assistant",
            feedback=feedback,
        )

    def add_error(self, text, stamp=None):
        self._end_run()
        return self._bubble(
            "JARVIS  ·  PROBLEM",
            "chatError",
            str(text).strip(),
            "bubbleError",
            align_right=False,
            stamp=stamp,
        )

    def add_tool(self, tool, status, message):
        if self._run_card is None:
            self._run_card = QFrame()
            self._run_card.setObjectName("runCard")
            self._run_layout = QVBoxLayout(self._run_card)
            self._run_layout.setContentsMargins(12, 9, 12, 10)
            self._run_layout.setSpacing(3)
            header = QWidget()
            header_layout = QHBoxLayout(header)
            header_layout.setContentsMargins(0, 0, 0, 0)
            title = QLabel("AGENT RUN")
            title.setFont(self.fonts["tiny"])
            title.setProperty("role", "subtle")
            self._run_title = QLabel("0 actions")
            self._run_title.setFont(self.fonts["tiny"])
            self._run_title.setProperty("role", "muted")
            header_layout.addWidget(title)
            header_layout.addStretch(1)
            header_layout.addWidget(self._run_title)
            self._run_layout.addWidget(header)
            self.layout.addWidget(self._run_card)

        self._run_count += 1
        if self._run_title is not None:
            self._run_title.setText(
                f"{self._run_count} action"
                if self._run_count == 1 else f"{self._run_count} actions"
            )

        icon = {
            "ok": "✓",
            "error": "✕",
            "confirmation_required": "!",
        }.get(status, "•")
        label = tool_label(tool)
        detail = str(message or "").strip()
        line = f"{icon}  {label}"
        if detail:
            line += f"   ·   {detail}"

        ok = "wait"
        if status == "ok":
            ok = "true"
        elif status == "error":
            ok = "false"

        color = (
            self.colors["success"]
            if status == "ok"
            else self.colors["error"]
            if status == "error"
            else self.colors["warning"]
        )
        label = QLabel(
            f"<div style='padding:3px 2px;'>"
            f"<span style='color:{color};'>{icon}</span>  "
            f"{_escape(tool_label(tool))}"
            + (f"   ·   {_escape(detail)}" if detail else "")
            + "</div>"
        )
        label.setProperty("ok", ok)
        label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self._run_layout.addWidget(label)
        # Every tool message points at its run card, in order.
        # Several tool messages can share one card.
        self._message_widgets.append(self._run_card)
        return self._run_card

    def add_system(self, text):
        self._end_run()
        label = QLabel(_escape(str(text)))
        label.setWordWrap(True)
        label.setProperty("role", "subtle")
        label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.layout.addWidget(label)
        self._message_widgets.append(label)
        return label

    def message_widgets(self):
        return list(getattr(self, "_message_widgets", []))

    def scroll_to_message(self, index):
        """Scroll so message *index* is near the top of the chat."""
        widgets = self.message_widgets()
        if index < 0 or index >= len(widgets):
            return False
        target = widgets[index]
        if target is None:
            return False

        def jump():
            try:
                y = target.mapTo(self.container, QPoint(0, 0)).y()
            except Exception:
                return
            bar = self.verticalScrollBar()
            bar.setValue(max(0, min(bar.maximum(), y - 24)))

        jump()
        QTimer.singleShot(0, jump)
        QTimer.singleShot(50, jump)
        return True

    def scroll_to_bottom(self):
        # Open at the last message. Repeat while the layout settles,
        # so a long conversation lands at the bottom every time.
        QTimer.singleShot(0, self._scroll_now)
        QTimer.singleShot(50, self._scroll_now)
        QTimer.singleShot(150, self._scroll_now)

    def scroll_to_top(self):
        def reset():
            self.verticalScrollBar().setValue(0)

        # The scroll range settles after the labels have been laid out.
        QTimer.singleShot(0, reset)
        QTimer.singleShot(50, reset)

    def _scroll_now(self):
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

    def set_theme(self, colors, fonts):
        self.colors = colors
        self.fonts = fonts


def _escape(text):
    from html import escape

    return escape(str(text), quote=True)


class _ContextBarWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.segments = []
        self.total = 1
        self.setMinimumHeight(18)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_segments(self, segments, total):
        self.segments = segments or []
        self.total = max(1, total or 1)
        self.update()

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QColor
        painter = QPainter(self)
        rect = self.rect().adjusted(0, 2, 0, -2)
        if rect.height() <= 0:
            painter.end()
            return
        if not self.segments:
            painter.fillRect(rect, QColor("#2a2a2a"))
            painter.end()
            return
        x = rect.left()
        w = rect.width()
        for _label, value, color in self.segments:
            seg_w = int(w * (value / self.total))
            if seg_w < 1 and value > 0:
                seg_w = 1
            painter.fillRect(x, rect.top(), seg_w, rect.height(), color)
            x += seg_w
        if x < rect.right():
            painter.fillRect(x, rect.top(), rect.right() - x, rect.height(), QColor("#2a2a2a"))
        painter.end()


class _ContextGrowthWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.values = []
        self.setMinimumHeight(60)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_values(self, values):
        self.values = values or []
        self.update()

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QColor
        painter = QPainter(self)
        rect = self.rect().adjusted(4, 4, -4, -4)
        if rect.height() <= 0 or not self.values:
            painter.end()
            return
        maxv = max(self.values) if self.values else 1
        maxv = max(1, maxv)
        n = len(self.values)
        bar_w = max(2, rect.width() // max(1, n))
        for i, v in enumerate(self.values):
            h = int(rect.height() * (v / maxv))
            x = rect.left() + i * bar_w
            painter.fillRect(x, rect.bottom() - h, max(1, bar_w - 1), h, QColor("#5b8def"))
        painter.end()


class _ActivityTextLabel(QLabel):
    """A QLabel that tells its row when the text changes."""

    textChanged = Signal()

    def setText(self, text):
        if str(text) == self.text():
            return
        super().setText(text)
        self.textChanged.emit()


class _ActivityStatusRow(QWidget):
    """Status name on the left, value on the right.

    When the panel is too narrow for both, the value moves to a second
    line and stays right-aligned, so text is not clipped.
    """

    def __init__(self, dot, name, value, parent=None):
        super().__init__(parent)
        self.dot = dot
        self.name = name
        self.value = value
        for widget in (dot, name, value):
            widget.setParent(self)
            widget.installEventFilter(self)
        for widget in (name, value):
            if hasattr(widget, "textChanged"):
                widget.textChanged.connect(self._schedule)
        self._stacked = None
        self._adjusting = False
        self._pending = False
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setFixedHeight(15)

    def eventFilter(self, obj, event):
        if obj in (self, self.dot, self.name, self.value) and event.type() in (
            QEvent.Resize,
            QEvent.LayoutRequest,
            QEvent.FontChange,
            QEvent.Show,
        ):
            self._schedule()
        return super().eventFilter(obj, event)

    def _schedule(self):
        if self._pending:
            return
        self._pending = True
        QTimer.singleShot(0, self._scheduled)

    def _scheduled(self):
        self._pending = False
        try:
            self._relayout()
        except RuntimeError:
            # The row was deleted before the queued update ran.
            pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self):
        if self._adjusting:
            return
        width = self.width()
        if width <= 0:
            return
        dot_w = 12
        dot_h = max(self.dot.sizeHint().height(), 11)
        name_hint = self.name.sizeHint()
        value_hint = self.value.sizeHint()
        gap = 8
        margin = 1
        line_gap = 2
        need = dot_w + gap + name_hint.width() + gap + value_hint.width()
        stacked = width < need
        if stacked:
            name_w = max(0, width - dot_w - gap)
            name_h = max(
                name_hint.height(), self.name.heightForWidth(name_w)
            )
            top_h = max(dot_h, name_h)
            total_h = margin * 2 + top_h + line_gap + value_hint.height()
        else:
            name_h = name_hint.height()
            top_h = max(dot_h, name_h, value_hint.height())
            total_h = margin * 2 + top_h
        self._adjusting = True
        try:
            height_changed = self.height() != total_h
            if self._stacked != stacked or height_changed:
                self._stacked = stacked
                self.setFixedHeight(total_h)
            if height_changed:
                parent = self.parentWidget()
                if parent is not None:
                    if parent.layout() is not None:
                        parent.layout().invalidate()
                    parent.updateGeometry()
            if stacked:
                self.dot.setGeometry(
                    0, margin + (top_h - dot_h) // 2, dot_w, dot_h
                )
                self.name.setGeometry(
                    dot_w + gap, margin, name_w, name_h
                )
                value_w = min(width, value_hint.width())
                self.value.setGeometry(
                    width - value_w,
                    margin + top_h + line_gap,
                    value_w,
                    value_hint.height(),
                )
            else:
                self.dot.setGeometry(
                    0, margin + (top_h - dot_h) // 2, dot_w, dot_h
                )
                value_w = value_hint.width()
                self.value.setGeometry(
                    width - value_w,
                    margin + (top_h - value_hint.height()) // 2,
                    value_w,
                    value_hint.height(),
                )
                name_x = dot_w + gap
                name_w = max(0, width - value_w - gap - name_x)
                self.name.setGeometry(
                    name_x,
                    margin + (top_h - name_h) // 2,
                    name_w,
                    name_h,
                )
        finally:
            self._adjusting = False


class QtJarvisWindow(QMainWindow):
    """The main PySide6 window."""

    metrics_ready = Signal(object)
    terminal_line = Signal(object, str)
    wt_handoff_ready = Signal(object)
    wt_projects_needed = Signal()

    def _resize_for_screen(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(1320, 840)
            return

        available = screen.availableGeometry()
        width = min(1440, max(1100, available.width() - 64))
        height = min(900, max(700, available.height() - 120))
        self.resize(width, height)

    def __init__(
        self,
        service=None,
        voice=None,
        wake=None,
        prefs=None,
        voice_listener=None,
    ):
        super().__init__()
        # Release the C++ window (and its child widgets) on close so a
        # closed window does not stay alive in the process.
        self.setAttribute(Qt.WA_DeleteOnClose, True)

        self.prefs = prefs if prefs is not None else Preferences()
        self._apply_startup_settings()

        saved_root = self.prefs.get("code_root")
        if isinstance(saved_root, str) and saved_root.strip():
            try:
                self._code_root = Path(saved_root)
            except Exception:
                self._code_root = PROJECT_ROOT
        else:
            self._code_root = PROJECT_ROOT

        _theme = self.prefs.get("theme", "OpenCode")
        if _theme not in qt_theme.PALETTES:
            _theme = "OpenCode"
            self.prefs.set("theme", _theme, save=False)
        self.colors = qt_theme.palette(_theme)
        self.fonts = qt_theme.fonts()

        self.events = DropOldQueue(maxsize=500)
        self.service = (
            service if service is not None
            else DesktopService(events=self.events)
        )
        self.voice = (
            voice if voice is not None
            else VoiceService(events=self.events)
        )
        # Let DesktopService.close() free the loaded speech engine.
        # This is the same one shared voice service Chat and HUD use.
        try:
            self.service.voice = self.voice
        except Exception:
            pass
        # Apply the saved speech engine (Piper default). Lazy: this
        # only records the choice; the engine loads on first speech.
        try:
            saved_engine = str(self.prefs.get("speech_engine") or "")
            if saved_engine:
                agent = self.voice.speech_agent()
                agent.set_engine(saved_engine)
                # Voice names belong to the engine. Give Maya its saved
                # names, never the Piper ids.
                if saved_engine == "maya":
                    choices = self.prefs.get("maya_voice_choices") or {}
                    if isinstance(choices, dict):
                        for code, name in choices.items():
                            agent.engine.set_voice(code, name)
        except Exception:
            pass
        # One audio worker owns the wake word and command recording. The old
        # WakeWordListener is kept only for the legacy Tk interface.
        self.wake = wake
        self.voice_loop = (
            voice_listener if voice_listener is not None
            else ContinuousVoiceListener(events=self.events)
        )

        self._continuous_active = False
        self._voice_state = "stopped"
        self._voice_listening = False
        self._goodbye_pending = False
        self._voice_generation = 0
        # Duplicate voice callbacks and duplicate turn replies are dropped.
        self._voice_inflight_path = ""
        self._voice_command_guard = DuplicateGuard(seconds=10.0)
        self._handled_turn_events = {}

        self.busy = False
        self.tool_mark = 0
        self._status_busy = False
        self._status = {}
        self._history_ids = []
        self._history_rows = []
        self._closed = False
        self._mic_pulse = False
        self._think_step = 0
        self.activity = "Ready"
        self._loading_history = False
        self.settings_dialog = None
        self.hud = None
        self._hud_hotkey = None
        self._hud_fallback_shortcut = None
        self._hud_hotkey_error = ""
        self._hud_last_good_shortcut = str(
            self.prefs.get("hud_shortcut", "Ctrl+Shift+H") or ""
        )
        self._session_started = time.monotonic()
        self._workspace_buttons = {}
        self._prompt_buttons = {}
        self._model_names = []
        self._model_combo_provider = PROVIDER_LMSTUDIO
        self._model_combo_cache = None
        self._populating_models = False
        self._onboarding_rows = {}
        self._nav_buttons = {}
        self._nav_section = "chat"
        self._saarthi_return_mode = None
        self._nav_labels = {}
        self._nav_headings = []
        self._sidebar_collapsed = False
        self._message_queue = []
        self._code_open = []
        self._code_buffers = {}
        self._code_saved = {}
        self._code_dirty = set()
        self._code_last_ai_question = ""
        self._code_active = None
        self._code_suppress = False
        self._terminal_procs = []
        self._context_tabs = {}
        self._run_started = None
        self._body_syncing = False
        self._code_bottom_syncing = False
        self._code_bottom_last_panel = "Terminal"
        # The last plan from the assistant, shown in the Task tab.
        self._plan_state = {}
        self._last_metrics = {}
        self._metrics_busy = False

        self.setWindowTitle("JARVIS — Personal Assistant")
        self._resize_for_screen()
        self.setMinimumSize(900, 600)
        self.setObjectName("MainWindow")

        self._build()
        self._restore_workspace_controls()
        self._render_current()
        self._refresh_history()
        self._refresh_onboarding()
        self._update_voice_toggle()
        self._update_voice_controls()

        if self.prefs.get("wake_word"):
            self._start_wake()

        QShortcut(QKeySequence("Ctrl+N"), self).activated.connect(
            self._new_from_shortcut
        )
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(
            lambda: self.search.setFocus()
        )
        QShortcut(QKeySequence("Ctrl+,"), self).activated.connect(
            self.open_settings
        )
        QShortcut(QKeySequence("Escape"), self).activated.connect(self._escape)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(80)
        self._poll_timer.timeout.connect(self._poll)
        self._poll_timer.start()

        # The crash watchdog uses this heartbeat. If the UI loop stops,
        # it writes all thread stacks to the native log.
        self._heartbeat_timer = QTimer(self)
        self._heartbeat_timer.setInterval(1000)
        self._heartbeat_timer.timeout.connect(heartbeat)
        self._heartbeat_timer.start()

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(8000)
        self._status_timer.timeout.connect(self._refresh_status)
        self._status_timer.start()

        self._session_timer = QTimer(self)
        self._session_timer.setInterval(1000)
        self._session_timer.timeout.connect(self._tick_session)
        self._session_timer.start()
        self._tick_session()

        self.input.setFocus()
        self._setup_hud(launch_on_start=True)

        self.wt_handoff = None
        self.wt_bridge = None
        self.wt_bridge_status = ""
        self.wt_handoff_ready.connect(self._apply_wt_handoff)
        self.wt_projects_needed.connect(self._load_wt_handoff_projects)
        self._start_wt_bridge()

    def _start_wt_bridge(self):
        """Start the opt-in local WTJSE bridge when configured."""

        try:
            config = BridgeConfig.from_env()
        except BridgeConfigError as error:
            self.wt_bridge_status = f"WTJSE bridge configuration error: {error}"
            print(f"[WTJSE bridge] {self.wt_bridge_status}")
            return
        if not config.enabled:
            return
        try:
            self.wt_handoff = BridgeHandoffCoordinator(
                on_prepared=lambda record: self.wt_handoff_ready.emit(dict(record)),
                on_projects_needed=lambda: self.wt_projects_needed.emit(),
            )
            self.saarthi_page.sync_bridge_state()
            server = BridgeServer(
                config,
                BridgeService(handoff_coordinator=self.wt_handoff),
            )
            url = server.start()
            self.wt_bridge = server
            self.wt_bridge_status = f"WTJSE bridge listening on {url}"
            print(f"[WTJSE bridge] {self.wt_bridge_status}")
        except (BridgeConfigError, BridgeServerError) as error:
            self.wt_bridge = None
            self.wt_bridge_status = f"WTJSE bridge could not start: {error}"
            print(f"[WTJSE bridge] {self.wt_bridge_status}")
        except Exception as error:
            self.wt_bridge = None
            self.wt_bridge_status = (
                f"WTJSE bridge could not start: {type(error).__name__}"
            )
            print(f"[WTJSE bridge] {self.wt_bridge_status}")

    def _load_wt_handoff_projects(self):
        """Load Saarthi projects for a WTJSE handoff on the UI thread."""

        if getattr(self, "_closed", False):
            return
        page = getattr(self, "saarthi_page", None)
        if page is None:
            return
        try:
            page.refresh_projects_for_handoff()
        except Exception:
            pass

    def _apply_wt_handoff(self, record):
        """Bring a prepared WTJSE handoff to the Saarthi page on the UI thread."""

        if getattr(self, "_closed", False):
            return
        page = getattr(self, "saarthi_page", None)
        if page is None:
            return
        try:
            applied = page.apply_bridge_handoff(record)
        except Exception:
            return
        if not applied:
            return
        try:
            self._activate_nav("saarthi")
        except Exception:
            pass
        try:
            self._notify_saarthi(
                {
                    "key": "wt_handoff",
                    "text": "WTJSE handoff prepared in the Saarthi page. Review and confirm submission in JARVIS.",
                }
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # startup settings
    # ------------------------------------------------------------------

    def _apply_startup_settings(self):
        for key, attribute in (
            ("computer_control", "COMPUTER_CONTROL_ENABLED"),
            ("screen_capture", "SCREEN_CAPTURE_ENABLED"),
            ("confirm_destructive", "TOOL_CONFIRM_DESTRUCTIVE"),
        ):
            value = self.prefs.get(key)

            if isinstance(value, bool):
                setattr(Settings, attribute, value)

        microphone = self.prefs.get("microphone")

        if isinstance(microphone, int) and microphone >= 0:
            Settings.VOICE_INPUT_DEVICE = microphone

        choices = self.prefs.get("voice_choices")

        if isinstance(choices, dict):
            catalog = getattr(Settings, "PIPER_VOICES", {})

            for code, voice_id in choices.items():
                if voice_id in catalog and catalog[voice_id].get(
                    "language"
                ) == code:
                    Settings.PIPER_VOICE_CHOICES[code] = voice_id

        model = self.prefs.get("model")

        if isinstance(model, str) and model.strip():
            Settings.LLM_MODEL = model.strip()

        # Apply the saved provider selection and URL/model independently from
        # the LM Studio settings above.
        try:
            apply_provider_preferences(self.prefs)
        except Exception:
            pass

        temperature = self.prefs.get("temperature")

        if isinstance(temperature, (int, float)):
            Settings.LLM_TEMPERATURE = max(0.0, min(2.0, float(temperature)))

        max_tokens = self.prefs.get("max_tokens")

        if isinstance(max_tokens, int) and max_tokens >= 0:
            Settings.LLM_MAX_TOKENS = max_tokens

        language = self.prefs.get("language")

        if language in ("en", "hi", "mr"):
            Settings.LANGUAGE_AUTO_DETECT = False
            Settings.DEFAULT_REPLY_LANGUAGE = language
        elif language == "auto":
            Settings.LANGUAGE_AUTO_DETECT = True

    # ------------------------------------------------------------------
    # layout
    # ------------------------------------------------------------------

    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = ResizeSplitter(Qt.Horizontal)
        body.setObjectName("studioBody")
        body.setChildrenCollapsible(False)
        body.setHandleWidth(6)
        body.setOpaqueResize(True)
        body.splitterMoved.connect(self._on_body_splitter_moved)
        root.addWidget(body, 1)
        self._body_splitter = body

        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setMinimumWidth(self.SIDEBAR_MIN_WIDTH)
        self.sidebar.setMaximumWidth(self.SIDEBAR_MAX_WIDTH)
        body.addWidget(self.sidebar)

        self.center = QFrame()
        self.center.setObjectName("center")
        # Let the center pane shrink between the side panels. Its pages contain
        # wide input rows whose minimum width must not block splitter dragging.
        self.center.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.center.setMinimumWidth(360)
        body.addWidget(self.center)

        self.activity_panel = QFrame()
        self.activity_panel.setObjectName("activityPanel")
        self.activity_panel.setMinimumWidth(self.RIGHT_PANEL_MIN_WIDTH)
        self.activity_panel.setMaximumWidth(self.RIGHT_PANEL_MAX_WIDTH)
        body.addWidget(self.activity_panel)
        self._mark_resize_handle(body, 1, "Drag to resize the left bar")
        self._mark_resize_handle(body, 2, "Drag to resize the right bar")

        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setStretchFactor(2, 0)
        right_width = int(self.prefs.get("right_panel_width", 256) or 256)
        right_width = max(
            self.RIGHT_PANEL_MIN_WIDTH,
            min(self.RIGHT_PANEL_MAX_WIDTH, right_width),
        )
        self._set_body_splitter_sizes([240, 760, right_width])

        self._right_panel_visible = bool(self.prefs.get("right_panel", True))

        self._build_sidebar()
        self._build_center()
        self._build_activity()
        self._build_status_bar()

        if not self.prefs.get("sidebar", True):
            self._sidebar_collapsed = True
        self._apply_sidebar_width()
        self._right_panel_visible = bool(self.prefs.get("right_panel", True))
        self.activity_panel.setVisible(self._right_panel_visible)
        if hasattr(self, "activity_toggle"):
            self.activity_toggle.blockSignals(True)
            self.activity_toggle.setChecked(self._right_panel_visible)
            self.activity_toggle.blockSignals(False)

        qt_theme.apply(QApplication.instance(), self.colors)
        self.setStyleSheet(qt_theme.stylesheet(self.colors))

    def _build_sidebar(self):
        colors = self.colors
        fonts = self.fonts
        sidebar = self.sidebar
        # The conversation spine moves onto this bar when it is collapsed.
        sidebar.installEventFilter(self)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(6)

        # ---- Top: one slim row (both modes) ----
        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)

        logo = QFrame()
        logo.setFixedSize(32, 32)
        logo.setObjectName("logo")
        logo_layout = QVBoxLayout(logo)
        logo_layout.setContentsMargins(0, 0, 0, 0)
        logo_label = QLabel("J")
        logo_label.setAlignment(Qt.AlignCenter)
        logo_label.setFont(fonts["bold"])
        logo_label.setStyleSheet(
            f"color:{colors.get('on_accent', colors['text'])}; background:transparent;"
        )
        logo_layout.addWidget(logo_label)
        header_layout.addWidget(logo)
        self.sidebar_logo = logo

        title = QLabel("JARVIS")
        title.setFont(fonts["heading"])
        header_layout.addWidget(title, 1)
        self._sidebar_names = title

        collapse = QPushButton("‹")
        collapse.setObjectName("sidebarCollapse")
        collapse.setFixedSize(26, 26)
        collapse.setToolTip("Collapse sidebar")
        collapse.clicked.connect(self.toggle_sidebar)
        self.sidebar_collapse_btn = collapse
        header_layout.addWidget(collapse)
        layout.addWidget(header)

        # ---- Middle: two panels, one visible at a time ----
        self.sidebar_stack = QStackedWidget()
        self.sidebar_stack.setObjectName("sidebarStack")
        layout.addWidget(self.sidebar_stack, 1)

        # Chat panel: New Chat + Search + conversation list only.
        self.chat_sidebar_panel = QWidget()
        chat_layout = QVBoxLayout(self.chat_sidebar_panel)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(6)

        new_button = QPushButton("New Chat")
        new_button.setObjectName("primary")
        new_button.setMinimumHeight(40)
        new_button.setToolTip("Start a new conversation")
        apply_icon(new_button, "plus", self.colors, 18)
        new_button.clicked.connect(self.new_conversation)
        chat_layout.addWidget(new_button)
        self.new_conversation_btn = new_button

        self.search = QLineEdit(placeholderText="Search conversations")
        self.search.setObjectName("searchShell")
        self.search.setFixedHeight(34)
        self.search.setClearButtonEnabled(True)
        self.search.setToolTip("Search conversations")
        self.search.textChanged.connect(lambda _text: self._refresh_history())
        chat_layout.addWidget(self.search)

        # No heading: the list is the content. Kept hidden for old code.
        recent = QLabel("CONVERSATIONS")
        recent.setVisible(False)
        chat_layout.addWidget(recent)
        self._sidebar_conversations_label = recent

        history_area = QWidget()
        history_layout = QVBoxLayout(history_area)
        history_layout.setContentsMargins(0, 0, 0, 0)
        history_layout.setSpacing(2)

        self.history = QListWidget()
        self.history.setObjectName("history")
        self.history.setWordWrap(False)
        self.history.setTextElideMode(Qt.ElideRight)
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.history.setSpacing(2)
        self.history.setUniformItemSizes(True)
        self.history.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.history.currentItemChanged.connect(self._history_selected)
        self.history.setContextMenuPolicy(Qt.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self._open_history_menu)
        history_layout.addWidget(self.history, 1)

        self.no_history = QLabel(
            "No conversations yet.\nStart one with New Chat."
        )
        self.no_history.setAlignment(Qt.AlignCenter)
        self.no_history.setFont(fonts["small"])
        self.no_history.setWordWrap(True)
        self.no_history.setProperty("role", "subtle")
        history_layout.addWidget(self.no_history, 1)
        chat_layout.addWidget(history_area, 1)
        self.sidebar_stack.addWidget(self.chat_sidebar_panel)

        # Code panel: project name + file search + open files + the ONE
        # file tree (created here, reused by Code Studio; never duplicated).
        self.code_sidebar_panel = QWidget()
        code_layout = QVBoxLayout(self.code_sidebar_panel)
        code_layout.setContentsMargins(0, 0, 0, 0)
        code_layout.setSpacing(6)

        explorer_title = QLabel("EXPLORER")
        explorer_title.setFont(fonts["tiny"])
        explorer_title.setProperty("role", "caption")
        code_layout.addWidget(explorer_title)

        root = self._project_root()
        self.sidebar_project_label = ElidedLabel(root.name or str(root))
        self.sidebar_project_label.setFont(fonts["bold"])
        self.sidebar_project_label.setToolTip(str(root))
        self.sidebar_project_label.setProperty("role", "sidebarProject")
        project_row = QWidget()
        project_layout = QHBoxLayout(project_row)
        project_layout.setContentsMargins(0, 0, 0, 0)
        project_layout.setSpacing(4)
        project_layout.addWidget(self.sidebar_project_label, 1)
        code_layout.addWidget(project_row)

        actions = project_layout
        new_file_btn = Button("", kind="tertiary", icon_name="plus", colors=self.colors, tool_tip="New file")
        new_file_btn.setObjectName("iconButton")
        new_file_btn.setFixedSize(30, 30)
        new_file_btn.clicked.connect(self._code_new_file)
        actions.addWidget(new_file_btn)
        new_folder_btn = Button("", kind="tertiary", icon_name="folder", colors=self.colors, tool_tip="New folder")
        new_folder_btn.setObjectName("iconButton")
        new_folder_btn.setFixedSize(30, 30)
        new_folder_btn.clicked.connect(self._code_new_folder)
        actions.addWidget(new_folder_btn)
        change_folder_btn = Button("", kind="tertiary", icon_name="search", colors=self.colors, tool_tip="Change folder to work on")
        change_folder_btn.setObjectName("iconButton")
        change_folder_btn.setFixedSize(30, 30)
        change_folder_btn.clicked.connect(self._change_code_root)
        actions.addWidget(change_folder_btn)
        self.sidebar_change_folder_btn = change_folder_btn
        actions.addStretch(1)
        self.sidebar_code_actions = (new_file_btn, new_folder_btn, change_folder_btn)
        code_layout.addLayout(actions)

        # File tree lives inside Code Studio now (VS Code style).
        # This left panel keeps project header, actions and search.
        # The tree widget is created in _build_code_studio and reparented
        # nowhere; code_search here drives that tree.
        self._sidebar_code_search = QLineEdit()
        self.code_search = self._sidebar_code_search
        self.code_search.setObjectName("contextSearch")
        self.code_search.setPlaceholderText("Search files…")
        self.code_search.setToolTip("Search files in this project")
        self.code_search.setClearButtonEnabled(True)
        self.code_search.setFixedHeight(32)
        self.code_search.textChanged.connect(lambda _t="": self._refresh_file_tree())
        code_layout.addWidget(self.code_search)

        # The one real file tree is added here by _build_code_studio.
        self._code_tree_holder = QWidget()
        self._code_tree_holder_layout = QVBoxLayout(self._code_tree_holder)
        self._code_tree_holder_layout.setContentsMargins(0, 0, 0, 0)
        self._code_tree_holder_layout.setSpacing(0)
        code_layout.addWidget(self._code_tree_holder, 1)
        # Kept hidden for old code/tests; it no longer shows a note.
        self._code_files_note = QLabel("")
        self._code_files_note.setVisible(False)
        code_layout.addWidget(self._code_files_note)
        self.sidebar_stack.addWidget(self.code_sidebar_panel)

        # Hidden onboarding/session widgets that other code updates.
        # They stay out of sight; the behaviour is unchanged.
        self.session_left = QLabel("Unlimited")
        self.session_timer = QLabel("Local session 00:00")
        self.onboarding_count = QLabel("0/4")
        self.connection_summary = QLabel("Checking connection…")
        for hidden in (self.session_left, self.session_timer,
                       self.onboarding_count, self.connection_summary):
            hidden.setVisible(False)
            layout.addWidget(hidden)
        for key, label in (
            ("message", "Send a message"),
            ("voice", "Try voice input"),
            ("settings", "Open Settings"),
            ("pin", "Pin a task"),
        ):
            step = QLabel(f"◻  {label}")
            step.setVisible(False)
            layout.addWidget(step)
            self._onboarding_rows[key] = step

        # ---- Bottom: Settings, fixed in both modes ----
        sep = QFrame()
        sep.setFixedHeight(8)
        sep.setStyleSheet("background: transparent; border: none;")
        sep.setObjectName("navSeparator")
        layout.addWidget(sep)
        self._sidebar_separator = sep

        saarthi_btn = QPushButton("Saarthi")
        saarthi_btn.setObjectName("navLabel")
        saarthi_btn.setMinimumHeight(36)
        saarthi_btn.setToolTip("Saarthi Studio development tasks")
        saarthi_btn.setAccessibleName("Saarthi Studio")
        apply_icon(saarthi_btn, "sparkles", self.colors, 18)
        saarthi_btn.setCursor(Qt.PointingHandCursor)
        saarthi_btn.setCheckable(True)
        saarthi_btn.clicked.connect(lambda: self._activate_nav("saarthi"))
        layout.addWidget(saarthi_btn)
        self.sidebar_saarthi_btn = saarthi_btn
        self._nav_buttons["saarthi"] = saarthi_btn
        self._nav_labels["saarthi"] = saarthi_btn

        settings_btn = QPushButton("Settings")
        settings_btn.setObjectName("navLabel")
        settings_btn.setMinimumHeight(36)
        settings_btn.setToolTip("Settings")
        apply_icon(settings_btn, "settings", self.colors, 18)
        settings_btn.setCursor(Qt.PointingHandCursor)
        settings_btn.clicked.connect(lambda: self.open_settings("general"))
        layout.addWidget(settings_btn)
        self.sidebar_settings_btn = settings_btn
        self._nav_buttons["settings"] = settings_btn
        self._nav_labels["settings"] = settings_btn

        # Legacy nav dicts kept for older code/tests. These buttons are
        # hidden; workspace switching now lives in the centre header.
        self._apply_sidebar_for_workspace(
            self.prefs.get("workspace_mode", "Chat")
        )

    def _apply_sidebar_for_workspace(self, mode):
        mode = mode if mode in WORKSPACE_MODES else "Chat"
        self._workspace_mode = mode
        self.prefs.set("workspace_page", mode, save=False)
        if hasattr(self, "sidebar_stack"):
            index = 1 if mode == "Code" else 0
            if self.sidebar_stack.currentIndex() != index:
                self.sidebar_stack.setCurrentIndex(index)
        collapsed = bool(getattr(self, "_sidebar_collapsed", False))
        if hasattr(self, "chat_sidebar_panel"):
            self.chat_sidebar_panel.setVisible(not collapsed and mode == "Chat")
        if hasattr(self, "code_sidebar_panel"):
            self.code_sidebar_panel.setVisible(not collapsed and mode == "Code")
        if hasattr(self, "sidebar_settings_btn"):
            self.sidebar_settings_btn.setVisible(True)

    def _refresh_sidebar_open_files(self):
        # Kept for callers. Open files now live only in the editor area;
        # the sidebar holds the one file tree. Nothing to sync here.
        return

    def _sidebar_close_open(self, path):
        if path in getattr(self, "_code_open", []):
            self._code_close_tab(self._code_open.index(path))

    def _code_tree_clicked(self, item, _column):
        # One click opens a file. Folders toggle on click too, so the
        # tree is usable without double-click. Double-click still works.
        path = item.data(0, Qt.UserRole)
        if not path:
            return
        target = Path(str(path))
        if target.is_dir():
            item.setExpanded(not item.isExpanded())
            return
        self._code_open_file(target)

    def _build_center(self):
        colors = self.colors
        fonts = self.fonts
        center = self.center
        # A thin conversation map sits right beside the left bar.
        row = QHBoxLayout(center)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self._center_row = row
        self.conversation_spine = ConversationSpine(colors, center)
        self.conversation_spine.set_on_point_clicked(self._jump_to_spine_point)
        row.addWidget(self.conversation_spine)
        content = QWidget()
        content.setObjectName("centerContent")
        row.addWidget(content, 1)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("headerBar")
        header_outer = QVBoxLayout(header)
        header_outer.setContentsMargins(18, 10, 18, 10)
        header_outer.setSpacing(2)
        header_top = QWidget(header)
        header_top_layout = QHBoxLayout(header_top)
        header_top_layout.setContentsMargins(0, 0, 0, 0)
        header_top_layout.setSpacing(8)
        nav_host = FlowWidget(header_top, spacing=8, row_spacing=6)
        header_layout = nav_host.flow
        header_top_layout.addWidget(nav_host, 1)

        menu = QPushButton(self)
        menu.setObjectName("iconButton")
        menu.setFixedSize(34, 34)
        menu.setToolTip("Expand or collapse sidebar")
        apply_icon(menu, "menu", self.colors, 19)
        menu.setIconSize(QSize(19, 19))
        menu.setCursor(Qt.PointingHandCursor)
        menu.clicked.connect(self.toggle_sidebar)
        # Moved into the View menu at the top right.
        menu.setVisible(False)
        self.sidebar_expand_btn = menu

        self.workspace_title = ElidedLabel("Chat")
        self.workspace_title.setFont(fonts["bold"])
        self.workspace_title.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        header_layout.addWidget(self.workspace_title)

        self._workspace_buttons = {}
        ws_group = QButtonGroup(self)
        ws_group.setExclusive(True)
        for mode, label, icon_name in (
            ("Chat", "Chat", "message-square"),
            ("Code", "Code", "code"),
        ):
            btn = Button(label, kind="tertiary", icon_name=icon_name,
                         colors=self.colors)
            btn.setObjectName("workspaceButton")
            btn.setIconSize(QSize(16, 16))
            btn.setCheckable(True)
            btn.setToolTip(f"{label} workspace")
            btn.clicked.connect(
                lambda _checked=False, m=mode: self._set_workspace_mode(m)
            )
            ws_group.addButton(btn)
            header_layout.addWidget(btn)
            self._workspace_buttons[mode] = btn

        # Third top option: Details. Opens the whole More-details section
        # (tabs, LIVE DATA facts, RUN LOG) as a centre page.
        self.details_workspace_btn = Button(
            "Details", kind="tertiary", icon_name="activity",
            colors=self.colors, parent=self,
        )
        self.details_workspace_btn.setObjectName("workspaceButton")
        self.details_workspace_btn.setIconSize(QSize(16, 16))
        self.details_workspace_btn.setCheckable(True)
        self.details_workspace_btn.setToolTip(
            "Show task, context, changes, review, memory, agents and facts"
        )
        self.details_workspace_btn.clicked.connect(self._toggle_details_page)
        ws_group.addButton(self.details_workspace_btn)
        # Moved into the View menu at the top right.
        self.details_workspace_btn.setVisible(False)
        self._workspace_buttons["Details"] = self.details_workspace_btn
        self._details_group = ws_group

        titles = QWidget(header)
        titles.setMinimumWidth(0)
        titles.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        titles_layout = QVBoxLayout(titles)
        titles_layout.setContentsMargins(0, 0, 0, 0)
        titles_layout.setSpacing(0)
        self.title_var = ElidedLabel("New conversation")
        self.title_var.setFont(fonts["bold"])
        self.subtitle_label = ElidedLabel("JARVIS runs on this computer")
        self.subtitle_label.setFont(fonts["tiny"])
        self.subtitle_label.setProperty("role", "subtle")
        titles_layout.addWidget(self.title_var)
        titles_layout.addWidget(self.subtitle_label)
        header_outer.addWidget(header_top)
        header_outer.addWidget(titles)
        self._center_header_outer = header_outer
        self._center_header_top_layout = header_top_layout
        self._center_header_nav_host = nav_host
        self._center_header_titles = titles
        self._center_header_wide = None
        self.center.installEventFilter(self)

        self.status_pill = QFrame()
        self.status_pill.setObjectName("statusPill")
        pill_layout = QHBoxLayout(self.status_pill)
        pill_layout.setContentsMargins(8, 3, 8, 3)
        pill_layout.setSpacing(6)
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet(f"color:{colors['success']};")
        self.header_status = QLabel("Ready")
        self.header_status.setObjectName("statusPillText")
        pill_layout.addWidget(self.status_dot)
        pill_layout.addWidget(self.header_status)
        header_layout.addWidget(self.status_pill)

        self.copy_chat_button = Button(
            "Copy chat",
            kind="tertiary",
            colors=self.colors,
            parent=self,
            tool_tip="Copy all messages in this conversation",
        )
        self.copy_chat_button.setAccessibleName("Copy conversation")
        self.copy_chat_button.clicked.connect(self._copy_conversation)
        header_layout.addWidget(self.copy_chat_button)

        # The word "Activity" is the button. No separate switch.
        self.activity_toggle = QPushButton("Activity", self)
        self.activity_toggle.setObjectName("activityButton")
        self.activity_toggle.setCheckable(True)
        self.activity_toggle.setFixedSize(76, 28)
        self.activity_toggle.setCursor(Qt.PointingHandCursor)
        self.activity_toggle.setAccessibleName("Activity panel")
        self.activity_toggle.setToolTip("Show or hide the activity panel")
        self.activity_toggle.setFocusPolicy(Qt.StrongFocus)
        self.activity_toggle.toggled.connect(self._activity_switch_toggled)
        self.activity_label = self.activity_toggle
        self.activity_box = self.activity_toggle
        _act_on = bool(getattr(self, "_right_panel_visible", True))
        self.activity_toggle.setChecked(_act_on)
        # Moved into the View menu at the top right.
        self.activity_toggle.setVisible(False)

        self.hud_button = QPushButton("HUD", self)
        self.hud_button.setObjectName("activityButton")
        self.hud_button.setFixedSize(54, 28)
        self.hud_button.setCursor(Qt.PointingHandCursor)
        self.hud_button.setAccessibleName("Floating HUD")
        self.hud_button.setToolTip("Show or hide floating HUD (Ctrl+Shift+H)")
        self.hud_button.setFocusPolicy(Qt.StrongFocus)
        self.hud_button.clicked.connect(self.toggle_hud)
        # Moved into the View menu at the top right.
        self.hud_button.setVisible(False)

        settings_button = QPushButton(self)
        settings_button.setObjectName("iconButton")
        settings_button.setFixedSize(34, 34)
        apply_icon(settings_button, "settings", self.colors, 19)
        settings_button.setIconSize(QSize(19, 19))
        settings_button.setCursor(Qt.PointingHandCursor)
        settings_button.setToolTip("Settings")
        settings_button.clicked.connect(lambda: self.open_settings("general"))
        # Moved into the View menu at the top right.
        settings_button.setVisible(False)
        self.header_settings_btn = settings_button

        # One View menu at the top right, like the Hermes agent.
        self.view_menu_button = QPushButton()
        self.view_menu_button.setObjectName("iconButton")
        self.view_menu_button.setFixedSize(34, 34)
        apply_icon(self.view_menu_button, "menu", self.colors, 19)
        self.view_menu_button.setIconSize(QSize(19, 19))
        self.view_menu_button.setCursor(Qt.PointingHandCursor)
        self.view_menu_button.setToolTip("View menu")
        self.view_menu_button.setAccessibleName("View menu")
        self.view_menu_button.setStyleSheet(
            "QPushButton::menu-indicator { image: none; width: 0px; }"
        )
        self.view_menu = QMenu(self.view_menu_button)
        self.view_menu.aboutToShow.connect(self._refresh_view_menu)
        self.view_menu_left_action = self.view_menu.addAction("Left panel")
        self.view_menu_left_action.setCheckable(True)
        self.view_menu_left_action.triggered.connect(
            lambda: self.toggle_sidebar()
        )
        self.view_menu_right_action = self.view_menu.addAction("Right panel")
        self.view_menu_right_action.setCheckable(True)
        self.view_menu_right_action.triggered.connect(
            lambda: self.toggle_right_panel()
        )
        self.view_menu_hud_action = self.view_menu.addAction("Show HUD")
        self.view_menu_hud_action.setCheckable(True)
        self.view_menu_hud_action.triggered.connect(lambda: self.toggle_hud())
        self.view_menu_details_action = self.view_menu.addAction("Details")
        self.view_menu_details_action.setCheckable(True)
        self.view_menu_details_action.triggered.connect(
            lambda: self._toggle_details_page()
        )
        self.view_menu.addSeparator()
        self.view_menu_settings_action = self.view_menu.addAction("Settings")
        self.view_menu_settings_action.triggered.connect(
            lambda: self.open_settings("general")
        )
        self.view_menu_button.setMenu(self.view_menu)
        self._refresh_view_menu()
        header_top_layout.addWidget(self.view_menu_button, 0, Qt.AlignTop)
        self._arrange_center_header(
            self.center.width() >= design_tokens.BREAKPOINT_CONTENT_COMPACT
        )

        layout.addWidget(header)

        separator = QFrame()
        separator.setFixedHeight(8)
        separator.setStyleSheet("background: transparent; border: none;")
        layout.addWidget(separator)

        self.pages = QStackedWidget()
        self.pages.setObjectName("workspacePages")

        self.chat_page = QWidget()
        self.chat_page.setObjectName("chatPage")
        chat_layout = QVBoxLayout(self.chat_page)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(0)
        self._chat_layout = chat_layout

        self.chat_view = ChatView(content, colors, fonts)
        self.chat_view.set_action_handler(self._message_action)
        self.chat_view.set_on_scroll(self._sync_spine_active)
        # The spine's right-edge rail drives the chat's own scrollbar, so
        # both controls always share one scroll position and range.
        self.conversation_spine.set_scroll_bar(
            self.chat_view.verticalScrollBar()
        )
        chat_layout.addWidget(self.chat_view, 1)

        self.welcome = QFrame()
        self.welcome.setObjectName("welcomeCard")
        welcome_layout = QVBoxLayout(self.welcome)
        welcome_layout.setContentsMargins(28, 24, 28, 24)
        welcome_layout.setSpacing(8)
        welcome_layout.setAlignment(Qt.AlignCenter)

        logo = QFrame()
        logo.setFixedSize(92, 92)
        logo.setObjectName("logoLarge")
        logo_layout = QVBoxLayout(logo)
        logo_label = QLabel("J")
        logo_label.setAlignment(Qt.AlignCenter)
        logo_label.setFont(fonts["brand"])
        logo_label.setStyleSheet(
            f"color:{colors.get('on_accent', colors['text'])}; background:transparent;"
        )
        logo_layout.addWidget(logo_label)
        welcome_layout.addWidget(logo, 0, Qt.AlignHCenter)

        self.hero = QLabel(greeting() + ".")
        self.hero.setAlignment(Qt.AlignCenter)
        self.hero.setFont(fonts["hero"])
        welcome_layout.addWidget(self.hero)

        self.question = QLabel("How can I help you today?")
        self.question.setAlignment(Qt.AlignCenter)
        self.question.setFont(fonts["heading"])
        self.question.setProperty("role", "muted")
        welcome_layout.addWidget(self.question)

        hint = QLabel("Type a message below, or press Speak.")
        hint.setAlignment(Qt.AlignCenter)
        hint.setFont(fonts["small"])
        hint.setProperty("role", "subtle")
        welcome_layout.addWidget(hint)

        grid = QWidget()
        grid_layout = QVBoxLayout(grid)
        grid_layout.setContentsMargins(0, 14, 0, 0)
        grid_layout.setSpacing(6)
        for index, (label, prompt) in enumerate(SUGGESTIONS):
            button = QPushButton(label + "   ›")
            button.setObjectName("ghost")
            button.setMinimumHeight(40)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, value=prompt: self._use_suggestion(value)
            )
            grid_layout.addWidget(button)
        welcome_layout.addWidget(grid, 1)
        self.welcome.setVisible(False)
        chat_layout.addWidget(self.welcome, 1)

        self.thinking = QLabel("● Thinking")
        self.thinking.setObjectName("thinking")
        self.thinking.setFont(fonts["bold"])
        self.thinking.setVisible(False)
        chat_layout.addWidget(self.thinking)

        self._build_queue_card(chat_layout)
        self.pages.addWidget(self.chat_page)
        self._build_code_studio(self.pages)

        # Details page (index 2). The tab widget is built later by
        # _build_context_panel and reparented here; facts and run log
        # are reparented here too. See _place_details_widgets().
        self.details_page = QWidget()
        self.details_page.setObjectName("detailsPage")
        self._details_layout = QVBoxLayout(self.details_page)
        self._details_layout.setContentsMargins(14, 12, 14, 12)
        self._details_layout.setSpacing(8)
        details_intro = QLabel("Task, context, changes, review, memory, agents, facts and run log.")
        details_intro.setFont(fonts["small"])
        details_intro.setWordWrap(True)
        details_intro.setProperty("role", "muted")
        self._details_layout.addWidget(details_intro)
        self.pages.addWidget(self.details_page)
        # Saarthi Studio page (index 3). Separate from Code Studio files.
        self.saarthi_page = SaarthiPage(self)
        self.saarthi_page.set_on_back(self.return_from_saarthi)
        self.pages.addWidget(self.saarthi_page)
        self._saarthi_chat_log = []
        self._saarthi_notifications = []
        layout.addWidget(self.pages, 1)
        self._build_input()
        self.hint = QLabel(HINT)
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setFont(fonts["tiny"])
        self.hint.setProperty("role", "subtle")
        layout.addWidget(self.hint)

    def _build_input(self):
        colors = self.colors
        fonts = self.fonts

        shell = QFrame()
        shell.setObjectName("inputCard")
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(10, 10, 10, 8)
        shell_layout.setSpacing(6)

        self.recording_bar = QFrame()
        self.recording_bar.setObjectName("recordingBar")
        recording_layout = QHBoxLayout(self.recording_bar)
        recording_layout.setContentsMargins(10, 4, 6, 4)
        self.recording_dot = QLabel("●")
        self.recording_dot.setStyleSheet(
            f"color:{colors['error']}; font-size:{design_tokens.FONT_TITLE_PX}px;"
        )
        listening = QLabel("Listening…  speak now")
        listening.setFont(fonts["small"])
        recording_layout.addWidget(self.recording_dot)
        recording_layout.addWidget(listening, 1)

        self.recording_stop = QPushButton("Stop")
        self.recording_stop.clicked.connect(self.stop_current)
        recording_layout.addWidget(self.recording_stop)
        self.recording_bar.setVisible(False)
        shell_layout.addWidget(self.recording_bar)

        # Prompt mode chips now live in the single bottom bar below.
        self._prompt_group = QButtonGroup(self)
        self._prompt_group.setExclusive(True)
        self._prompt_buttons = {}

        # Attachment chips (Phase 5): name, type, size, Remove.
        self._pending_attachments = []
        self.attachment_chips_box = QWidget()
        self.attachment_chips_box.setObjectName("attachmentChips")
        self.attachment_chips_layout = QVBoxLayout(self.attachment_chips_box)
        self.attachment_chips_layout.setContentsMargins(0, 0, 0, 0)
        self.attachment_chips_layout.setSpacing(2)
        self.attachment_chips_box.setVisible(False)
        shell_layout.addWidget(self.attachment_chips_box)

        self.input = ChatInput()
        self.input.setObjectName("input")
        self.input.setPlaceholderText(PLACEHOLDER)
        self.input.setMinimumHeight(44)
        self.input.setMaximumHeight(56)
        self.input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.input.textSubmitted.connect(self.send_text)
        self.input.textChanged.connect(
            lambda _text=None: self._sync_send_state()
        )
        shell_layout.addWidget(self.input)

        # ---- One bottom bar for everything under the text box ----
        row = FlowWidget(spacing=6, row_spacing=6)
        row.setObjectName("chatBar")
        row_layout = row.flow
        row_layout.setContentsMargins(2, 0, 2, 0)

        self.mic_button = QPushButton("Speak")
        self.mic_button.setToolTip(
            "Click to start listening. Click again to stop and send."
        )
        self.attach_button = QPushButton("Attach")
        self.attach_button.setToolTip(
            "Attach text, code or picture files as context in your next "
            "message. Pictures need a local vision model in LM Studio."
        )
        self.attach_button.clicked.connect(self._attach_file)
        row_layout.addWidget(self.attach_button)

        self.screen_button = QPushButton("Screen")
        self.screen_button.setToolTip(
            "Look at the screen (menu, preview, then analyse). "
            "Needs 'Allow screen reading' permission first."
        )
        self.screen_button.clicked.connect(self._screen_action)
        row_layout.addWidget(self.screen_button)

        self.mic_button.clicked.connect(self.toggle_recording)
        row_layout.addWidget(self.mic_button)

        self.send_voice_button = QPushButton("Send voice")
        self.send_voice_button.setToolTip(
            "Stop recording and send the spoken message"
        )
        self.send_voice_button.clicked.connect(self.send_voice)
        self.send_voice_button.setVisible(False)
        row_layout.addWidget(self.send_voice_button)

        self.stop_voice_button = QPushButton("Stop voice")
        self.stop_voice_button.setObjectName("ghost")
        self.stop_voice_button.clicked.connect(self.stop_speaking)
        self.stop_voice_button.setVisible(False)
        row_layout.addWidget(self.stop_voice_button)

        # Local model picker sits in the same bar.
        self.model_combo = QComboBox()
        self.model_combo.setObjectName("modelCombo")
        self.model_combo.setMinimumWidth(170)
        self.model_combo.setMaximumWidth(300)
        self.model_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.model_combo.setMinimumContentsLength(14)
        self.model_combo.setToolTip(
            "Choose a model loaded in LM Studio. Cloud models are not used."
        )
        self.model_combo.addItem(
            "Local \u00b7 " + (Settings.LLM_MODEL or "no model"),
            Settings.LLM_MODEL or "",
        )
        self.model_combo.currentIndexChanged.connect(self._model_selected)
        row_layout.addWidget(self.model_combo)

        # Prompt mode chips (Build / Plan / Mission / Skills)
        for name in PROMPT_MODES:
            button = QPushButton(name)
            button.setObjectName("promptChip")
            button.setCheckable(True)
            button.setMinimumHeight(24)
            button.clicked.connect(
                lambda _checked=False, value=name: self._set_prompt_mode(value)
            )
            self._prompt_group.addButton(button)
            row_layout.addWidget(button)
            self._prompt_buttons[name] = button

        def _toggle_group(label_text, switch, tip, accessible):
            group = QWidget()
            group_layout = QHBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(6)
            label = QLabel(label_text)
            label.setFont(fonts["small"])
            group_layout.addWidget(label)
            switch.setAccessibleName(accessible)
            switch.setToolTip(tip)
            group_layout.addWidget(switch)
            row_layout.addWidget(group)
            return label

        self.continuous_quick = Switch()
        self.continuous_quick_label = _toggle_group(
            "Continuous", self.continuous_quick,
            "Listen for follow-up commands without the wake word",
            "Continuous listening",
        )
        self.continuous_quick.toggled.connect(self._continuous_switch_toggled)

        apply_icon(self.screen_button, "eye", self.colors, 16)
        apply_icon(self.attach_button, "paperclip", self.colors, 16)
        apply_icon(self.mic_button, "mic", self.colors, 16)

        self.voice_toggle = Switch()
        self.voice_toggle_label = _toggle_group(
            "Voice output", self.voice_toggle,
            "On\u002fOff: speak replies aloud",
            "Voice output",
        )
        self.voice_toggle.toggled.connect(self._voice_switch_toggled)

        self.stop_button = QPushButton("Stop")
        self.stop_button.setObjectName("danger")
        self.stop_button.clicked.connect(self.stop_current)
        self.stop_button.setVisible(False)
        row_layout.addWidget(self.stop_button)

        self.send_button = QPushButton("Send")
        apply_icon(self.send_button, "send", self.colors, 16)
        apply_icon(self.stop_button, "square", self.colors, 14)
        self.send_button.setObjectName("primary")
        self.send_button.clicked.connect(self.send_text)
        row_layout.addWidget(self.send_button)

        shell_layout.addWidget(row)

        # Kept hidden for old code. The model picker is in the bar above.
        self.model_note = QLabel("LM Studio \u00b7 local only")
        self.model_note.setVisible(False)
        shell_layout.addWidget(self.model_note)

        shell.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.input_shell = shell
        self._chat_layout.insertWidget(self._chat_layout.count() - 1, shell)

    # ------------------------------------------------------------------
    # activity panel
    # ------------------------------------------------------------------

    def _build_activity(self):
        colors = self.colors
        fonts = self.fonts
        panel = self.activity_panel
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Fixed header outside the scroll area, so it stays visible.
        header = QWidget()
        header.setObjectName("activityHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(12, 10, 8, 8)
        header_layout.setSpacing(8)
        title = QLabel("Activity")
        title.setObjectName("activityTitle")
        title.setFont(fonts["bold"])
        header_layout.addWidget(title, 1)
        close = QPushButton("✕")
        close.setObjectName("iconButton")
        close.setFixedSize(28, 28)
        close.setToolTip("Close the activity panel")
        close.setAccessibleName("Close activity panel")
        close.clicked.connect(self.toggle_right_panel)
        header_layout.addWidget(close, 0, Qt.AlignVCenter)
        outer.addWidget(header, 0)
        self.activity_header = header
        self.activity_title = title
        self.activity_close_button = close

        scroll = QScrollArea()
        scroll.setObjectName("activityScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        body = QWidget()
        body.setObjectName("activityBody")
        body.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(12, 4, 12, 12)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignTop)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.activity_body = body
        self.activity_scroll = scroll

        self.status_labels = {}
        self.status_dots = {}
        self._status_rows = []

        for key, label in (
            ("assistant", "Assistant"),
            ("ai", "AI connection"),
            ("voice", "Voice"),
            ("microphone", "Microphone"),
            ("computer", "Computer control"),
        ):
            dot = QLabel("●")
            dot.setFixedWidth(12)
            dot.setAlignment(Qt.AlignCenter)
            dot.setStyleSheet(f"color:{colors['muted']};")
            name = _ActivityTextLabel(label)
            name.setFont(fonts["small"])
            name.setProperty("role", "muted")
            name.setWordWrap(True)
            name.setMinimumWidth(0)
            name.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
            value = _ActivityTextLabel("…")
            value.setFont(fonts["small"])
            value.setProperty("role", "text")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

            row = _ActivityStatusRow(dot, name, value)
            row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            self._status_rows.append(row)
            self.status_labels[key] = value
            self.status_dots[key] = dot

        # System status: NOW heading, workspace label, current activity and
        # its status rows, all in one flat card.
        now = QFrame()
        now.setObjectName("section")
        now.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        now_layout = QVBoxLayout(now)
        now_layout.setContentsMargins(12, 10, 12, 12)
        now_layout.setSpacing(6)
        now_header = QHBoxLayout()
        now_header.setContentsMargins(0, 0, 0, 0)
        now_header.setSpacing(8)
        now_label = QLabel("NOW")
        now_label.setFont(fonts["tiny"])
        now_label.setProperty("role", "subtle")
        now_header.addWidget(now_label, 0, Qt.AlignLeft)
        self.activity_workspace = QLabel("Chat workspace")
        self.activity_workspace.setObjectName("activityWorkspace")
        self.activity_workspace.setFont(fonts["tiny"])
        self.activity_workspace.setProperty("role", "muted")
        self.activity_workspace.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.activity_workspace.setWordWrap(True)
        self.activity_workspace.setMinimumWidth(0)
        self.activity_workspace.setSizePolicy(
            QSizePolicy.Ignored, QSizePolicy.Preferred
        )
        now_header.addWidget(self.activity_workspace, 1)
        now_layout.addLayout(now_header)
        self.activity_var = QLabel("Ready")
        self.activity_var.setFont(fonts["bold"])
        self.activity_var.setWordWrap(True)
        self.activity_var.setObjectName("activityNow")
        now_layout.addWidget(self.activity_var)
        for _row in getattr(self, "_status_rows", []):
            now_layout.addWidget(_row)
        layout.addWidget(now)

        # Phase 4: approval card. Same pending truth as the HUD.
        # Buttons call hud_activity approve/reject (existing paths).
        self.approval_card = QFrame()
        self.approval_card.setObjectName("approvalCard")
        self.approval_card.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred
        )
        approval_layout = QVBoxLayout(self.approval_card)
        approval_layout.setContentsMargins(12, 10, 12, 12)
        approval_layout.setSpacing(6)
        self.approval_main_title = QLabel(
            "Waiting for approval", self.approval_card
        )
        self.approval_main_title.setFont(fonts["bold"])
        self.approval_main_title.setWordWrap(True)
        approval_layout.addWidget(self.approval_main_title)
        self.approval_main_text = QLabel("", self.approval_card)
        self.approval_main_text.setFont(fonts["small"])
        self.approval_main_text.setWordWrap(True)
        approval_layout.addWidget(self.approval_main_text)
        approval_row = QHBoxLayout()
        approval_row.setContentsMargins(0, 0, 0, 0)
        approval_row.setSpacing(8)
        self.approve_main_btn = QPushButton("Approve", self.approval_card)
        self.approve_main_btn.setCursor(Qt.PointingHandCursor)
        self.approve_main_btn.clicked.connect(self._on_approve_main)
        approval_row.addWidget(self.approve_main_btn)
        self.reject_main_btn = QPushButton("Reject", self.approval_card)
        self.reject_main_btn.setCursor(Qt.PointingHandCursor)
        self.reject_main_btn.clicked.connect(self._on_reject_main)
        approval_row.addWidget(self.reject_main_btn)
        approval_row.addStretch(1)
        approval_layout.addLayout(approval_row)
        self.approval_card.setVisible(False)
        self.approval_snapshot_main = None
        layout.addWidget(self.approval_card)

        # Details-page widgets are built on the Details page itself.
        self._build_details_cards()

        voice_controls = QFrame()
        voice_controls.setObjectName("section")
        voice_controls.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        voice_layout = QVBoxLayout(voice_controls)
        voice_layout.setContentsMargins(12, 10, 12, 12)
        voice_layout.setSpacing(6)

        voice_label = QLabel("VOICE")
        voice_label.setFont(fonts["tiny"])
        voice_label.setProperty("role", "subtle")
        voice_layout.addWidget(voice_label)

        def _voice_row(text):
            row = QWidget()
            row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)
            lab = QLabel(text)
            lab.setFont(fonts["small"])
            lab.setWordWrap(True)
            lab.setMinimumWidth(0)
            # The label may shrink so the voice card fits the 220 px panel.
            lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            row_layout.addWidget(lab, 1)
            voice_layout.addWidget(row)
            return row_layout

        _r = _voice_row("Voice listening")
        self.voice_on_button = Switch()
        self.voice_on_button.setAccessibleName("Voice listening")
        self.voice_on_button.setToolTip(
            "Listen for the wake word. Text chat always keeps working."
        )
        self.voice_on_button.toggled.connect(self._voice_listening_switch_toggled)
        _r.addWidget(self.voice_on_button, 0, Qt.AlignVCenter)

        _r = _voice_row("Continuous listening")
        self.continuous_button = Switch()
        self.continuous_button.setAccessibleName("Continuous listening")
        self.continuous_button.setToolTip(
            "Keep listening for follow-up commands without the wake word."
        )
        self.continuous_button.toggled.connect(self._continuous_switch_toggled)
        _r.addWidget(self.continuous_button, 0, Qt.AlignVCenter)

        layout.addWidget(voice_controls)

        self.speaking_button = QPushButton("Stop voice")
        self.speaking_button.clicked.connect(self.stop_speaking)
        self.speaking_button.setVisible(False)
        layout.addWidget(self.speaking_button)
        # Keep content at the top and let spare height stay empty below.
        layout.addStretch(1)

        self._build_context_panel()
        self._refresh_context_tabs()

    # ------------------------------------------------------------------
    # workspace controls
    # ------------------------------------------------------------------

    def _restore_workspace_controls(self):
        workspace = self.prefs.get("workspace_mode", "Chat")
        prompt = self.prefs.get("prompt_mode", "Build")
        self._set_workspace_mode(
            workspace if workspace in WORKSPACE_MODES else "Chat",
            save=False,
        )
        self._set_prompt_mode(
            prompt if prompt in PROMPT_MODES else "Build",
            save=False,
        )
        page = self.prefs.get("workspace_page", workspace)
        if page == "Details" and hasattr(self, "pages"):
            self._open_details_page()
        if (
            self.prefs.get("nav_section") == "saarthi"
            and hasattr(self, "saarthi_page")
        ):
            self._activate_nav("saarthi", save=False)

    def _set_workspace_mode(self, mode, save=True):
        if mode == "Details":
            self._open_details_page()
            return
        mode = mode if mode in WORKSPACE_MODES else "Chat"
        self._workspace_mode = mode
        self._saarthi_return_mode = None
        if hasattr(self, "activity_workspace"):
            self.activity_workspace.setText(f"{mode} workspace")
        if hasattr(self, "pages"):
            index = 1 if mode == "Code" else 0
            was_code = self.pages.currentIndex() == 1
            self.pages.setCurrentIndex(index)
            if hasattr(self, "workspace_title"):
                self.workspace_title.setText(
                    "Code Studio" if mode == "Code" else "Chat"
                )
            for name, btn in getattr(self, "_workspace_buttons", {}).items():
                btn.setChecked(name == mode)
            # Keep the old nav section in sync for any saved-state code.
            key = "code" if mode == "Code" else "chat"
            self._nav_section = key
            self._set_nav_checked(key)
            self._apply_sidebar_for_workspace(mode)
            if mode == "Code" and not was_code:
                self._refresh_file_tree()
                if hasattr(self, "code_project_label"):
                    root = self._project_root()
                    self.code_project_label.setText(
                        f"Project: {root.name or root}"
                    )
                if hasattr(self, "sidebar_project_label"):
                    root = self._project_root()
                    self.sidebar_project_label.setText(root.name or str(root))
                if hasattr(self, "git_status_label"):
                    self._refresh_git(prefer_diff=False)
        if save:
            self.prefs.set("workspace_mode", mode)
            self.prefs.set("workspace_page", mode)
            self.prefs.set("nav_section", "code" if mode == "Code" else "chat")
            self._set_activity(f"{mode} workspace")

    def _set_prompt_mode(self, mode, save=True):
        mode = mode if mode in PROMPT_MODES else "Build"
        button = self._prompt_buttons.get(mode)
        if button is not None:
            button.setChecked(True)
        if save:
            self.prefs.set("prompt_mode", mode)
            self._set_activity(f"{mode} mode")

    def _model_selected(self, index):
        if self._populating_models or index < 0:
            return
        name = self.model_combo.itemData(index)
        if not name:
            return
        provider = normalize_provider(getattr(Settings, "LLM_PROVIDER", PROVIDER_LMSTUDIO))
        name = str(name)
        save_selected_model(self.prefs, provider, name)
        if provider == PROVIDER_FREELLMAPI:
            self.model_combo.setToolTip(
                f"{name}\nChoose a model from FreeLLMAPI, or auto."
            )
        else:
            self.model_combo.setToolTip(
                f"{name}\nChoose a model loaded in LM Studio. Cloud models are not used."
            )
        if hasattr(self, "detail_labels"):
            self.detail_labels["model"].setText(name)
        self._set_activity(f"Model: {name}")

    def _sync_model_combo(self, models, provider=None, state=None):
        provider = normalize_provider(provider or getattr(Settings, "LLM_PROVIDER", PROVIDER_LMSTUDIO))
        names = [str(name) for name in models if str(name).strip()]
        if provider == PROVIDER_FREELLMAPI:
            server_names = list(names)
            if "auto" not in names:
                names = ["auto"] + names
            cache = (provider, tuple(names), bool(server_names))
            if cache == self._model_combo_cache:
                chosen = str(
                    Settings.FREELLMAPI_MODEL or Settings.LLM_MODEL or "auto"
                ).strip()
                index = self.model_combo.findData(chosen)
                if index >= 0 and index != self.model_combo.currentIndex():
                    self.model_combo.blockSignals(True)
                    self.model_combo.setCurrentIndex(index)
                    self.model_combo.blockSignals(False)
                return
            self._model_combo_cache = cache
            self._model_names = names
            self._model_combo_provider = provider
            self._populating_models = True
            self.model_combo.blockSignals(True)
            self.model_combo.clear()
            if server_names:
                for name in names:
                    self.model_combo.addItem(f"FreeLLMAPI · {name}", name)
                chosen = str(
                    Settings.FREELLMAPI_MODEL or Settings.LLM_MODEL or "auto"
                ).strip()
                index = self.model_combo.findData(chosen)
                if index < 0 and chosen:
                    self.model_combo.insertItem(
                        0,
                        f"FreeLLMAPI · {chosen} (unavailable)",
                        chosen,
                    )
                    index = 0
                self.model_combo.setCurrentIndex(index if index >= 0 else 0)
            else:
                self.model_combo.addItem("FreeLLMAPI · not connected", "")
            self.model_combo.blockSignals(False)
            self._populating_models = False
            current_text = self.model_combo.currentText()
            self.model_combo.setToolTip(
                f"{current_text}\nChoose a model from FreeLLMAPI, or auto."
            )
            self.model_note.setText(
                "FreeLLMAPI · connected" if server_names else "FreeLLMAPI · not connected"
            )
            return
        if names == self._model_names and self._model_combo_provider == PROVIDER_LMSTUDIO:
            chosen = str(Settings.LLM_MODEL or "").strip()
            index = self.model_combo.findData(chosen)
            if index >= 0 and index != self.model_combo.currentIndex():
                self.model_combo.blockSignals(True)
                self.model_combo.setCurrentIndex(index)
                self.model_combo.blockSignals(False)
            return
        self._model_names = names
        self._model_combo_provider = PROVIDER_LMSTUDIO
        self._model_combo_cache = None
        self._populating_models = True
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for name in names:
            self.model_combo.addItem(f"Local · {name}", name)
        if not names:
            self.model_combo.addItem("Local · LM Studio offline", "")
        chosen = str(Settings.LLM_MODEL or "").strip()
        index = self.model_combo.findData(chosen)
        if index < 0 and chosen and names:
            self.model_combo.insertItem(
                0, f"Local · {chosen} (not loaded)", chosen
            )
            index = 0
        self.model_combo.setCurrentIndex(index if index >= 0 else 0)
        self.model_combo.blockSignals(False)
        self._populating_models = False
        current_text = self.model_combo.currentText()
        self.model_combo.setToolTip(
            f"{current_text}\nChoose a model loaded in LM Studio. Cloud models are not used."
        )
        self.model_note.setText(
            "LM Studio · local only" if names else "Start LM Studio"
        )

    def _apply_provider_selection(self, provider):
        """Apply a provider switch from Settings immediately."""
        provider = normalize_provider(provider)
        try:
            set_active_provider(self.prefs, provider)
        except Exception:
            return
        self._model_names = []
        self._model_combo_provider = None
        self._model_combo_cache = None
        self._sync_model_combo([], provider)
        if hasattr(self, "detail_labels"):
            self.detail_labels["model"].setText(
                str(Settings.LLM_MODEL or "Not configured")
            )
        if hasattr(self, "connection_summary"):
            self.connection_summary.setText(
                f"● {Settings.LLM_MODEL or 'Checking connection'} · "
                + ("FreeLLMAPI" if provider == PROVIDER_FREELLMAPI else "LM Studio")
            )
        if not getattr(self, "_closed", False):
            self._refresh_status()

    def _apply_freellmapi_status(self, probe):
        colors = self.colors
        state = str(probe.get("state") or "disconnected")
        models = [str(name) for name in (probe.get("models") or [])]
        connected = state == "connected"
        model = str(
            Settings.FREELLMAPI_MODEL or probe.get("selected_model") or "auto"
        ).strip() or "auto"
        label = PROVIDER_STATUS_LABELS.get(state, "Disconnected")
        if state == "connected":
            self.status_labels["ai"].setText("Connected")
            self._set_dots("ai", colors["success"])
        elif state == "connecting":
            self.status_labels["ai"].setText("Connecting…")
            self._set_dots("ai", colors["accent"])
        elif state == "auth_failed":
            self.status_labels["ai"].setText("Authentication failed")
            self._set_dots("ai", colors["error"])
        elif state == "service_unavailable":
            self.status_labels["ai"].setText("Service unavailable")
            self._set_dots("ai", colors["error"])
        elif state == "model_unavailable":
            self.status_labels["ai"].setText("Model unavailable")
            self._set_dots("ai", colors["error"])
        else:
            self.status_labels["ai"].setText("Disconnected")
            self._set_dots("ai", colors["error"])

        if connected:
            self.detail_labels["model"].setText(f"{model} (FreeLLMAPI)")
            self.detail_labels["model"].setToolTip(
                f"Model selected in FreeLLMAPI: {model}"
            )
        elif state == "model_unavailable":
            self.detail_labels["model"].setText(f"{model} (unavailable)")
            self.detail_labels["model"].setToolTip(
                str(probe.get("message") or "The selected FreeLLMAPI model is unavailable.")
            )
        else:
            self.detail_labels["model"].setText("FreeLLMAPI not connected")
            self.detail_labels["model"].setToolTip(
                str(probe.get("message") or "FreeLLMAPI is not connected.")
            )

        self._sync_model_combo(models, PROVIDER_FREELLMAPI, state=state)
        if hasattr(self, "connection_summary"):
            self.connection_summary.setText(
                f"● {model if connected else 'No model available'} · "
                + ("FreeLLMAPI" if connected else "FreeLLMAPI off")
            )
        if hasattr(self, "status_model"):
            self.status_model.setText(
                f"● {model if connected else 'FreeLLMAPI unavailable'}"
            )
            self.status_model.setStyleSheet(
                f"color:{colors['success'] if connected else colors['error']};"
            )
            self.status_provider.setText(f"FreeLLMAPI · {label.lower()}")
            self.status_provider.setProperty("role", "muted")

    def _tick_session(self):
        elapsed = max(0, int(time.monotonic() - self._session_started))
        minutes, seconds = divmod(elapsed, 60)
        hours, minutes = divmod(minutes, 60)
        text = f"{minutes:02d}:{seconds:02d}"
        if hours:
            text = f"{hours}:{minutes:02d}:{seconds:02d}"
        self.session_timer.setText(f"Local session {text}")
        if hasattr(self, "status_session"):
            self.status_session.setText(f"Local session {text}")

    def _mark_onboarding(self, key):
        if self.prefs.get(f"onboard_{key}"):
            return
        self.prefs.set(f"onboard_{key}", True)
        self._refresh_onboarding()

    def _refresh_onboarding(self):
        if not hasattr(self, "onboarding_count"):
            return
        try:
            rows = self.service.store.all()
        except Exception:
            rows = []
        done = {
            "message": bool(rows) or bool(self.prefs.get("onboard_message")),
            "voice": bool(self.prefs.get("onboard_voice")),
            "settings": bool(self.prefs.get("onboard_settings")),
            "pin": any(bool(row.get("pinned")) for row in rows)
            or bool(self.prefs.get("onboard_pin")),
        }
        labels = {
            "message": "Send a message",
            "voice": "Try voice input",
            "settings": "Open Settings",
            "pin": "Pin a task",
        }
        colors = self.colors
        for key, label in labels.items():
            mark = "✓" if done[key] else "◻"
            row = self._onboarding_rows[key]
            row.setText(f"{mark}  {label}")
            row.setStyleSheet(
                f"color:{colors['success'] if done[key] else colors['subtle']};"
            )
        self.onboarding_count.setText(f"{sum(done.values())}/4")

    # ------------------------------------------------------------------
    # conversation rendering
    # ------------------------------------------------------------------

    def _render_current(self):
        row = self.service.current()
        self.chat_view.clear()

        if row is not None:
            self.title_var.setText(str(row.get("title", "New conversation")))
            for index, message in enumerate(row.get("messages", [])):
                self._render_stored(message, index)

        self._sync_empty_state()
        self._refresh_details()
        self._refresh_run_log()
        self._sync_conversation_spine()
        # Open each conversation at its last message, not the first.
        self.chat_view.scroll_to_bottom()

    def _render_stored(self, message, index=None):
        role = message.get("role")
        text = str(message.get("text", ""))
        source = message.get("source", "text")
        stamp = format_message_time(message.get("time"))

        if role == "user":
            self.chat_view.add_user(text, source, stamp=stamp, index=index)
        elif role == "assistant":
            self.chat_view.add_assistant(
                text, stamp=stamp, index=index,
                feedback=message.get("feedback"),
            )
        elif role == "error":
            self.chat_view.add_error(text, stamp=stamp)
        elif role == "tool":
            self._render_tool_json(text)
        elif text.strip():
            self.chat_view.add_system(text)

    def _render_tool_json(self, text):
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return

        if not isinstance(data, dict):
            return

        self._show_tool_line(
            data.get("tool", "tool"),
            data.get("status", ""),
            data.get("message", ""),
        )

    def _show_user(self, text, source="text"):
        self._sync_empty_state()
        self.chat_view.add_user(
            text, source, stamp=format_message_time(time.time())
        )
        self.chat_view.scroll_to_bottom()
        # The worker stores the message just after this call.
        QTimer.singleShot(200, self._sync_conversation_spine)

    def _show_assistant(self, text):
        self._sync_empty_state()
        shown = False
        if getattr(self.chat_view, "_live_label", None) is not None:
            shown = self.chat_view.finish_live(text)
        if not shown:
            self.chat_view.add_assistant(
                text, stamp=format_message_time(time.time())
            )
        self.chat_view.scroll_to_bottom()
        self._sync_conversation_spine()

    def _show_error(self, text):
        self._sync_empty_state()
        self.chat_view.add_error(
            text, stamp=format_message_time(time.time())
        )
        self.chat_view.scroll_to_bottom()
        self._sync_conversation_spine()

    # ------------------------------------------------------------------
    # message actions
    # ------------------------------------------------------------------

    def _find_message_index(self, role, text):
        """Find a stored message for a live bubble (no index yet)."""

        messages = self.service.messages()
        wanted = str(text if text is not None else "")

        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if (
                message.get("role") == role
                and str(message.get("text", "")) == wanted
            ):
                return index

        return None

    def _copy_conversation(self):
        """Copy every message in the open conversation."""

        try:
            messages = self.service.messages()
        except Exception:
            messages = []

        text = conversation_text(messages)

        if not text:
            self._set_activity("No messages to copy yet")
            return False

        QApplication.clipboard().setText(text)
        self._set_activity("Conversation copied")
        return True

    def _message_action(self, action, index, message):
        if getattr(self, "busy", False):
            self._set_activity("Please wait for the current answer")
            return

        if index is None:
            index = self._find_message_index(
                message.get("role"), message.get("text")
            )

        if index is None:
            return

        if action == "edit":
            self._edit_message(index)
        elif action == "regenerate":
            self._regenerate_message(index)
        elif action == "delete":
            self._delete_message(index)
        elif action in ("feedback_up", "feedback_down"):
            return self._message_feedback(index, message.get("value"))

        return False

    def _edit_message(self, index):
        messages = self.service.messages()

        if not (0 <= index < len(messages)):
            return

        message = messages[index]

        if message.get("role") != "user":
            return

        text, accepted = QInputDialog.getText(
            self,
            "Edit message",
            "Change your message, then send it again:",
            text=str(message.get("text", "")),
        )

        if not accepted:
            return

        cleaned = " ".join(str(text or "").split())

        if not cleaned:
            return

        source = str(message.get("source") or "text")

        if source not in ("text", "voice"):
            source = "text"

        if not self.service.truncate_messages(index):
            return

        self._render_current()
        self._start_message(cleaned, source)

    def _regenerate_message(self, index):
        regenerate = getattr(self.service, "regenerate", None)

        if not callable(regenerate):
            return

        status, text, source = regenerate(index)

        if status == "action":
            self._show_error(
                "This reply ran a real action. Regenerate will not run it "
                "again. Send the same command to repeat it."
            )
            return

        if status != "ok":
            return

        self._render_current()
        self._start_message(text, source)

    def _delete_message(self, index):
        if self.service.delete_message(index):
            self._render_current()

    def _message_feedback(self, index, value):
        messages = self.service.messages()

        if not (0 <= index < len(messages)):
            return False

        if value not in ("up", "down"):
            value = None

        if messages[index].get("feedback") == value:
            return False

        return self.service.set_feedback(index, value)

    def _show_tool_line(self, tool, status, message):
        self.chat_view.add_tool(tool, status, message)
        QTimer.singleShot(0, self._sync_conversation_spine)

    def _jump_to_spine_point(self, index):
        """Connect a dotted-line click to the real chat message."""
        try:
            index = int(index)
        except Exception:
            return False
        spine = getattr(self, "conversation_spine", None)
        if spine is not None:
            spine.set_active(index)
        self.chat_view.setVisible(True)
        ok = self.chat_view.scroll_to_message(index)
        if ok:
            # Scroll settles in steps; keep the ring on this block.
            # The spine check makes the delayed call safe after close.
            def mark_active():
                try:
                    if spine is not None:
                        spine.set_active(index)
                except RuntimeError:
                    pass
            QTimer.singleShot(120, mark_active)
        return ok

    def _sync_conversation_spine(self):
        """Show the real messages of the current conversation."""
        spine = getattr(self, "conversation_spine", None)
        if spine is None:
            return
        spine.set_colors(self.colors)
        try:
            messages = self.service.messages()
        except Exception:
            messages = []
        spine.set_messages(messages)
        # Active block follows the message at the top of the chat.
        # A new reply puts the last block in the ring.
        self._sync_spine_active()

    def _sync_spine_active(self):
        spine = getattr(self, "conversation_spine", None)
        if spine is None:
            return
        try:
            count = spine.message_count()
            active = count - 1 if count else -1
            if count:
                bar = self.chat_view.verticalScrollBar()
                if bar.maximum() > 0:
                    ratio = bar.value() / float(bar.maximum())
                    active = int(round(ratio * (count - 1)))
            spine.set_active(active)
        except Exception:
            pass

    def _sync_empty_state(self):
        try:
            messages = self.service.messages()
        except Exception:
            messages = []

        if messages:
            self.welcome.setVisible(False)
            self.chat_view.setVisible(True)
        else:
            self.chat_view.setVisible(False)
            self.welcome.setVisible(True)
            self.hero.setText(greeting() + ".")

    # ------------------------------------------------------------------
    # history
    # ------------------------------------------------------------------

    def _refresh_history(self):
        query = self.search.text()
        rows = self.service.store.search(query)

        self._history_rows = rows
        self._history_ids = [row["id"] for row in rows]

        self.history.blockSignals(True)
        self.history.clear()
        self._loading_history = True

        for row in rows:
            pinned = bool(row.get("pinned"))
            prefix = "★  " if pinned else "   "
            item = QListWidgetItem(
                prefix + str(row.get("title", "Conversation"))
            )
            item.setData(Qt.UserRole, row["id"])

            messages = [
                message for message in row.get("messages", [])
                if message.get("role") in ("user", "assistant", "error")
            ]
            count = len(messages)
            stamp = time.strftime(
                "%d %b %H:%M",
                time.localtime(float(row.get("updated", 0) or 0)),
            )
            title_text = str(row.get("title", "Conversation"))
            item.setToolTip(
                f"{title_text}\n{count} message{'s' if count != 1 else ''} · {stamp}"
            )
            self.history.addItem(item)

        self._loading_history = False
        self.history.blockSignals(False)
        self.history.setVisible(bool(rows))
        self.no_history.setVisible(not rows)

        row = self.service.current()
        if row is not None:
            self.title_var.setText(str(row.get("title", "New conversation")))

        try:
            position = self._history_ids.index(self.service.current_id)
            self.history.setCurrentRow(position)
        except ValueError:
            pass

    def _selected_history_id(self):
        item = self.history.currentItem()
        if item is None:
            return None
        return item.data(Qt.UserRole)

    def _history_selected(self, current, previous):
        if self._loading_history:
            return

        if self.busy:
            self._set_activity("Please wait for the current answer")
            self._refresh_history()
            return

        conversation_id = self._selected_history_id()

        if conversation_id is None or conversation_id == self.service.current_id:
            return

        self.service.switch(conversation_id)
        self._plan_state = {}
        self._render_current()
        self._refresh_history()
        self._set_activity("Conversation loaded")

    def _target_history_id(self):
        return self._selected_history_id() or self.service.current_id

    def _open_history_menu(self, position):
        item = self.history.itemAt(position)

        if item is not None:
            self.history.blockSignals(True)
            self.history.setCurrentItem(item)
            self.history.blockSignals(False)

        conversation_id = self._target_history_id()
        row = self.service.store.get(conversation_id)
        pinned = bool(row.get("pinned")) if row else False

        menu = QMenu(self)
        menu.addAction(
            "Unpin from top" if pinned else "Pin to top",
            self.toggle_pin_conversation,
        )
        menu.addSeparator()
        menu.addAction("Rename", self.rename_conversation)
        menu.addAction("Close conversation", self.close_conversation_view)
        menu.addAction("Delete", self.delete_conversation)
        menu.addAction("Clear", self.clear_conversation)
        menu.exec(self.history.mapToGlobal(position))

    def close_conversation_view(self):
        """Stop showing this conversation. Its data is kept."""
        conversation_id = self._target_history_id()
        if conversation_id is None:
            return
        rows = self.service.store.all()
        if len(rows) <= 1:
            self._set_activity("Keep the only conversation open")
            return
        if conversation_id == self.service.current_id:
            other = next(r for r in rows if r["id"] != conversation_id)
            self.service.switch(other["id"])
        self._render_current()
        self._refresh_history()
        self._set_activity("Conversation closed")

    def toggle_pin_conversation(self):
        conversation_id = self._target_history_id()
        row = self.service.store.get(conversation_id)

        if row is None:
            return

        pinned = not bool(row.get("pinned"))
        self.service.set_pinned(conversation_id, pinned)
        if pinned:
            self._mark_onboarding("pin")
        self._refresh_history()
        self._set_activity(
            "Conversation pinned to top"
            if pinned
            else "Conversation unpinned"
        )

    def new_conversation(self, _event=None):
        if self.busy:
            self._set_activity("Please wait for the current answer")
            return

        self.service.new_conversation()
        self._plan_state = {}
        self._render_current()
        self._refresh_history()
        self._set_activity("Ready")
        self.input.setFocus()

    def rename_conversation(self):
        row = self.service.store.get(self._target_history_id())
        if row is None:
            return

        title, accepted = QInputDialog.getText(
            self,
            "Rename conversation",
            "New name:",
            text=str(row.get("title", "")),
        )

        if not accepted or not title.strip():
            return

        self.service.rename(row["id"], title)
        self._refresh_history()

    def delete_conversation(self):
        conversation_id = self._target_history_id()
        if conversation_id is None:
            return

        row = self.service.store.get(conversation_id)
        if row is None:
            return

        answer = QMessageBox.question(
            self,
            "Delete conversation",
            f"Delete “{row.get('title')}”?\nThis cannot be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if answer != QMessageBox.Yes:
            return

        if self.busy:
            self.service.cancel()
            self._end_busy()

        self.service.delete(conversation_id)
        self._plan_state = {}
        self._render_current()
        self._refresh_history()

    def clear_conversation(self):
        if self.busy:
            self._set_activity("Please wait for the current answer")
            return

        conversation_id = self._target_history_id()
        row = self.service.store.get(conversation_id)

        if row is None:
            return

        answer = QMessageBox.question(
            self,
            "Clear conversation",
            f"Clear “{row.get('title')}”?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if answer != QMessageBox.Yes:
            return

        self.service.clear(conversation_id)

        if conversation_id == self.service.current_id:
            self._plan_state = {}
            self._render_current()

        self._refresh_history()
        self._set_activity("Conversation cleared")

    # ------------------------------------------------------------------
    # input and sending
    # ------------------------------------------------------------------

    def _input_text(self):
        return self.input.toPlainText().strip()

    def _sync_send_state(self):
        ready = any(
            a.get("block") for a in getattr(self, "_pending_attachments", [])
        )
        self.send_button.setEnabled(
            (bool(self._input_text()) or ready) and not self.busy
        )

    def _use_suggestion(self, prompt):
        if self.busy:
            return

        self.input.setPlainText(prompt)
        self.send_text()

    def send_text(self):
        text = self._input_text()
        block, error = self._attachment_block()

        if error:
            self._set_activity(error)
            return

        if not text and not block:
            return

        outgoing = (block + "\n\n" + text).strip() if block else text

        if self.busy:
            self._message_queue.append(outgoing)
            self.input.clear()
            self._pending_attachments = []
            self._refresh_attachment_chips()
            self._refresh_queue_ui()
            self._set_activity("Message queued")
            return

        self._mark_onboarding("message")
        self.input.clear()
        self._pending_attachments = []
        self._refresh_attachment_chips()
        self._start_message(outgoing, "text")

    def _start_message(self, text, source, display_text=None):
        self._mark_onboarding("message")
        self._show_user(
            str(display_text) if display_text is not None else str(text),
            source,
        )
        # A clear development request goes to the Saarthi page as a draft.
        # It is never submitted here and normal chat messages are untouched.
        page = getattr(self, "saarthi_page", None)
        if (
            page is not None
            and getattr(self.service, "saarthi", None) is not None
            and not str(text).startswith("[Code Studio]")
        ):
            try:
                guidance = page.chat_guidance(str(text))
            except Exception:
                guidance = None
            if guidance is not None:
                self._saarthi_chat_message(guidance)
                if source == "voice":
                    # Voice gets the same guidance, spoken briefly. A voice
                    # question never approves, rejects or submits anything.
                    self._speak_saarthi_text(guidance)
                self._set_activity("Saarthi status")
                return
        self._begin_busy("Thinking")
        self.tool_mark = self.service.audit_mark()

        threading.Thread(
            target=self._send_worker,
            args=(str(text), source),
            daemon=True,
        ).start()

    def _send_worker(self, text, source):
        self._stream_source = source
        try:
            self.service.send(text, source=source)
        except Exception as error:
            self.events.put({
                "type": "reply",
                "role": "error",
                "text": f"I could not finish that request. {error}",
                "source": source,
            })

    def _begin_busy(self, activity):
        self.busy = True
        self._run_started = time.monotonic()
        self.activity = activity
        self.voice_loop.pause()
        self._set_activity(activity)
        self._set_header("Working…")
        self._set_dots("assistant", self.colors["accent"])
        self.thinking.setText("● Thinking")
        self.thinking.setVisible(True)
        self.send_button.hide()
        self.stop_button.show()
        self.mic_button.setEnabled(False)
        self.input.setEnabled(False)
        self.stop_voice_button.setVisible(False)
        self._sync_send_state()

    def _end_busy(self):
        # A live bubble must never outlive the busy state. On a normal
        # reply it was already turned into the final bubble; on stop
        # or error this drops the partial text at once.
        try:
            if getattr(self.chat_view, "_live_label", None) is not None:
                self.chat_view.clear_live()
        except Exception:
            pass
        if self._message_queue:
            text = self._message_queue.pop(0)
            self._refresh_queue_ui()
            self._start_message(text, "text")
            return

        self.busy = False
        self._set_header("Ready")
        self.stop_button.hide()
        self.send_button.show()
        self.mic_button.setEnabled(True)
        self.thinking.setVisible(False)
        self.input.setEnabled(True)
        self._set_activity("Ready")
        self._set_dots("assistant", self.colors["success"])
        self.input.setFocus()
        self._sync_send_state()

    # ------------------------------------------------------------------
    # voice
    # ------------------------------------------------------------------

    def toggle_recording(self):
        if self.busy:
            self._set_activity("Please wait for the current answer")
            return

        if self._voice_listening:
            self.stop_current()
            return

        if self.voice.recording:
            # Second click: finish here and send the words. The old
            # behaviour cancelled the recording, which lost the message.
            self.send_voice()
            return

        self.send_voice_button.setVisible(False)

        if self.voice.speaking:
            self.voice.stop_speaking()

        # Stop the always-on listener before the Speak button opens its own
        # stream. This keeps one microphone stream active at a time.
        self.voice_loop.pause(wait=True)
        self._voice_listening = False

        if self.voice.start_recording():
            self._set_recording_ui(True)
        else:
            self.voice_loop.after_reply()

    def send_voice(self):
        """Send the spoken message now, without waiting for silence."""

        sent = False

        if self.voice.recording:
            sent = self.voice.send_recording()
        elif self._voice_listening:
            sent = self.voice_loop.finish_recording()

        if sent:
            self.send_voice_button.setEnabled(False)
            self._set_activity("Finishing voice message…")
            self._set_header("Processing…")
        else:
            self._set_activity("No voice message to send")

    def _set_voice_listening_ui(self, on):
        self._voice_listening = bool(on)

        if on:
            self.recording_bar.setVisible(True)
            self.mic_button.setText("Stop")
            self.send_voice_button.setVisible(True)
            self.send_voice_button.setEnabled(True)
        else:
            self.recording_bar.setVisible(False)
            self.mic_button.setText("Speak")
            self.send_voice_button.setVisible(False)

    def _set_recording_ui(self, on):
        colors = self.colors

        if on:
            self._voice_listening = False
            self.recording_bar.setVisible(True)
            self.mic_button.setText("Stop")
            self.send_voice_button.setVisible(True)
            self.send_voice_button.setEnabled(True)
            self._set_activity("Listening")
            self._set_header("Listening…")
            self._set_dots("microphone", colors["accent"])
        else:
            self.recording_bar.setVisible(False)
            self.mic_button.setText("Speak")
            self.send_voice_button.setVisible(False)
            self._set_activity("Ready" if not self.busy else "Working")
            self._set_header("Ready" if not self.busy else "Working…")
            self._set_dots(
                "microphone",
                colors["success"] if self._mic_ready() else colors["muted"],
            )

    def _refresh_details(self):
        if not hasattr(self, "detail_labels"):
            return

        mode = VOICE_MODES.get(
            self.prefs.get("voice_mode", "text_voice"), "Text + voice"
        )
        self.detail_labels["voice_mode"].setText(mode)

        try:
            count = sum(
                1
                for message in self.service.messages()
                if message.get("role") in ("user", "assistant", "error")
            )
        except Exception:
            count = 0

        self.detail_labels["messages"].setText(str(count))

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _refresh_run_log(self):
        if not hasattr(self, "run_files"):
            return
        self._clear_layout(self.run_files)
        self._clear_layout(self.run_checks)
        row = self.service.current()
        messages = row.get("messages", []) if row else []
        records = []
        for message in messages:
            if message.get("role") != "tool":
                continue
            try:
                record = json.loads(message.get("text", ""))
            except (ValueError, TypeError):
                continue
            if isinstance(record, dict):
                records.append(record)
        records = records[-12:]
        files = []
        checks = []
        for record in records:
            tool = str(record.get("tool", ""))
            status = str(record.get("status", ""))
            message = str(record.get("message", ""))
            for path in FILE_PATTERN.findall(message):
                path = path.strip(" .,:;()[]'\"")
                if path and path not in files:
                    files.append(path)
            if any(word in tool.lower() for word in CHECK_HINTS):
                checks.append((tool, status, message))
        self.run_summary.setText(
            f"{len(records)} actions · {len(files)} files · {len(checks)} checks"
            if records else "No actions"
        )
        for path in files[-4:]:
            badge = QPushButton(path)
            badge.setObjectName("fileBadge")
            badge.setCursor(Qt.PointingHandCursor)
            badge.setToolTip(f"Open {path}")
            badge.clicked.connect(
                lambda _checked=False, value=path: self._open_run_file(value)
            )
            self.run_files.addWidget(badge)
        for tool, status, message in checks[-3:]:
            icon = "✓" if status == "ok" else "✕"
            color = self.colors["success"] if status == "ok" else self.colors["error"]
            label = QLabel(f"{icon}  {tool_label(tool)}")
            label.setFont(self.fonts["tiny"])
            label.setStyleSheet(f"color:{color};")
            label.setToolTip(message)
            self.run_checks.addWidget(label)

    def _open_run_file(self, path):
        target = Path(path)
        if not target.is_absolute():
            target = PROJECT_ROOT / target
        if target.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
            self._set_activity(f"Opened {path}")
        else:
            QApplication.clipboard().setText(str(path))
            self._set_activity("Path copied. The file was not found.")

    def _on_approve_main(self):
        from app.ui.hud_activity import approve, approve_critical

        snap = getattr(self, "approval_snapshot_main", None) or {}
        try:
            if snap.get("kind") in ("workflow", "modification") and snap.get("critical"):
                ok, msg = approve_critical(self.service)
            else:
                ok, msg = approve(self.service)
        except Exception as error:
            ok, msg = False, f"I could not approve that. {error}"
        if not ok:
            self._set_activity(msg)
        self._refresh_approval_main()

    def _on_reject_main(self):
        from app.ui.hud_activity import reject

        try:
            ok, msg = reject(self.service)
        except Exception as error:
            ok, msg = False, f"I could not reject that. {error}"
        if not ok:
            self._set_activity(msg)
        self._refresh_approval_main()

    def _refresh_approval_main(self):
        from app.ui.hud_activity import approval_snapshot

        try:
            snap = approval_snapshot(
                getattr(self.service, "assistant", None)
            )
        except Exception:
            snap = None
        self.approval_snapshot_main = snap
        card = getattr(self, "approval_card", None)
        if card is None:
            return
        if snap is None:
            card.setVisible(False)
            return
        lines = []
        if snap.get("what"):
            lines.append(str(snap["what"]))
        if snap.get("why"):
            lines.append(f"Why: {snap['why']}")
        if snap.get("target"):
            lines.append(f"Target: {snap['target']}")
        if snap.get("impact"):
            lines.append(f"Impact: {snap['impact']}")
        self.approval_main_text.setText("\n".join(lines))
        # Critical and stale proposals need honest button words.
        try:
            if snap.get("stale"):
                self.approve_main_btn.setText("Stale")
                self.approve_main_btn.setEnabled(False)
            elif snap.get("critical"):
                self.approve_main_btn.setText("Approve (confirm)")
                self.approve_main_btn.setEnabled(True)
            else:
                self.approve_main_btn.setText("Approve")
                self.approve_main_btn.setEnabled(True)
        except Exception:
            pass
        card.setVisible(True)
        # NOW line mirrors the waiting truth while pending.
        try:
            self._set_activity("Waiting for approval")
        except Exception:
            pass

    def _set_activity(self, text):
        self.activity = text
        self.activity_var.setText(text)

        if hasattr(self, "status_task"):
            self.status_task.setText(text)

    def _set_header(self, text, ok=True):
        self.header_status.setText(text)
        self.status_dot.setStyleSheet(
            f"color:{self.colors['success'] if ok else self.colors['error']};"
        )

    def _set_dots(self, key, color):
        dot = self.status_dots.get(key)
        if dot is not None:
            dot.setStyleSheet(f"color:{color};")

    def _mic_ready(self):
        return bool(self._status.get("microphone"))

    def stop_current(self):
        if self.voice.recording:
            self.voice.stop_recording()
            self.voice_loop.after_reply()
            return

        if self._voice_listening:
            self._voice_generation += 1
            self._set_voice_listening_ui(False)
            self._set_activity("Listening stopped")

            if self._continuous_active:
                self._set_continuous(False, announce=False)
            elif self.voice_loop.running:
                self.voice_loop.set_mode("wake")

            self.voice_loop.pause()
            self.voice_loop.after_reply()
            return

        if self.voice.speaking:
            if getattr(self.voice, "stream_active", lambda: False)():
                self.voice.stream_cancel()
            else:
                self.voice.stop_speaking()
            self._stream_fed = None
            self._set_activity("Voice stopped")
            return

        if self._continuous_active:
            self._set_continuous(False)
            self._set_activity("Continuous conversation ended")
            return

        if self.busy:
            self.service.cancel()
            self._set_activity("Stopping")
            self._end_busy()
            self.voice_loop.after_reply()

    def stop_speaking(self):
        try:
            stopped = self.voice.interrupt_speech()
        except Exception:
            stopped = self.voice.stop_speaking()
        if stopped:
            self._set_activity("Voice stopped")
            self._set_speaking_ui(False)

    def _voice_switch_toggled(self, on):
        self.prefs.set("voice_mode", "text_voice" if on else "text")
        self._update_voice_toggle()

    def toggle_voice_output(self):
        self.prefs.set(
            "voice_mode",
            "text" if self.prefs.allows_voice_output() else "text_voice",
        )
        self._update_voice_toggle()

    def _update_voice_toggle(self):
        if hasattr(self, "voice_toggle"):
            self.voice_toggle.setChecked(bool(self.prefs.allows_voice_output()))
        if hasattr(self, "activity_toggle"):
            shown = bool(
                getattr(
                    self,
                    "_right_panel_visible",
                    self.prefs.get("right_panel", True),
                )
            )
            self.activity_toggle.blockSignals(True)
            self.activity_toggle.setChecked(shown)
            self.activity_toggle.blockSignals(False)

        self._refresh_details()

    def _can_listen(self):
        return not (
            self.busy
            or self.voice.recording
            or self.voice.speaking
            or self._voice_listening
        )

    def _start_wake(self):
        self._continuous_active = False
        self._voice_state = "loading"
        started = self.voice_loop.start("wake")

        if not started:
            self.voice_loop.set_mode("wake")

        self.prefs.set("wake_word", True)
        self._update_voice_controls()
        self._set_activity("Starting voice…")
        self._set_header("Starting voice…")

        return started

    def _stop_wake(self):
        self._continuous_active = False
        self._voice_generation += 1
        self.voice_loop.stop(wait=False)
        self.prefs.set("wake_word", False)
        self._voice_state = "stopped"
        self._set_voice_listening_ui(False)
        self._update_voice_controls()
        self._set_activity("Voice off")
        self._set_header("Ready")

    def toggle_wake(self):
        if self.voice_loop.running:
            self._stop_wake()
        else:
            self._start_wake()

    def toggle_voice_listening(self):
        if self.voice_loop.running:
            self._stop_wake()
        else:
            self._start_wake()

    def _continuous_switch_toggled(self, on):
        if bool(on) == bool(self._continuous_active):
            return
        self.toggle_continuous()

    def _voice_listening_switch_toggled(self, on):
        if bool(on) == bool(self.voice_loop.running):
            return
        if on:
            self._start_wake()
        else:
            self._stop_wake()

    def _activity_switch_toggled(self, on):
        current = bool(
            getattr(self, "_right_panel_visible", self.activity_panel.isVisible())
        )
        if bool(on) == current:
            return
        self.toggle_right_panel()

    def toggle_continuous(self):
        if self.busy:
            self._set_activity("Please wait for the current answer")
            self._update_voice_controls()
            return

        if self._continuous_active:
            self._set_continuous(False)
            self._set_activity("Continuous conversation ended")
            return

        if self.voice.speaking:
            self.voice.stop_speaking()

        self._continuous_active = True

        if self.voice_loop.running:
            self.voice_loop.set_mode("continuous")
        else:
            self._voice_state = "loading"
            self.voice_loop.start("continuous")

        self._update_voice_controls()
        self._set_activity("Starting continuous conversation…")
        self._set_header("Starting voice…")

    def _set_continuous(self, on, announce=True):
        self._continuous_active = bool(on)

        if not self._continuous_active:
            self._voice_generation += 1

        if self._continuous_active:
            if self.voice_loop.running:
                self.voice_loop.set_mode("continuous")
            else:
                self._voice_state = "loading"
                self.voice_loop.start("continuous")
        else:
            if self.voice_loop.running:
                if self.prefs.get("wake_word"):
                    self.voice_loop.set_mode("wake")
                else:
                    self.voice_loop.stop(wait=False)
                    self._voice_state = "stopped"
                    self._set_voice_listening_ui(False)

        self._update_voice_controls()

        if announce:
            self._set_activity(
                "Continuous conversation active"
                if self._continuous_active
                else "Continuous conversation ended"
            )

    def _update_voice_controls(self):
        running = bool(self.voice_loop.running)

        for _name, _value in (
            ("voice_on_button", running),
            ("continuous_button", bool(self._continuous_active)),
            ("continuous_quick", bool(self._continuous_active)),
        ):
            _switch = getattr(self, _name, None)
            if _switch is not None:
                _switch.blockSignals(True)
                _switch.setChecked(_value)
                _switch.blockSignals(False)

        if hasattr(self, "status_labels"):
            if self._voice_state == "unavailable":
                label = "Unavailable"
                color = self.colors["error"]
            elif self._voice_state == "loading":
                label = "Starting"
                color = self.colors["accent"]
            elif self._voice_state == "stopped":
                label = "Off"
                color = self.colors["muted"]
            elif self._voice_state == "recovering":
                label = "Recovering"
                color = self.colors["error"]
            elif self._voice_state == "listening":
                label = "Listening"
                color = self.colors["accent"]
            elif self._voice_state == "processing":
                label = "Processing"
                color = self.colors["accent"]
            elif self._continuous_active:
                label = "Continuous"
                color = self.colors["accent"]
            elif running:
                starting = self._voice_state in ("stopped", "loading")
                label = "Starting" if starting else "Wake word"
                color = self.colors["accent"] if starting else self.colors["success"]
            elif not self._status or self._voice_ready():
                label = "Off"
                color = self.colors["muted"]
            else:
                label = "Unavailable"
                color = self.colors["muted"]

            self.status_labels["voice"].setText(label)
            self._set_dots("voice", color)

            if hasattr(self, "status_voice"):
                self.status_voice.setText(f"Voice: {label}")

    def _escape(self):
        if self.voice.recording:
            self.voice.stop_recording()
            self.voice_loop.after_reply()
        elif self._voice_listening:
            self.stop_current()
        elif self.voice.speaking:
            self.voice.stop_speaking()
        elif self.busy:
            self.stop_current()
        elif self._continuous_active:
            self._set_continuous(False)

    # ------------------------------------------------------------------
    # events and status
    # ------------------------------------------------------------------

    def _poll(self):
        if self._closed:
            return

        # Drain critical events first (higher priority).
        if hasattr(self, "critical_events"):
            while True:
                try:
                    event = self.critical_events.get_nowait()
                except queue.Empty:
                    break
                self._handle_event(event)
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            self._handle_event(event)

        if getattr(self, "hud", None) is not None:
            try:
                self.hud._poll_tick()
            except Exception:
                pass

        try:
            self._refresh_approval_main()
        except Exception:
            pass

        if self.busy:
            self.tool_mark = self._collect_tools(self.tool_mark)
            if hasattr(self, "context_task_detail"):
                # Task facts only. The full tabs (including git status)
                # refresh on tab selection and rail activation, not on
                # every poll while work is running.
                self._refresh_task_tab()
            live = str(getattr(self.service, "activity", "") or "")
            if live and live != self.activity_var.text():
                self.activity_var.setText(live)

        if self.busy and self.prefs.get("animations", True):
            self._think_step = (self._think_step + 1) % 4
            self.thinking.setText(
                "● Thinking" + "." * self._think_step
            )

        if (
            (self.voice.recording or self._voice_listening)
            and self.prefs.get("animations", True)
        ):
            self._mic_pulse = not self._mic_pulse
            color = (
                self.colors.get("on_accent", self.colors["text"])
                if self._mic_pulse
                else self.colors["error"]
            )
            self.recording_dot.setStyleSheet(
                f"color:{color}; font-size:{design_tokens.FONT_TITLE_PX}px;"
            )

    def _handle_event(self, event):
        if self._is_duplicate_event(event):
            return
        if self._is_duplicate_turn_event(event):
            return
        if getattr(self, "hud", None) is not None:
            try:
                self.hud.on_main_event(event)
            except Exception:
                pass

        kind = event.get("type")

        if isinstance(kind, str) and kind.startswith("saarthi_"):
            self._handle_saarthi_event(event)
            return

        if kind == "plan_update":
            plan = event.get("plan")
            self._plan_state = plan if isinstance(plan, dict) else {}
            self._refresh_task_tab()
            return

        if kind == "attachment_ready":
            name = str(event.get("item_name", "") or "")
            block = str(event.get("block", "") or "")
            error = str(event.get("error", "") or "")
            for item in getattr(self, "_pending_attachments", []):
                if item.get("name") == name:
                    item["pending"] = False
                    if error:
                        item["error"] = error
                        item["block"] = ""
                    else:
                        item["block"] = block
                    break
            self._refresh_attachment_chips()
            self._set_activity(error or self._attachment_activity_text())
            self._sync_send_state()
            hud = getattr(self, "hud", None)
            if hud is not None:
                try:
                    hud._on_main_attachment_ready(name, block, error)
                except Exception:
                    pass
            return

        if kind == "stream_chunk":
            text = str(event.get("text", "") or "")
            if text:
                self.chat_view.update_live(text)
                self._set_activity("Generating")
                self.thinking.setText("● Generating")
                self.chat_view.scroll_to_bottom()
                # Live speech: the first chunk opens one session on
                # the shared agent. Later chunks only feed it, so a
                # sentence is spoken as soon as it is whole, while
                # the rest of the reply is still arriving.
                source = getattr(self, "_stream_source", "text")
                if self.prefs.speaks(source) and not self.voice.speaking \
                        and not getattr(self.voice, "stream_active", lambda: False)():
                    try:
                        if self.voice.stream_begin(
                            self.service.language()
                        ):
                            self._stream_fed = 0
                    except Exception:
                        pass
                if getattr(self, "_stream_fed", None) is not None:
                    try:
                        self.voice.stream_feed(text[self._stream_fed:])
                        self._stream_fed = len(text)
                        self.voice.sync_stream_state()
                    except Exception:
                        self._stream_fed = None
        elif kind == "stream_stopped":
            self._stream_fed = None
            try:
                self.voice.stream_cancel()
            except Exception:
                pass
            self.chat_view.clear_live()
            self._set_activity("Stopping")
            if self.busy:
                self.service.cancel()
                self._end_busy()
        elif kind == "reply":
            self._on_reply(event)
        elif kind == "stopped":
            self._stream_fed = None
            try:
                self.voice.stream_cancel()
            except Exception:
                pass
            self.chat_view.clear_live()
            self._set_activity("Stopped")
            self._end_busy()
        elif kind == "speech":
            self._on_speech(event)
        elif kind == "voice_error":
            category = str(event.get("category", "") or "")
            message = event.get("message", "Voice failed.")
            if category in (
                "no_speech", "empty_audio", "empty_transcription",
                "cancelled",
            ):
                # Silence and empty words are normal, not errors. Show a
                # short status line and keep the chat clean.
                if category == "cancelled":
                    self._set_activity("Recording cancelled")
                    self._set_header("Ready")
                else:
                    self._set_activity(message)
                    self._set_header("No speech detected")
            else:
                self._show_error(message)
            self._end_busy()
            self._set_recording_ui(False)
            self._update_voice_controls()
            self._resume_voice_loop()
        elif kind == "speech_detected":
            if self.voice.recording or self._voice_listening:
                self._set_activity("Speech detected")
                self._set_header("Listening…")
        elif kind == "speech_duplicate":
            self._set_activity("Same words heard again — ignored")
            self._resume_voice_loop()
        elif kind == "voice_state":
            self._on_voice_state(event)
        elif kind == "voice_command":
            self._on_voice_command(event)
        elif kind == "voice_transcription":
            if int(event.get("generation", -1)) == self._voice_generation:
                self._on_speech(event)
        elif kind == "voice_timeout":
            self._set_voice_listening_ui(False)
            self._set_activity("I did not hear anything. Still listening.")
            self._set_header("No speech detected")
        elif kind == "voice_transcription_empty":
            self._set_activity("I did not catch any words")
            self._set_header("No speech detected")
            self._set_voice_listening_ui(False)
            self._resume_voice_loop()
        elif kind == "voice_transcription_error":
            self._show_error(event.get("message", "Voice failed."))
            self._set_voice_listening_ui(False)
            self._resume_voice_loop()
        elif kind == "voice_recovering":
            self._set_activity(event.get("message", "Recovering microphone"))
            self._set_header("Recovering microphone…", ok=False)
            self._set_dots("voice", self.colors["error"])
        elif kind == "conversation_timeout":
            self._continuous_active = False
            self._update_voice_controls()
            self._set_activity("Continuous conversation ended")

            if not self.prefs.get("wake_word"):
                self.voice_loop.stop(wait=False)
                self._voice_state = "stopped"
                self._set_voice_listening_ui(False)
                self._update_voice_controls()
        elif kind == "recording":
            self._set_recording_ui(bool(event.get("on")))
        elif kind == "recording_cancelled":
            self._set_activity("Recording cancelled")
            self._set_recording_ui(False)
            self._resume_voice_loop()
        elif kind == "speaking":
            on = bool(event.get("on"))
            try:
                self.voice.sync_stream_state()
            except Exception:
                pass
            self._set_speaking_ui(on)

            if not on:
                self._stream_fed = None
                self._resume_voice_loop()
        elif kind == "speech_state":
            state = str(event.get("state", "") or "")
            labels = {
                "waiting": "Waiting for response",
                "preparing": "Preparing speech",
                "speaking": "Speaking",
                "interrupted": "Interrupted",
                "completed": "Completed",
                "error": "Speech error",
            }
            if state in labels:
                self._set_activity(labels[state])
                if hasattr(self, "status_labels"):
                    self.status_labels["voice"].setText(labels[state])
        elif kind == "activity":
            self.activity_var.setText(event.get("text", "Ready"))
        elif kind == "wake":
            self._set_activity("Wake word heard")
            self._set_header("Listening…")
            self._set_dots("voice", self.colors["accent"])
        elif kind == "wake_error":
            self.prefs.set("wake_word", False)
            self._set_activity("Wake word unavailable")
            self._update_voice_controls()
            self._show_error(event.get("message", "Wake word failed."))
        elif kind == "status":
            self._apply_status(event.get("data", {}))

    def _on_voice_state(self, event):
        state = str(event.get("state", ""))
        mode = str(event.get("mode", self.voice_loop.mode))
        text = str(event.get("text", ""))

        self._voice_state = state

        if state == "unavailable":
            self._continuous_active = False
            self._voice_listening = False
            self.prefs.set("wake_word", False)
            self._set_voice_listening_ui(False)
            self._update_voice_controls()
            self._set_activity(text or "Microphone unavailable")
            self._set_header("Voice unavailable", ok=False)
            self._set_dots("voice", self.colors["error"])
            return

        self._update_voice_controls()

        if state == "loading":
            self._set_voice_listening_ui(False)

            if not self.busy:
                self._set_activity("Starting voice…")
                self._set_header("Starting voice…")
                self._set_dots("voice", self.colors["accent"])

        elif state == "waiting":
            self._set_voice_listening_ui(False)

            if not self.busy and not self.voice.speaking:
                self._set_activity(
                    "Continuous conversation active"
                    if self._continuous_active
                    else "Waiting for “Hey Jarvis”"
                )
                self._set_header("Voice ready")
                self._set_dots("voice", self.colors["success"])

        elif state == "wake":
            self._set_activity("Wake word heard")
            self._set_header("Listening…")
            self._set_dots("voice", self.colors["accent"])

        elif state == "listening":
            if self.busy or self.voice.speaking:
                return

            self._set_voice_listening_ui(True)
            self._set_activity(
                "Listening · continuous" if mode == "continuous" else "Listening"
            )
            self._set_header("Listening…")
            self._set_dots("voice", self.colors["accent"])

        elif state == "processing":
            self._set_voice_listening_ui(False)

            if not self.busy:
                self._set_activity("Processing speech")
                self._set_header("Processing…")
                self._set_dots("voice", self.colors["accent"])

        elif state == "recovering":
            self._set_voice_listening_ui(False)
            self._set_activity("Recovering microphone")
            self._set_header("Recovering microphone…", ok=False)
            self._set_dots("voice", self.colors["error"])

        elif state == "stopped":
            self._set_voice_listening_ui(False)
            self._set_activity("Voice off" if not self.busy else "Working")
            self._set_header("Ready" if not self.busy else "Working…")

    def _on_voice_command(self, event):
        self._mark_onboarding("voice")
        path = str(event.get("path", "") or "")

        if not path:
            self.voice_loop.after_reply()
            return

        guard = getattr(self, "_voice_command_guard", None)
        if guard is None:
            guard = self._voice_command_guard = DuplicateGuard(seconds=10.0)
        if not guard.accept(path) or path == getattr(
            self, "_voice_inflight_path", ""
        ):
            # The same recording arrived twice. Process it once.
            return
        self._voice_inflight_path = path

        generation = self._voice_generation

        self._set_voice_listening_ui(False)
        self._set_activity("Processing speech")
        self._set_header("Processing…")
        self._set_dots("voice", self.colors["accent"])

        threading.Thread(
            target=self._voice_transcribe_worker,
            args=(path, generation),
            daemon=True,
        ).start()

    def _voice_transcribe_worker(self, path, generation):
        if generation != self._voice_generation:
            return

        try:
            result = self.voice.transcribe(path)
        except Exception as error:
            self.events.put({
                "type": "voice_transcription_error",
                "message": f"I could not understand the recording. {error}",
            })
            return

        if generation != self._voice_generation:
            return

        text = " ".join(str(result.get("text", "")).split())

        if not text:
            self.events.put({"type": "voice_transcription_empty"})
            return

        self.events.put({
            "type": "voice_transcription",
            "text": text,
            "language": result.get("language"),
            "confidence": result.get("confidence"),
            "mode": self.voice_loop.mode,
            "generation": generation,
        })

    def _resume_voice_loop(self):
        if (
            self.busy
            or self.voice.recording
            or self._voice_listening
            or not self.voice_loop.running
        ):
            return

        if self._continuous_active or self.prefs.get("wake_word"):
            self.voice_loop.after_reply()
            return

        self.voice_loop.stop(wait=False)
        self._voice_state = "stopped"
        self._update_voice_controls()

    def _is_goodbye(self, text):
        normalized = " ".join(str(text or "").lower().split())
        normalized = normalized.strip(" .,!?।")

        if not normalized:
            return False

        phrases = (
            "goodbye jarvis",
            "bye jarvis",
            "good bye jarvis",
            "stop listening",
            "अलविदा जार्विस",
            "गुडबाय जार्विस",
            "बाय जार्विस",
            "अलविदा",
        )

        return any(phrase in normalized for phrase in phrases)

    def _set_speaking_ui(self, on):
        if on:
            self._set_voice_listening_ui(False)
            self.stop_voice_button.show()
            self.speaking_button.show()
            self._set_activity("Speaking")
            self._set_header("Speaking…")
            self._set_dots("voice", self.colors["accent"])

            if hasattr(self, "status_labels"):
                self.status_labels["voice"].setText("Speaking")
        else:
            self.stop_voice_button.hide()
            self.speaking_button.hide()
            self._set_activity("Ready" if not self.busy else "Working")
            self._set_header("Ready" if not self.busy else "Working…")
            self._set_dots(
                "voice",
                self.colors["success"] if self._voice_ready()
                else self.colors["muted"],
            )
            self._update_voice_controls()

    def _is_duplicate_turn_event(self, event):
        """True when this turn already got its final reply or stop.

        One turn gets one terminal UI message. A repeated reply or stop
        event with the same turn id is dropped before the HUD sees it.
        """

        if not isinstance(event, dict):
            return False
        kind = event.get("type")
        if kind not in ("reply", "stopped"):
            return False
        turn_id = event.get("turn_id")
        if not isinstance(turn_id, str) or not turn_id:
            return False
        seen = getattr(self, "_handled_turn_events", None)
        if seen is None:
            seen = self._handled_turn_events = {}
        if turn_id in seen:
            return True
        seen[turn_id] = kind
        if len(seen) > 100:
            for key in list(seen)[:50]:
                seen.pop(key, None)
        return False

    def _is_duplicate_event(self, event):
        """True when this event id was already handled in this session.

        A recovered critical event keeps its original id, so the UI drops it
        instead of showing the same notification twice. Accepting the event
        also tells the worker's journal that delivery is complete.
        """

        event_id = event.get("event_id") if isinstance(event, dict) else None
        if not isinstance(event_id, str) or not event_id:
            return False
        seen = getattr(self, "_seen_event_ids", None)
        if seen is None:
            seen = self._seen_event_ids = EventDeduplicator()
        if seen.is_duplicate(event_id):
            return True
        saarthi = getattr(getattr(self, "service", None), "saarthi", None)
        if saarthi is not None:
            try:
                saarthi.acknowledge_event(event_id)
            except Exception:
                pass
        return False

    def _handle_saarthi_event(self, event):
        """Route one background Saarthi event to the page and chat."""

        page = getattr(self, "saarthi_page", None)
        if page is None:
            return
        try:
            result = page.apply_event(event)
        except Exception:
            return
        for _key, text in result.get("chat", []):
            self._saarthi_chat_message(text)
        for item in result.get("notify", []):
            self._notify_saarthi(item)
        if result.get("voice"):
            self._speak_saarthi_notification(result)

    def _saarthi_chat_message(self, text):
        text = str(text or "").strip()
        if not text:
            return
        self._saarthi_chat_log.append(text)
        try:
            self._sync_empty_state()
            self.chat_view.add_assistant(
                text, stamp=format_message_time(time.time())
            )
            self.chat_view.scroll_to_bottom()
            self._sync_conversation_spine()
        except Exception:
            pass

    def _notify_saarthi(self, item):
        text = str(item.get("text", "") or "").strip()
        key = str(item.get("key", "saarthi") or "saarthi")
        if not text:
            return
        self._saarthi_notifications.append(item)
        hud = getattr(self, "hud", None)
        if hud is not None:
            try:
                hud.notify("saarthi:" + key, text, seconds=14)
            except Exception:
                pass
        try:
            self._set_activity(text)
        except Exception:
            pass

    def _speak_saarthi_text(self, text):
        """Speak one Saarthi guidance line. Keeps speech short."""

        prefs = getattr(self, "prefs", None)
        voice = getattr(self, "voice", None)
        if prefs is None or voice is None:
            return
        spoken = " ".join(str(text or "").split())
        if len(spoken) > 300:
            spoken = spoken[:300].rsplit(". ", 1)[0] + "."
        if not spoken:
            return
        try:
            if not prefs.allows_voice_output() or voice.speaking:
                return
            voice.speak(spoken, language=self.service.language())
        except Exception:
            pass

    def _speak_saarthi_notification(self, result):
        prefs = getattr(self, "prefs", None)
        voice = getattr(self, "voice", None)
        if prefs is None or voice is None:
            return
        try:
            if not prefs.allows_voice_output() or voice.speaking:
                return
        except Exception:
            return
        text = ""
        for item in result.get("notify", []):
            if item.get("text"):
                text = str(item["text"])
                break
        if not text:
            return
        try:
            voice.speak(text, language=self.service.language())
        except Exception:
            pass

    def _on_reply(self, event):
        source = event.get("source", "text")
        role = event.get("role", "assistant")
        text = str(event.get("text", ""))

        self.tool_mark = self._collect_tools(self.tool_mark)

        if source == "background":
            failed = text.lower().startswith("i could not")
            self._set_last_action(
                "write_file", "error" if failed else "ok", text
            )

        if role == "error":
            self.chat_view.clear_live()
            self._show_error(text)
        else:
            self._show_assistant(text)
        if source != "background" and getattr(
            self, "_code_last_ai_question", ""
        ):
            self._show_code_reply(text)
            self._code_last_ai_question = ""

        if self._goodbye_pending:
            self._goodbye_pending = False
            self._set_continuous(False, announce=False)
            self._set_activity("Continuous conversation ended")

        self._end_busy()
        self._refresh_history()
        self._refresh_details()
        self._refresh_run_log()

        speaking = False

        streamed = False
        if getattr(self, "_stream_fed", None) is not None:
            try:
                streamed = bool(self.voice.stream_finish())
            except Exception:
                streamed = False
            self._stream_fed = None

        if role == "assistant" and self.prefs.speaks(source) \
                and not streamed and not self.voice.speaking:
            speaking = self.voice.speak(
                text, language=self.service.language()
            )

        if not speaking and not self.voice.speaking:
            self._resume_voice_loop()

    def _on_speech(self, event):
        text = " ".join(str(event.get("text", "")).split())

        if not text:
            self.voice_loop.after_reply()
            return

        if self.voice.speaking:
            # The user is talking over JARVIS. Stop the old speech at
            # once so its tail is never played, then take the new input.
            try:
                self.voice.interrupt_speech()
            except Exception:
                self.voice.stop_speaking()
            self._set_speaking_ui(False)

        if self.busy:
            self._set_activity("Still working — please wait")
            return

        self._set_recording_ui(False)

        if self._continuous_active and self._is_goodbye(text):
            self._goodbye_pending = True

        self._mark_onboarding("voice")
        self._start_message(text, "voice")

    def _collect_tools(self, mark):
        records = self.service.audit_since(mark)

        for record in records:
            self._show_tool_line(
                record.tool, record.status, record.message
            )
            self._set_last_action(record.tool, record.status, record.message)

        return self.service.audit_mark()

    def _set_last_action(self, tool, status, message):
        if not hasattr(self, "last_action"):
            return

        mark = "done" if status == "ok" else "failed"
        detail = " ".join(str(message or "").split())

        if len(detail) > 90:
            detail = detail[:87].rstrip() + "…"

        line = f"Last action: {time.strftime('%H:%M')}  {tool_label(tool)} — {mark}"

        if detail:
            line += f"\n{detail}"

        self.last_action.setText(line)
        self.last_action.setToolTip(str(message or ""))

    # ------------------------------------------------------------------
    # status
    # ------------------------------------------------------------------

    def _refresh_status(self):
        if self._closed or self._status_busy:
            return

        self._status_busy = True
        threading.Thread(target=self._status_worker, daemon=True).start()

    def _status_worker(self):
        data = {}

        try:
            probe = probe_active_provider().to_dict()
            data["provider_probe"] = probe
            data["provider"] = probe.get("provider")
            data["models"] = probe.get("models") or []
            data["loaded_models"] = probe.get("loaded_models") or []
            if probe.get("provider") == PROVIDER_LMSTUDIO:
                data["lm_error"] = (
                    ""
                    if probe.get("state") in ("connected", "model_unavailable")
                    else str(probe.get("message") or "")
                )
            else:
                data["lm_error"] = ""
        except Exception as error:
            data["models"] = []
            data["lm_error"] = str(error)
            data["provider"] = normalize_provider(
                getattr(Settings, "LLM_PROVIDER", PROVIDER_LMSTUDIO)
            )

        try:
            name, mic_error = microphone_name()
            data["microphone"] = name
            data["microphone_error"] = mic_error
        except Exception as error:
            data["microphone"] = ""
            data["microphone_error"] = str(error)

        try:
            data["voice"] = self.voice.status()
        except Exception:
            data["voice"] = {}

        data["computer"] = bool(Settings.COMPUTER_CONTROL_ENABLED)
        self.events.put({"type": "status", "data": data})
        self._status_busy = False

    def _voice_ready(self):
        voice = self._status.get("voice") or {}
        return bool(voice.get("whisper"))

    def _apply_status(self, data):
        self._status = data
        colors = self.colors
        models = data.get("models") or []
        lm_error = data.get("lm_error") or ""
        provider = normalize_provider(
            data.get("provider") or getattr(Settings, "LLM_PROVIDER", PROVIDER_LMSTUDIO)
        )

        self.status_labels["assistant"].setText(
            "Working" if self.busy else "Ready"
        )
        self._set_dots(
            "assistant",
            colors["accent"] if self.busy else colors["success"],
        )

        if provider == PROVIDER_FREELLMAPI and isinstance(data.get("provider_probe"), dict):
            self._apply_freellmapi_status(data["provider_probe"])
            self._update_voice_controls()

            microphone = data.get("microphone") or ""
            self.status_labels["microphone"].setText(
                "Ready" if microphone else "Unavailable"
            )
            self._set_dots(
                "microphone",
                colors["success"] if microphone else colors["muted"],
            )
            short_mic = microphone if len(microphone) <= 24 else microphone[:21] + "…"
            self.detail_labels["microphone"].setText(short_mic or "Not found")
            self.detail_labels["microphone"].setToolTip(microphone)

            computer = bool(data.get("computer"))
            self.status_labels["computer"].setText(
                "Available" if computer else "Unavailable"
            )
            self._set_dots(
                "computer",
                colors["success"] if computer else colors["muted"],
            )
            return

        loaded_models = data.get("loaded_models")

        if isinstance(loaded_models, list) and loaded_models:
            try:
                from app.model_commands import adopt_loaded_model

                adopt_loaded_model(loaded_models)
            except Exception:
                pass

        connected = not lm_error and bool(models)
        model = str(Settings.LLM_MODEL or "").strip()

        if isinstance(loaded_models, list) and loaded_models:
            loaded_names = [str(name) for name in loaded_models]
            model_loaded = connected and bool(model) and model in loaded_names
        else:
            model_loaded = (
                connected
                and bool(model)
                and model in [str(name) for name in models]
            )

        if connected and model and not model_loaded:
            self.status_labels["ai"].setText("Model missing")
            self._set_dots("ai", colors["error"])
        else:
            self.status_labels["ai"].setText(
                "Connected" if connected else "Disconnected"
            )
            self._set_dots(
                "ai", colors["success"] if connected else colors["error"]
            )

        if connected and model and not model_loaded:
            self.detail_labels["model"].setText(f"{model} (not loaded)")
            self.detail_labels["model"].setToolTip(
                "This model is not loaded in LM Studio. Available: "
                + ", ".join(str(name) for name in models[:5])
            )
        else:
            self.detail_labels["model"].setText(
                model if connected and model else "No model loaded"
            )
            self.detail_labels["model"].setToolTip(
                f"Model loaded in LM Studio: {model}"
                if model else "LM Studio"
            )

        self._sync_model_combo(models)
        self._update_voice_controls()

        microphone = data.get("microphone") or ""
        self.status_labels["microphone"].setText(
            "Ready" if microphone else "Unavailable"
        )
        self._set_dots(
            "microphone",
            colors["success"] if microphone else colors["muted"],
        )
        short_mic = microphone if len(microphone) <= 24 else microphone[:21] + "…"
        self.detail_labels["microphone"].setText(short_mic or "Not found")
        self.detail_labels["microphone"].setToolTip(microphone)

        if hasattr(self, "connection_summary"):
            self.connection_summary.setText(
                f"● {model if connected and model else 'No model loaded'} · "
                + ("local" if connected else "LM Studio off")
            )

        if hasattr(self, "status_model"):
            self.status_model.setText(f"● {model if connected and model else 'No model loaded'}")
            self.status_model.setStyleSheet(f"color:{colors['success'] if connected else colors['error']};")
            self.status_provider.setText("LM Studio · local" if connected else "LM Studio · disconnected")
            self.status_provider.setProperty("role", "muted")

        computer = bool(data.get("computer"))
        self.status_labels["computer"].setText(
            "Available" if computer else "Unavailable"
        )
        self._set_dots(
            "computer",
            colors["success"] if computer else colors["muted"],
        )

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------

    def toggle_sidebar(self):
        # The sidebar never hides completely now. It switches between
        # expanded (labels) and collapsed (icons only).
        collapsed = not getattr(self, "_sidebar_collapsed", False)
        self._sidebar_collapsed = collapsed
        self.prefs.set("sidebar", not collapsed)
        self._apply_sidebar_width()

    def _apply_sidebar_width(self):
        collapsed = bool(getattr(self, "_sidebar_collapsed", False))
        splitter = getattr(self, "_body_splitter", None)

        if collapsed:
            self.sidebar.setMinimumWidth(56)
            self.sidebar.setMaximumWidth(56)
            width = 56
            if hasattr(self, "sidebar_collapse_btn"):
                self.sidebar_collapse_btn.setText("›")
                self.sidebar_collapse_btn.setToolTip("Expand sidebar")
        else:
            self.sidebar.setMinimumWidth(self.SIDEBAR_MIN_WIDTH)
            self.sidebar.setMaximumWidth(self.SIDEBAR_MAX_WIDTH)
            width = int(self.prefs.get("sidebar_width", 240) or 240)
            width = max(self.SIDEBAR_MIN_WIDTH, min(self.SIDEBAR_MAX_WIDTH, width))
            if hasattr(self, "sidebar_collapse_btn"):
                self.sidebar_collapse_btn.setText("‹")
                self.sidebar_collapse_btn.setToolTip("Collapse sidebar")

        if hasattr(self, "_sidebar_names"):
            self._sidebar_names.setVisible(not collapsed)
        if hasattr(self, "sidebar_logo"):
            self.sidebar_logo.setVisible(not collapsed)
        for label in getattr(self, "_nav_labels", {}).values():
            label.setVisible(not collapsed)
        for heading in getattr(self, "_nav_headings", []):
            heading.setVisible(not collapsed)
        for widget_name in ("connection_summary",):
            widget = getattr(self, widget_name, None)
            if widget is not None:
                widget.setVisible(not collapsed)
        if hasattr(self, "sidebar_stack"):
            self.sidebar_stack.setVisible(not collapsed)
        for attr in ("chat_sidebar_panel", "code_sidebar_panel", "sidebar_settings_btn", "sidebar_project_label", "sidebar_open_files", "sidebar_code_search"):
            widget = getattr(self, attr, None)
            if widget is not None:
                # Panels respect workspace; collapse hides them in the rail.
                if attr == "chat_sidebar_panel":
                    widget.setVisible(not collapsed and getattr(self, "_workspace_mode", "Chat") == "Chat")
                elif attr == "code_sidebar_panel":
                    widget.setVisible(not collapsed and getattr(self, "_workspace_mode", "Chat") == "Code")
                else:
                    widget.setVisible(not collapsed)
        if collapsed and hasattr(self, "sidebar_settings_btn"):
            self.sidebar_settings_btn.setVisible(True)

        if splitter is not None:
            sizes = splitter.sizes()
            if len(sizes) >= 1:
                sizes[0] = width
                self._set_body_splitter_sizes(sizes)

        self._move_spine_for_sidebar(collapsed)
        QTimer.singleShot(0, self._place_spine_on_rail)

    def _move_spine_for_sidebar(self, collapsed):
        """Put the conversation trace on the rail when it is collapsed."""
        spine = getattr(self, "conversation_spine", None)
        row = getattr(self, "_center_row", None)
        if spine is None or row is None:
            return

        if collapsed:
            if spine.parentWidget() is not self.sidebar:
                row.removeWidget(spine)
                spine.setParent(self.sidebar)
            spine.setMinimumHeight(0)
            spine.show()
            spine.raise_()
            self._place_spine_on_rail()
            return

        if spine.parentWidget() is not self.center:
            spine.setParent(self.center)
        if row.indexOf(spine) < 0:
            row.insertWidget(0, spine)
        spine.setMinimumHeight(0)
        spine.show()

    def _place_spine_on_rail(self):
        """Keep the trace on the right edge, clear of the rail buttons.

        The height comes from the actual space between the header button
        and the Settings button, so it adapts to the window height, display
        scaling and font size without a fixed screen height.
        """
        spine = getattr(self, "conversation_spine", None)
        if (
            spine is None
            or not getattr(self, "_sidebar_collapsed", False)
            or spine.parentWidget() is not self.sidebar
        ):
            return
        sidebar_height = float(self.sidebar.height())
        top = 44.0  # fallback: below the logo and collapse button
        bottom = max(0.0, sidebar_height - 52.0)  # fallback: above Settings
        collapse = getattr(self, "sidebar_collapse_btn", None)
        if collapse is not None and collapse.isVisible():
            try:
                header_bottom = collapse.mapTo(
                    self.sidebar, QPoint(0, collapse.height())
                ).y()
                top = max(8.0, min(sidebar_height, float(header_bottom) + 8.0))
            except Exception:
                pass
        settings = getattr(self, "sidebar_settings_btn", None)
        if settings is not None and settings.isVisible():
            try:
                settings_top = settings.mapTo(self.sidebar, QPoint(0, 0)).y()
                bottom = max(0.0, min(sidebar_height, float(settings_top) - 8.0))
            except Exception:
                pass
        if bottom < top:
            bottom = top
        spine.setGeometry(
            max(0, self.sidebar.width() - spine.width()),
            int(round(top)),
            spine.width(),
            int(round(bottom - top)),
        )
        spine.raise_()

    def _arrange_center_header(self, wide):
        """Use one row on wide centers and stacked rows on narrow centers."""
        if not hasattr(self, "_center_header_titles"):
            return
        wide = bool(wide)
        if wide == self._center_header_wide:
            return
        self._center_header_wide = wide
        outer = self._center_header_outer
        top_layout = self._center_header_top_layout
        titles = self._center_header_titles
        nav_host = self._center_header_nav_host
        if wide:
            outer.removeWidget(titles)
            outer.setContentsMargins(18, 12, 18, 12)
            outer.setSpacing(0)
            index = max(0, top_layout.count() - 1)
            top_layout.insertWidget(index, titles, 1)
            top_layout.setStretchFactor(nav_host, 0)
            top_layout.setStretchFactor(titles, 1)
        else:
            top_layout.removeWidget(titles)
            outer.setContentsMargins(18, 10, 18, 10)
            outer.setSpacing(2)
            outer.addWidget(titles)
            top_layout.setStretchFactor(nav_host, 1)
        outer.invalidate()
        top_layout.invalidate()
        center_layout = self.center.layout()
        if center_layout is not None:
            center_layout.activate()

    def eventFilter(self, obj, event):
        if (
            obj is getattr(self, "sidebar", None)
            and event.type() == QEvent.Resize
            and getattr(self, "_sidebar_collapsed", False)
        ):
            self._place_spine_on_rail()
        if (
            obj is getattr(self, "center", None)
            and event.type() == QEvent.Resize
        ):
            self._arrange_center_header(
                event.size().width()
                >= design_tokens.BREAKPOINT_CONTENT_COMPACT
            )
        return super().eventFilter(obj, event)

    def _open_details_page(self):
        """Show the Details page (top-bar third option)."""
        if not hasattr(self, "pages") or not hasattr(self, "details_page"):
            return
        self._details_return_mode = getattr(self, "_workspace_mode", "Chat")
        self.prefs.set("workspace_page", "Details")
        self.pages.setCurrentIndex(2)
        if hasattr(self, "workspace_title"):
            self.workspace_title.setText("Details")
        for name, btn in getattr(self, "_workspace_buttons", {}).items():
            btn.setChecked(name == "Details")
        self._set_activity("Details")
        self._refresh_context_tabs()

    def _close_details_page(self):
        """Back to the Chat/Code page that was open before Details."""
        mode = getattr(self, "_details_return_mode", "Chat")
        if mode not in WORKSPACE_MODES:
            mode = "Chat"
        self.prefs.set("workspace_page", mode)
        self._set_workspace_mode(mode, save=False)

    def _toggle_details_page(self, _checked=False):
        # Clicking Details again returns to the previous Chat/Code page.
        if getattr(self, "pages", None) is not None and self.pages.currentIndex() == 2:
            self._close_details_page()
        else:
            self._open_details_page()

    def _build_details_cards(self):
        """Build LIVE DATA and RUN LOG cards on the Details page.

        Same widget names as before, so all status refreshers keep working.
        """
        colors = self.colors
        fonts = self.fonts
        layout = getattr(self, "_details_layout", None)
        if layout is None:
            return

        details = QFrame()
        details.setObjectName("section")
        self._details_card = details
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(12, 10, 12, 12)
        details_layout.setSpacing(7)

        details_title = QLabel("LIVE DATA")
        details_title.setFont(fonts["tiny"])
        details_title.setProperty("role", "subtle")
        details_layout.addWidget(details_title)

        self.detail_labels = {}

        for key, label, initial in (
            ("model", "Model", "Checking\u2026"),
            ("microphone", "Microphone", "Checking\u2026"),
            ("voice_mode", "Replies", "Text + voice"),
            ("messages", "Messages", "0"),
        ):
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)
            name = QLabel(label)
            name.setFont(fonts["tiny"])
            name.setProperty("role", "subtle")
            value = QLabel(initial)
            value.setFont(fonts["tiny"])
            value.setProperty("role", "text")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setWordWrap(False)
            row_layout.addWidget(name)
            row_layout.addWidget(value, 1)
            details_layout.addWidget(row)
            self.detail_labels[key] = value

        self.last_action = QLabel("Last action: none yet.")
        self.last_action.setFont(fonts["tiny"])
        self.last_action.setWordWrap(True)
        self.last_action.setProperty("role", "muted")
        details_layout.addWidget(self.last_action)

        layout.addWidget(details)

        run = QFrame()
        self._run_card = run
        run.setObjectName("section")
        run_layout = QVBoxLayout(run)
        run_layout.setContentsMargins(12, 10, 12, 11)
        run_layout.setSpacing(5)

        run_header = QWidget()
        run_header_layout = QHBoxLayout(run_header)
        run_header_layout.setContentsMargins(0, 0, 0, 0)
        run_title = QLabel("RUN LOG")
        run_title.setFont(fonts["tiny"])
        run_title.setProperty("role", "subtle")
        self.run_summary = QLabel("No actions")
        self.run_summary.setFont(fonts["tiny"])
        self.run_summary.setProperty("role", "muted")
        run_header_layout.addWidget(run_title)
        run_header_layout.addStretch(1)
        run_header_layout.addWidget(self.run_summary)
        run_layout.addWidget(run_header)

        self.run_files = QVBoxLayout()
        self.run_files.setContentsMargins(0, 0, 0, 0)
        self.run_files.setSpacing(3)
        run_layout.addLayout(self.run_files)

        self.run_checks = QVBoxLayout()
        self.run_checks.setContentsMargins(0, 0, 0, 0)
        self.run_checks.setSpacing(3)
        run_layout.addLayout(self.run_checks)

        layout.addWidget(run)

    def _place_details_widgets(self):
        """Move the context tabs to the Details page.

        LIVE DATA and RUN LOG are built there directly by
        _build_details_cards(), so they need no move.
        """
        layout = getattr(self, "_details_layout", None)
        if layout is None:
            return
        tabs = getattr(self, "_context_tabs_card", None)
        if tabs is not None:
            tabs.setParent(self.details_page)
            layout.insertWidget(1, tabs, 1)
            tabs.setVisible(True)

    def _toggle_more_details(self):
        # Legacy name. The section now lives on the Details page.
        self._toggle_details_page()

    def _show_more_details(self):
        """Open the Details page. Used when a detail tab is opened."""
        self._open_details_page()

    def _refresh_view_menu(self):
        """Show the real state of each view toggle in the menu."""
        if not hasattr(self, "view_menu_left_action"):
            return
        self.view_menu_left_action.setChecked(
            not bool(getattr(self, "_sidebar_collapsed", False))
        )
        self.view_menu_right_action.setChecked(
            bool(getattr(self, "_right_panel_visible", True))
        )
        pages = getattr(self, "pages", None)
        self.view_menu_details_action.setChecked(
            pages is not None and pages.currentIndex() == 2
        )
        hud = getattr(self, "hud", None)
        self.view_menu_hud_action.setChecked(
            hud is not None and hud.isVisible()
        )

    def toggle_right_panel(self):
        visible = bool(
            getattr(self, "_right_panel_visible", self.activity_panel.isVisible())
        )
        self._right_panel_visible = not visible
        self.activity_panel.setVisible(self._right_panel_visible)
        if hasattr(self, "activity_toggle"):
            self.activity_toggle.blockSignals(True)
            self.activity_toggle.setChecked(self._right_panel_visible)
            self.activity_toggle.blockSignals(False)
        self.prefs.set("right_panel", self._right_panel_visible)
        if self._right_panel_visible:
            QTimer.singleShot(0, self._apply_right_panel_width)

    def _apply_right_panel_width(self):
        """Use the saved right bar width. Apply it when the bar shows."""
        splitter = getattr(self, "_body_splitter", None)
        panel = getattr(self, "activity_panel", None)
        if splitter is None or panel is None:
            return
        width = int(self.prefs.get("right_panel_width", 256) or 256)
        width = max(
            self.RIGHT_PANEL_MIN_WIDTH,
            min(self.RIGHT_PANEL_MAX_WIDTH, width),
        )
        if not getattr(self, "_right_panel_visible", True):
            return
        sizes = splitter.sizes()
        if len(sizes) >= 3:
            sizes[2] = width
            self._set_body_splitter_sizes(sizes)

    @staticmethod
    def _mark_resize_handle(splitter, index, label):
        """Give a divider a clear tooltip and screen-reader name."""
        handle = splitter.handle(index)
        if handle is None:
            return
        handle.setToolTip(label)
        handle.setAccessibleName(label)

    def _set_body_splitter_sizes(self, sizes):
        """Set the studio splitter sizes without saving them as a drag."""
        splitter = getattr(self, "_body_splitter", None)
        if splitter is None:
            return
        self._body_syncing = True
        try:
            splitter.setSizes(list(sizes))
        finally:
            self._body_syncing = False

    def _on_body_splitter_moved(self, _pos, index):
        if getattr(self, "_body_syncing", False):
            return
        splitter = getattr(self, "_body_splitter", None)
        if splitter is None:
            return
        sizes = splitter.sizes()
        if index == 1 and len(sizes) >= 2 and not getattr(
            self, "_sidebar_collapsed", False
        ):
            width = max(
                self.SIDEBAR_MIN_WIDTH,
                min(self.SIDEBAR_MAX_WIDTH, int(sizes[0])),
            )
            self.prefs.set("sidebar_width", width)
        elif index == 2 and len(sizes) >= 3:
            panel = getattr(self, "activity_panel", None)
            if panel is None or not panel.isVisible():
                return
            width = max(
                self.RIGHT_PANEL_MIN_WIDTH,
                min(self.RIGHT_PANEL_MAX_WIDTH, int(sizes[2])),
            )
            self.prefs.set("right_panel_width", width)

    def set_theme(self, name):
        if name not in qt_theme.PALETTES:
            return

        self.prefs.set("theme", name)
        self.colors = qt_theme.palette(name)
        self.fonts = qt_theme.fonts()
        apply_switch_theme(self.colors)
        refresh_switches(self)
        if getattr(self, "hud", None) is not None:
            try:
                self.hud.set_theme(self.colors)
            except Exception:
                pass
        self.chat_view.set_theme(self.colors, self.fonts)
        if hasattr(self, "saarthi_page"):
            try:
                self.saarthi_page.apply_theme(self.colors, self.fonts)
            except Exception:
                pass
        qt_theme.apply(QApplication.instance(), self.colors)
        self.setStyleSheet(qt_theme.stylesheet(self.colors))
        refresh_icons(self, self.colors)
        self._render_current()
        self._update_voice_toggle()

    def open_settings(self, page="general"):
        self._mark_onboarding("settings")
        from app.ui.qt_settings import QtSettingsDialog

        # Reuse one dialog. Building a new 370-widget dialog on every
        # open caused the slow first paint. Pages build on first use.
        dialog = getattr(self, "settings_dialog", None)
        if dialog is None:
            dialog = QtSettingsDialog(
                self,
                access_store=getattr(self.service, "folder_access", None),
                page=page,
            )
            self.settings_dialog = dialog
        else:
            dialog._show_page(page if page in dialog._page_builders else "general")

        # Pause heavy background timers while the modal dialog is open.
        # The 80 ms poll and the metric subprocesses starved first paint.
        for timer_name in ("_poll_timer", "_status_timer", "_metrics_timer"):
            timer = getattr(self, timer_name, None)
            if timer is not None:
                timer.stop()
        try:
            dialog.exec()
        finally:
            for timer_name in ("_poll_timer", "_status_timer", "_metrics_timer"):
                timer = getattr(self, timer_name, None)
                if timer is not None and not getattr(self, "_closed", False):
                    timer.start()
            if not getattr(self, "_closed", False):
                self._refresh_status()

    # ==================================================================
    # Studio: left activity rail
    # ==================================================================

    def _nav_heading(self, layout, text):
        label = QLabel(text)
        label.setFont(self.fonts["tiny"])
        label.setProperty("role", "subtle")
        label.setContentsMargins(4, 6, 4, 0)
        layout.addWidget(label)
        self._nav_headings.append(label)
        return label

    def _build_nav(self, layout):
        group = QButtonGroup(self)
        group.setExclusive(True)

        self._nav_heading(layout, "MAIN")
        for key, icon, label in NAV_SECTIONS[:8]:
            self._add_nav_button(layout, group, key, icon, label)
        self._nav_heading(layout, "PERSONAL")
        for key, icon, label in NAV_SECTIONS[8:]:
            self._add_nav_button(layout, group, key, icon, label)
        layout.addStretch(0)

        saved = self.prefs.get("nav_section", "chat")
        self._activate_nav(
            saved if saved in self._nav_buttons else "chat", save=False
        )

    def _add_nav_button(self, layout, group, key, icon, label):
        row = QWidget()
        row.setObjectName("navRow")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(2, 0, 2, 0)
        row_layout.setSpacing(4)

        icon_name = NAV_ICONS.get(key, icon)
        button = QPushButton()
        button.setObjectName("navButton")
        button.setFixedSize(40, 34)
        button.setCheckable(True)
        button.setToolTip(label)
        apply_icon(button, icon_name, self.colors, 18)
        button.setIconSize(QSize(18, 18))
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(
            lambda _checked=False, value=key: self._activate_nav(value)
        )
        group.addButton(button)
        row_layout.addWidget(button)

        text = QPushButton(label)
        text.setObjectName("navLabel")
        text.setCheckable(True)
        text.setCursor(Qt.PointingHandCursor)
        text.setMinimumHeight(34)
        text.clicked.connect(
            lambda _checked=False, value=key: self._activate_nav(value)
        )
        group.addButton(text)
        row_layout.addWidget(text, 1)

        layout.addWidget(row)
        self._nav_buttons[key] = button
        self._nav_labels[key] = text
        return button

    def _set_nav_checked(self, key):
        for name, btn in self._nav_buttons.items():
            btn.setChecked(name == key)
        for name, btn in self._nav_labels.items():
            btn.setChecked(name == key)

    def _clear_workspace_checked(self):
        """Uncheck Chat/Code/Details while Saarthi is the active section."""
        buttons = getattr(self, "_workspace_buttons", {})
        group = getattr(self, "_details_group", None)
        if group is not None:
            group.setExclusive(False)
        for btn in buttons.values():
            btn.setChecked(False)
        if group is not None:
            group.setExclusive(True)

    def _activate_nav(self, key, save=True):
        """Legacy entry point. Routes to the workspace, then restores it."""
        self._nav_section = key
        self._set_nav_checked(key)

        if not hasattr(self, "input"):
            if save and key in ("chat", "code"):
                self.prefs.set(
                    "nav_section", "code" if key == "code" else "chat"
                )
            return

        previous = getattr(self, "_workspace_mode", "Chat")
        if key in ("home", "chat"):
            self._set_workspace_mode("Chat", save=False)
            if key == "chat":
                self.input.setFocus()
            self._set_activity("Chat")
            self._nav_section = key
            if save:
                self.prefs.set("nav_section", key)
            return
        if key == "saarthi":
            if hasattr(self, "saarthi_page"):
                if self.pages.currentWidget() is not self.saarthi_page:
                    mode = self._workspace_mode_for_return()
                    self._saarthi_return_mode = mode
                elif getattr(self, "_saarthi_return_mode", None) not in WORKSPACE_MODES:
                    self._saarthi_return_mode = self._workspace_mode_for_return()
                self.saarthi_page.set_back_target(
                    getattr(self, "_saarthi_return_mode", None) or "Chat"
                )
                self.pages.setCurrentWidget(self.saarthi_page)
                self.saarthi_page.refresh()
            if hasattr(self, "workspace_title"):
                self.workspace_title.setText("Saarthi Studio")
            if hasattr(self, "activity_workspace"):
                self.activity_workspace.setText("Saarthi Studio")
            self._clear_workspace_checked()
            self._set_activity("Saarthi Studio")
            self._nav_section = "saarthi"
            if save:
                self.prefs.set("nav_section", "saarthi")
            return
        if key in ("code", "terminal"):
            self._set_workspace_mode("Code", save=False)
            self._refresh_file_tree()
            if key == "terminal" and hasattr(self, "terminal_input"):
                self.terminal_input.setFocus()
            self._set_activity("Code Studio" if key == "code" else "Terminal")
            self._nav_section = key
            if save:
                self.prefs.set("nav_section", key)
            return
        if key in ("computer", "tasks", "memory", "tools"):
            self._set_workspace_mode("Chat", save=False)
            tab = {"computer": "task", "tasks": "task",
                   "memory": "memory", "tools": "agents"}[key]
            self._open_context_tab(tab)
            if key in ("tasks", "tools"):
                self._refresh_context_tabs()
            self._set_activity(
                {"computer": "Computer Control", "tasks": "Tasks",
                 "memory": "Memory", "tools": "Tools & Skills"}[key]
            )
            self._set_workspace_mode(previous, save=False)
            self._nav_section = key
            return
        if key == "settings":
            self.open_settings("general")
            self._set_workspace_mode(previous, save=False)
            self._nav_section = previous.lower() if previous == "Code" else "chat"
            self._set_nav_checked(self._nav_section)
            return
        if key == "help":
            self.open_settings("about")
            self._set_workspace_mode(previous, save=False)
            self._nav_section = previous.lower() if previous == "Code" else "chat"
            self._set_nav_checked(self._nav_section)
            return
        self._set_workspace_mode(previous, save=False)

    def _workspace_mode_for_return(self):
        """The Chat or Code section a Back click should restore."""
        pages = getattr(self, "pages", None)
        if pages is not None:
            index = pages.currentIndex()
            if index == 1:
                return "Code"
            if index == 0:
                return "Chat"
            if index == 2:
                mode = getattr(self, "_details_return_mode", None)
                if mode in WORKSPACE_MODES:
                    return mode
        mode = getattr(self, "_workspace_mode", "Chat")
        return "Code" if mode == "Code" else "Chat"

    def return_from_saarthi(self):
        """Back from Saarthi to the Chat or Code section shown before it."""
        mode = getattr(self, "_saarthi_return_mode", None)
        if mode not in WORKSPACE_MODES:
            mode = "Code" if getattr(self, "_workspace_mode", "Chat") == "Code" else "Chat"
        self._saarthi_return_mode = None
        self._set_workspace_mode(mode, save=True)
        if mode == "Chat" and hasattr(self, "input"):
            try:
                self.input.setFocus()
            except Exception:
                pass
        self._set_activity(f"{mode} workspace")
        return True

    def show_help(self):
        self.open_settings("about")

    def _open_context_tab(self, key):
        self._open_details_page()
        tabs = getattr(self, "context_tabs_widget", None)
        if tabs is not None:
            index = tabs.indexOf(self._context_tabs[key])
            if index >= 0:
                tabs.setCurrentIndex(index)
            self._context_tab_key = key
            self.prefs.set("context_tab", key)

    # ==================================================================
    # Studio: bottom status bar (real data only; no fake metrics)
    # ==================================================================

    def _build_status_bar(self):
        bar = QFrame()
        bar.setObjectName("statusBar")
        bar.setFixedHeight(28)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(14)

        self.status_task = QLabel("Ready")
        self.status_task.setFont(self.fonts["tiny"])
        layout.addWidget(self.status_task)

        self.status_model = QLabel("● No model loaded")
        self.status_model.setFont(self.fonts["tiny"])
        layout.addWidget(self.status_model)

        self.status_provider = QLabel("LM Studio")
        self.status_provider.setFont(self.fonts["tiny"])
        layout.addWidget(self.status_provider)

        self.status_voice = QLabel("Voice idle")
        self.status_voice.setFont(self.fonts["tiny"])
        layout.addWidget(self.status_voice)

        self.status_metrics = QLabel("CPU · RAM · GPU: unavailable")
        self.status_metrics.setFont(self.fonts["tiny"])
        self.status_metrics.setToolTip(
            "Real system metrics when psutil can read them. "
            "GPU values are shown only if the system reports them."
        )
        layout.addWidget(self.status_metrics)

        layout.addStretch(1)

        self.status_session = QLabel("Local session 00:00")
        self.status_session.setFont(self.fonts["tiny"])
        layout.addWidget(self.status_session)

        layout.addStretch(1)
        self._status_bar = bar

        central = self.centralWidget()
        central.layout().addWidget(bar)

        self.terminal_line.connect(self._append_terminal_text)
        self._metrics_timer = QTimer(self)
        self.metrics_ready.connect(self._update_metrics_label)
        self._metrics_timer.timeout.connect(self._refresh_metrics)
        self._metrics_timer.start(5000)
        self._refresh_metrics()

    def _refresh_metrics(self):
        if self._metrics_busy or getattr(self, "_closed", False):
            return
        self._metrics_busy = True
        threading.Thread(target=self._metrics_worker, daemon=True).start()

    def _metrics_worker(self):
        data = {}
        try:
            import psutil

            data["cpu"] = psutil.cpu_percent(interval=None)
            mem = psutil.virtual_memory()
            data["ram"] = mem.percent
        except Exception:
            pass
        try:
            import subprocess as _sp

            out = _sp.run(
                [
                    "nvidia-smi",
                    "--query-gpu=utilization.gpu,memory.used,memory.total",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=4,
            )
            if out.returncode == 0 and out.stdout.strip():
                parts = [p.strip() for p in out.stdout.strip().splitlines()[0].split(",")]
                if len(parts) >= 3:
                    data["gpu"] = parts[0]
                    data["vram"] = (parts[1], parts[2])
        except Exception:
            pass
        self._last_metrics = data
        self._metrics_busy = False
        try:
            self.metrics_ready.emit(data)
        except Exception:
            pass

    def _update_metrics_label(self, data=None):
        if not hasattr(self, "status_metrics"):
            return
        data = self._last_metrics if data is None else data
        bits = []
        if "cpu" in data:
            bits.append(f"CPU {data['cpu']:.0f}%")
        if "ram" in data:
            bits.append(f"RAM {data['ram']:.0f}%")
        if "gpu" in data:
            bits.append(f"GPU {data['gpu']}%")
        if "vram" in data:
            used, total = data["vram"]
            try:
                pct = 100.0 * float(used) / max(1.0, float(total))
                bits.append(f"VRAM {pct:.0f}%")
            except (TypeError, ValueError):
                pass
        self.status_metrics.setText(
            "  ·  ".join(bits) if bits else "CPU · RAM · GPU: unavailable"
        )

    # ==================================================================
    # Studio: message queue
    # ==================================================================

    def _build_queue_card(self, layout):
        card = QFrame()
        card.setObjectName("queueCard")
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(10, 6, 10, 6)
        card_layout.setSpacing(8)

        label = QLabel("QUEUED")
        label.setFont(self.fonts["tiny"])
        label.setProperty("role", "subtle")
        card_layout.addWidget(label)

        self.queue_list = QLabel("No queued messages")
        self.queue_list.setFont(self.fonts["small"])
        self.queue_list.setWordWrap(True)
        card_layout.addWidget(self.queue_list, 1)

        self.queue_up = QPushButton("▲")
        self.queue_up.setObjectName("iconButton")
        self.queue_up.setFixedSize(26, 26)
        self.queue_up.setToolTip("Move last queued message up")
        self.queue_up.clicked.connect(lambda: self._move_queued(-1))
        card_layout.addWidget(self.queue_up)

        self.queue_down = QPushButton("▼")
        self.queue_down.setObjectName("iconButton")
        self.queue_down.setFixedSize(26, 26)
        self.queue_down.setToolTip("Move first queued message down")
        self.queue_down.clicked.connect(lambda: self._move_queued(1))
        card_layout.addWidget(self.queue_down)

        self.queue_edit = QPushButton("Edit last")
        self.queue_edit.setObjectName("ghost")
        self.queue_edit.setToolTip("Put the last queued message back in the composer")
        self.queue_edit.clicked.connect(self._edit_last_queued)
        card_layout.addWidget(self.queue_edit)

        self.queue_clear = QPushButton("Clear")
        self.queue_clear.setObjectName("ghost")
        self.queue_clear.clicked.connect(self._clear_queue)
        card_layout.addWidget(self.queue_clear)

        card.setVisible(False)
        layout.addWidget(card)
        self.queue_card = card

    def _refresh_queue_ui(self):
        if not hasattr(self, "queue_card"):
            return
        self.queue_card.setVisible(bool(self._message_queue))
        if not self._message_queue:
            self.queue_list.setText("No queued messages")
            return
        lines = []
        for index, text in enumerate(self._message_queue, 1):
            short = " ".join(str(text).split())
            if len(short) > 80:
                short = short[:77].rstrip() + "…"
            lines.append(f"{index}. {short}")
        self.queue_list.setText("\n".join(lines))

    def _move_queued(self, delta):
        if len(self._message_queue) < 2:
            return
        if delta < 0:
            text = self._message_queue.pop()
            self._message_queue.insert(0, text)
        else:
            text = self._message_queue.pop(0)
            self._message_queue.append(text)
        self._refresh_queue_ui()
        self._set_activity("Queue order updated")

    def _edit_last_queued(self):
        if not self._message_queue:
            return
        text = self._message_queue.pop()
        if self.input.toPlainText().strip():
            self._message_queue.append(self.input.toPlainText().strip())
        self.input.setPlainText(text)
        self.input.setFocus()
        self._refresh_queue_ui()

    def _clear_queue(self):
        self._message_queue = []
        self._refresh_queue_ui()
        self._set_activity("Queue cleared")

    # ==================================================================
    # Studio: attachments (context text prepended to next send)
    # ==================================================================

    def _attach_files(self, paths=None):
        """Attach picked files as context for the next message (shared).

        Text/code files are read at once. Images go to the local vision
        model on a worker thread; the block is added when done. PDF and
        Office files are refused with a clear reason (no local reader).
        Nothing is uploaded and no copy is made.
        """
        from app.ui.attachments import (
            MAX_ATTACHMENTS,
            AttachmentError,
            check_path,
            file_type_label,
            is_image,
            read_text_file,
        )

        if paths is None:
            from app.ui.attachments import FILE_FILTER

            picked, _selected = QFileDialog.getOpenFileNames(
                self,
                "Attach files as context",
                str(PROJECT_ROOT),
                FILE_FILTER,
            )
            paths = picked or []

        added = 0
        for path in paths:
            if len(getattr(self, "_pending_attachments", [])) >= MAX_ATTACHMENTS:
                self._show_error(
                    f"I can attach at most {MAX_ATTACHMENTS} files at once. "
                    f"I did not attach {Path(str(path)).name}."
                )
                break
            try:
                resolved, ext, size = check_path(path)
            except AttachmentError as error:
                self._show_error(str(error))
                continue
            item = {
                "path": str(resolved),
                "name": resolved.name,
                "ext": ext,
                "size": size,
                "type": file_type_label(ext),
                "kind": "image" if is_image(ext) else "text",
                "block": "",
                "pending": is_image(ext),
                "error": "",
            }
            if item["kind"] == "text":
                try:
                    item["block"] = read_text_file(resolved, ext, size)
                except AttachmentError as error:
                    self._show_error(str(error))
                    continue
                item["pending"] = False
            self._pending_attachments.append(item)
            added += 1
            if item["kind"] == "image":
                self._prepare_attachment_image(item)
        if added:
            self._refresh_attachment_chips()
            self.input.setFocus()
            self._set_activity(self._attachment_activity_text())
        self._sync_send_state()

    def _attach_file(self):
        self._attach_files()

    def _prepare_attachment_image(self, item):
        """Analyse one picked image on a worker thread (vision only)."""
        from app.ui.attachments import AttachmentPreparer

        def done(it, block, error):
            self.events.put({
                "type": "attachment_ready",
                "item_name": it.get("name", ""),
                "block": block,
                "error": error,
            })

        AttachmentPreparer().prepare_image(item, done)
        self._set_activity(f"Reading picture {item['name']}…")

    def _attachment_activity_text(self):
        pending = [
            a["name"] for a in getattr(self, "_pending_attachments", [])
            if a.get("pending")
        ]
        if pending:
            return "Reading picture " + ", ".join(pending) + "…"
        names = [a["name"] for a in getattr(self, "_pending_attachments", [])]
        return "Attached " + ", ".join(names) if names else "Ready"

    def _refresh_attachment_chips(self):
        """Rebuild the chip row above the main input."""
        box = getattr(self, "attachment_chips_box", None)
        if box is None:
            return
        layout = self.attachment_chips_layout
        while layout.count():
            taken = layout.takeAt(0)
            widget = taken.widget()
            if widget is not None:
                widget.deleteLater()
        for idx, item in enumerate(getattr(self, "_pending_attachments", [])):
            from app.ui.attachments import attachment_label

            row = QWidget(box)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)
            label = QLabel(attachment_label(item), row)
            label.setProperty("role", "muted")
            if item.get("pending"):
                label.setText(attachment_label(item) + " · reading…")
            elif item.get("error"):
                label.setText(attachment_label(item) + " · failed")
            row_layout.addWidget(label, 1)
            remove = QPushButton("Remove", row)
            remove.setCursor(Qt.PointingHandCursor)
            remove.clicked.connect(
                lambda _checked=False, i=idx: self._remove_main_attachment(i)
            )
            row_layout.addWidget(remove)
            layout.addWidget(row)
        box.setVisible(bool(getattr(self, "_pending_attachments", [])))

    def _remove_main_attachment(self, index):
        items = getattr(self, "_pending_attachments", [])
        if 0 <= index < len(items):
            items.pop(index)
        self._refresh_attachment_chips()
        self._set_activity(self._attachment_activity_text())
        self._sync_send_state()

    def _attachment_block(self):
        """Text block for pending attachments. Returns (block, error)."""
        items = getattr(self, "_pending_attachments", [])
        if not items:
            return "", ""
        for item in items:
            if item.get("error"):
                return "", item["error"]
            if item.get("pending"):
                return "", (
                    f"I am still reading {item['name']}. "
                    f"Please wait, then send again."
                )
        blocks = [i["block"] for i in items if i.get("block")]
        return "\n\n".join(blocks), ""

    # ==================================================================
    # Studio: Code Studio (real files, real terminal, real git)
    # ==================================================================

    SIDEBAR_MIN_WIDTH = 200
    SIDEBAR_MAX_WIDTH = 480
    RIGHT_PANEL_MIN_WIDTH = 220
    RIGHT_PANEL_MAX_WIDTH = 480
    CODE_BOTTOM_MIN_HEIGHT = 140
    CODE_BOTTOM_MAX_HEIGHT = 520

    TEXT_EXTENSIONS = {
        ".py", ".txt", ".md", ".json", ".csv", ".html", ".css", ".js",
        ".ts", ".tsx", ".jsx", ".xml", ".yaml", ".yml", ".toml", ".ini",
        ".log", ".ps1", ".bat", ".sh", ".sql", ".cfg", ".env.example",
        ".gitignore",
    }
    MAX_EDITOR_BYTES = 2_000_000


    def _screen_action(self):
        """Screen menu + preview + analyse. Explicit action only."""
        from app.ui.screen_menu import run_capture_flow

        out = run_capture_flow(self, hud=getattr(self, "hud", None))
        if not out or out.get("cancelled"):
            return
        text = str(out.get("text") or "")
        if not text:
            return
        label = str(out.get("label") or "screenshot")
        head = f"[{label}] "
        if out.get("vision"):
            head += f"(vision: {out.get('model') or 'model'})\n"
        elif out.get("status") == "Vision model unavailable":
            head += "(vision model unavailable, OCR text)\n"
        if out.get("kept_path"):
            head += f"Saved copy: {out['kept_path']}\n"
        # Show as a normal assistant turn in the shared chat. The
        # screenshot file itself is never stored in history.
        try:
            self.service.store.append(
                self.service.current_id, "assistant", head + text,
                source="screen",
            )
        except Exception:
            pass
        try:
            self._render_current()
        except Exception:
            pass
        label = self.status_labels.get("assistant") if hasattr(self, "status_labels") else None
        if label is not None:
            if out.get("failed"):
                label.setText("Capture failed")
            elif str(out.get("status") or "") in (
                "Analysis complete", "Vision model unavailable"
            ):
                label.setText(str(out["status"]))


    def _build_code_studio(self, layout):
        panel = QFrame()
        panel.setObjectName("codeStudio")
        panel.setMinimumHeight(260)
        root = QVBoxLayout(panel)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        head = QWidget()
        head_layout = QHBoxLayout(head)
        head_layout.setContentsMargins(0, 0, 0, 0)
        head_layout.setSpacing(6)
        # Kept for old code/tests, but hidden: the page is already called
        # Code Studio and the project name is in the left bar.
        self.code_project_label = QLabel("Project: this folder")
        self.code_project_label.setVisible(False)
        head_layout.addWidget(self.code_project_label)
        # New file / folder / refresh live in the left bar (Code mode).
        # These stay hidden so old code keeps working.
        self.code_new_file = Button("New file", icon_name="plus", colors=self.colors)
        self.code_new_file.setVisible(False)
        self.code_new_file.clicked.connect(self._code_new_file)
        head_layout.addWidget(self.code_new_file)
        self.code_new_folder = Button("New folder", icon_name="folder", colors=self.colors)
        self.code_new_folder.setVisible(False)
        self.code_new_folder.clicked.connect(self._code_new_folder)
        head_layout.addWidget(self.code_new_folder)
        self.code_refresh_btn = Button("Refresh", icon_name="refresh", colors=self.colors)
        self.code_refresh_btn.setVisible(False)
        self.code_refresh_btn.clicked.connect(self._refresh_file_tree)
        head_layout.addWidget(self.code_refresh_btn)

        self.code_change_folder_btn = Button("Change folder", icon_name="folder", colors=self.colors)
        self.code_change_folder_btn.setVisible(False)
        head_layout.addWidget(self.code_change_folder_btn)
        head_layout.addStretch(1)
        root.addWidget(head)

        # VS Code layout: explorer (left) | editor (middle) | sidebar (right).
        # One file tree only, created here. Save buttons stay reachable:
        # code_save_btn lives in the header, code_save_all_btn stays hidden
        # for old code but is wired to Ctrl+S / file row.
        self.code_splitter = QSplitter(Qt.Horizontal)
        self.code_splitter.setObjectName("codeSplitter")
        self.code_splitter.setChildrenCollapsible(False)
        self.code_splitter.setHandleWidth(6)
        self.code_splitter.setOpaqueResize(True)
        root.addWidget(self.code_splitter, 1)
        # The one file tree lives in the left bar (Code workspace). It is
        # created here because the editor needs it, then added to the
        # sidebar holder built in _build_sidebar.
        self.file_tree = QTreeWidget()
        self.file_tree.setObjectName("fileTree")
        self.file_tree.setHeaderHidden(True)
        self.file_tree.setIndentation(14)
        self.file_tree.setIconSize(QSize(16, 16))
        self.file_tree.setUniformRowHeights(True)
        self.file_tree.setAnimated(True)
        self.file_tree.itemDoubleClicked.connect(self._code_open_tree_item)
        self.file_tree.itemClicked.connect(self._code_tree_clicked)
        self.file_tree.itemExpanded.connect(self._code_tree_expanded)
        self.file_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.file_tree.customContextMenuRequested.connect(self._code_tree_menu)
        if hasattr(self, "_code_tree_holder_layout"):
            self._code_tree_holder_layout.addWidget(self.file_tree)

        right = QWidget()
        outer_right_layout = QVBoxLayout(right)
        outer_right_layout.setContentsMargins(0, 0, 0, 0)
        outer_right_layout.setSpacing(6)
        editor_pane = QWidget()
        self.code_editor_pane = editor_pane
        right_layout = QVBoxLayout(editor_pane)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        self.code_save_btn = Button("Save", icon_name="save", colors=self.colors)
        self.code_save_btn.setToolTip("Save the open file (Ctrl+S)")
        self.code_save_btn.clicked.connect(self._code_save_active)
        head_layout.addWidget(self.code_save_btn)
        self.code_save_all_btn = Button("Save all", tool_tip="Save every open file with changes")
        self.code_save_all_btn.clicked.connect(self._code_save_all)
        # Save stays with the file name row below. Save all stays hidden
        # here; it is one click away in the file row menu (Ctrl+S saves one).
        self.code_save_all_btn.setVisible(False)
        head_layout.addWidget(self.code_save_all_btn)

        find_row = QWidget()
        find_layout = QVBoxLayout(find_row)
        find_layout.setContentsMargins(0, 0, 0, 0)
        find_layout.setSpacing(4)
        find_fields = QHBoxLayout()
        find_fields.setContentsMargins(0, 0, 0, 0)
        find_fields.setSpacing(4)
        self.code_find = QLineEdit()
        self.code_find.setObjectName("contextSearch")
        self.code_find.setPlaceholderText("Find in open file…")
        self.code_find.setClearButtonEnabled(True)
        self.code_find.setMinimumWidth(80)
        self.code_find.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        find_fields.addWidget(self.code_find, 1)
        self.code_find_replace = QLineEdit()
        self.code_find_replace.setObjectName("contextSearch")
        self.code_find_replace.setPlaceholderText("Replace with…")
        self.code_find_replace.setMinimumWidth(80)
        self.code_find_replace.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        find_fields.addWidget(self.code_find_replace, 1)
        find_layout.addLayout(find_fields)
        find_buttons = FlowWidget(spacing=4, row_spacing=4)
        find_buttons_layout = find_buttons.flow
        self.code_find_next = Button("Find next")
        self.code_find_next.clicked.connect(self._code_find_next)
        find_buttons_layout.addWidget(self.code_find_next)
        self.code_replace_btn = Button("Replace")
        self.code_replace_btn.clicked.connect(self._code_replace_current)
        find_buttons_layout.addWidget(self.code_replace_btn)
        self.code_replace_all_btn = Button("Replace all")
        self.code_replace_all_btn.clicked.connect(self._code_replace_all)
        find_buttons_layout.addWidget(self.code_replace_all_btn)
        find_layout.addWidget(find_buttons)
        find_row.setVisible(False)
        self._code_find_row = find_row
        right_layout.addWidget(find_row)

        # One editor. The open file name is shown above it, Save at right.
        file_row = QWidget()
        file_layout = QHBoxLayout(file_row)
        file_layout.setContentsMargins(0, 0, 0, 0)
        file_layout.setSpacing(6)
        self.code_file_label = ElidedLabel("No file open. Pick a file in the sidebar.")
        self.code_file_label.setFont(self.fonts["small"])
        self.code_file_label.setProperty("role", "muted")
        file_layout.addWidget(self.code_file_label, 1)
        file_layout.addWidget(self.code_save_btn)
        right_layout.addWidget(file_row)

        # Editor tabs (VS Code style). Buttons are created per open file.
        self.code_tabs_bar = QWidget()
        self.code_tabs_bar.setObjectName("codeTabsBar")
        self._code_tabs_layout = QHBoxLayout(self.code_tabs_bar)
        self._code_tabs_layout.setContentsMargins(0, 0, 0, 0)
        self._code_tabs_layout.setSpacing(2)
        self._code_tabs_layout.addStretch(1)
        self._code_tab_buttons = {}
        right_layout.addWidget(self.code_tabs_bar)

        self.code_editor = CodeEditor()
        self.code_editor.setObjectName("codeEditor")
        self.code_editor.setMinimumHeight(120)
        self.code_editor.setPlaceholderText("Pick a file in the explorer to edit it here.")
        self.code_editor.textChanged.connect(self._code_editor_changed)
        right_layout.addWidget(self.code_editor, 3)
        self.code_tabs = self.code_editor

        self._code_terminal_box = QWidget()
        _term_box_layout = QVBoxLayout(self._code_terminal_box)
        _term_box_layout.setContentsMargins(0, 0, 0, 0)
        _term_box_layout.setSpacing(6)

        term_head = FlowWidget(spacing=6, row_spacing=4)
        term_layout = term_head.flow
        term_layout.setContentsMargins(0, 0, 0, 0)
        term_label = QLabel("TERMINAL")
        term_label.setFont(self.fonts["tiny"])
        term_label.setProperty("role", "subtle")
        term_layout.addWidget(term_label)
        self.term_new_tab = Button("New tab")
        self.term_new_tab.clicked.connect(self._terminal_new_tab)
        term_layout.addWidget(self.term_new_tab)
        self.term_stop_btn = Button("Stop", kind="danger")
        self.term_stop_btn.setObjectName("danger")
        self.term_stop_btn.clicked.connect(self._terminal_stop_current)
        term_layout.addWidget(self.term_stop_btn)
        self.term_clear_btn = Button("Clear")
        self.term_clear_btn.clicked.connect(self._terminal_clear_current)
        term_layout.addWidget(self.term_clear_btn)
        _term_box_layout.addWidget(term_head)

        self.terminal_tabs = QTabWidget()
        self.terminal_tabs.setObjectName("terminalTabs")
        self.terminal_tabs.setMinimumHeight(50)
        self.terminal_tabs.setTabsClosable(True)
        self.terminal_tabs.tabCloseRequested.connect(self._terminal_close_tab)
        _term_box_layout.addWidget(self.terminal_tabs, 2)

        term_input_row = QWidget()
        input_layout = QHBoxLayout(term_input_row)
        input_layout.setContentsMargins(0, 0, 0, 0)
        prompt = QLabel("›")
        prompt.setFont(self.fonts["bold"])
        input_layout.addWidget(prompt)
        self.terminal_input = QLineEdit()
        self.terminal_input.setObjectName("contextSearch")
        self.terminal_input.setPlaceholderText(
            "Type a command, then Enter. Output appears in the terminal above."
        )
        self.terminal_input.returnPressed.connect(self._terminal_run_input)
        input_layout.addWidget(self.terminal_input, 1)
        self.terminal_run_btn = Button("Run")
        self.terminal_run_btn.clicked.connect(self._terminal_run_input)
        input_layout.addWidget(self.terminal_run_btn)
        _term_box_layout.addWidget(term_input_row)

        self.code_status = QLabel("Project tree ready.")
        self.code_status.setFont(self.fonts["tiny"])
        self.code_status.setProperty("role", "subtle")
        self.code_status.setVisible(False)
        right_layout.addWidget(self.code_status)

        self.code_splitter.addWidget(right)
        self.code_splitter.setSizes([940])
        root.addWidget(self.code_splitter, 1)

        # One named bar holds every tool. The old right sidebar tabs
        # (Outline, Tools, Problems) live here now.
        tools_row = FlowWidget(spacing=6, row_spacing=6)
        tools_row.setObjectName("codeToolsBar")
        self.code_tools_bar = tools_row
        tools_row_layout = tools_row.flow
        tools_row_layout.setContentsMargins(0, 0, 0, 0)
        bar_title = QLabel("CODE TOOLS")
        bar_title.setObjectName("codeToolsTitle")
        bar_title.setFont(self.fonts["tiny"])
        bar_title.setProperty("role", "subtle")
        bar_title.setToolTip("Find, terminal and code tools")
        tools_row_layout.addWidget(bar_title)
        self._code_find_btn = Button("Find", tool_tip="Show find and replace")
        self._code_find_btn.clicked.connect(self._toggle_code_find)
        tools_row_layout.addWidget(self._code_find_btn)
        self._code_terminal_btn = Button("Terminal", tool_tip="Show the terminal")
        self._code_terminal_btn.setCheckable(True)
        self._code_terminal_btn.clicked.connect(
            lambda _c=False: self._toggle_code_panel("Terminal")
        )
        tools_row_layout.addWidget(self._code_terminal_btn)
        self._code_outline_btn = Button("Outline", tool_tip="Show file symbols")
        self._code_outline_btn.setCheckable(True)
        self._code_outline_btn.clicked.connect(
            lambda _c=False: self._toggle_code_panel("Outline")
        )
        tools_row_layout.addWidget(self._code_outline_btn)
        self._code_tools_btn = Button("Tools", tool_tip="Show git tools and Ask JARVIS")
        self._code_tools_btn.setCheckable(True)
        self._code_tools_btn.clicked.connect(
            lambda _c=False: self._toggle_code_panel("Tools")
        )
        tools_row_layout.addWidget(self._code_tools_btn)
        self._code_problems_btn = Button("Problems", tool_tip="Show file problems")
        self._code_problems_btn.setCheckable(True)
        self._code_problems_btn.clicked.connect(
            lambda _c=False: self._toggle_code_panel("Problems")
        )
        tools_row_layout.addWidget(self._code_problems_btn)
        self.code_bottom_btn = Button(
            "Show", tool_tip="Expand the bottom panel"
        )
        self.code_bottom_btn.setAccessibleName("Expand bottom panel")
        self.code_bottom_btn.clicked.connect(self.toggle_code_bottom_panel)
        tools_row_layout.addWidget(self.code_bottom_btn)
        self._code_settings_btn = Button(
            "", kind="tertiary", icon_name="settings", colors=self.colors,
            tool_tip="Editor settings (font, tab size, wrap, auto save)",
        )
        self._code_settings_btn.setObjectName("iconButton")
        self._code_settings_btn.setFixedSize(30, 30)
        self._code_settings_btn.clicked.connect(self._code_editor_settings)
        tools_row_layout.addWidget(self._code_settings_btn)
        self._code_panel_buttons = {
            "Terminal": self._code_terminal_btn,
            "Outline": self._code_outline_btn,
            "Tools": self._code_tools_btn,
            "Problems": self._code_problems_btn,
        }
        self._code_panel_name = ""
        root.addWidget(tools_row)

        self._code_tools_tab_page = QWidget()
        self._code_tools_tab_layout = QVBoxLayout(self._code_tools_tab_page)
        self._code_tools_tab_layout.setContentsMargins(0, 0, 0, 0)
        self._code_tools_tab_layout.setSpacing(6)

        tools_box = QWidget()
        self._code_tools_box = tools_box
        tools_layout = QVBoxLayout(tools_box)
        tools_layout.setContentsMargins(0, 0, 0, 0)
        tools_layout.setSpacing(6)

        self.git_status_label = QPlainTextEdit()
        self.git_status_label.setObjectName("gitStatus")
        self.git_status_label.setReadOnly(True)
        self.git_status_label.setMaximumHeight(70)
        self.git_status_label.setPlainText("Git: not checked yet.")
        tools_layout.addWidget(self.git_status_label)

        git_row = FlowWidget(spacing=6, row_spacing=4)
        git_layout = git_row.flow
        git_layout.setContentsMargins(0, 0, 0, 0)
        self.git_refresh_btn = Button("Git status", tool_tip="Show real git status")
        self.git_refresh_btn.clicked.connect(lambda: self._refresh_git(prefer_diff=False))
        git_layout.addWidget(self.git_refresh_btn)
        self.git_diff_btn = Button("Show diff")
        self.git_diff_btn.clicked.connect(lambda: self._refresh_git(prefer_diff=True))
        git_layout.addWidget(self.git_diff_btn)
        self.git_stage_btn = Button("Stage all")
        self.git_stage_btn.clicked.connect(self._git_stage_all)
        git_layout.addWidget(self.git_stage_btn)
        self.git_unstage_btn = Button("Unstage all")
        self.git_unstage_btn.clicked.connect(self._git_unstage_all)
        git_layout.addWidget(self.git_unstage_btn)
        self.git_commit_btn = Button("Commit…")
        self.git_commit_btn.clicked.connect(self._git_commit_dialog)
        git_layout.addWidget(self.git_commit_btn)
        self.git_push_btn = Button("Push")
        self.git_push_btn.clicked.connect(lambda: self._git_push_pull(True))
        git_layout.addWidget(self.git_push_btn)
        self.git_pull_btn = Button("Pull")
        self.git_pull_btn.clicked.connect(lambda: self._git_push_pull(False))
        git_layout.addWidget(self.git_pull_btn)
        tools_layout.addWidget(git_row)

        ai_row = QWidget()
        ai_layout = QVBoxLayout(ai_row)
        ai_layout.setContentsMargins(0, 0, 0, 0)
        ai_layout.setSpacing(4)
        ai_title = QLabel("ASK JARVIS ABOUT CODE")
        ai_title.setFont(self.fonts["tiny"])
        ai_title.setProperty("role", "subtle")
        ai_layout.addWidget(ai_title)
        self.code_ai_input = QLineEdit()
        self.code_ai_input.setObjectName("codeAiInput")
        self.code_ai_input.setPlaceholderText(
            "Explain, fix, debug or change the open code… then press Enter"
        )
        self.code_ai_input.setClearButtonEnabled(True)
        self.code_ai_input.setMinimumWidth(80)
        self.code_ai_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.code_ai_input.returnPressed.connect(self._code_ai_send)
        ai_layout.addWidget(self.code_ai_input)
        ai_buttons = FlowWidget(spacing=6, row_spacing=4)
        ai_buttons_layout = ai_buttons.flow
        self.code_ai_btn = Button(
            "Ask", kind="ai", icon_name="sparkles", colors=self.colors,
            tool_tip="Send the question with the open file to JARVIS"
        )
        self.code_ai_btn.clicked.connect(self._code_ai_send)
        ai_buttons_layout.addWidget(self.code_ai_btn)
        self.code_ai_apply_btn = Button("Apply reply to file", tool_tip="Replace the open file with the last code reply from JARVIS")
        self.code_ai_apply_btn.clicked.connect(self._code_ai_apply)
        ai_buttons_layout.addWidget(self.code_ai_apply_btn)
        ai_layout.addWidget(ai_buttons)
        tools_layout.addWidget(ai_row)

        self.code_ai_reply = QPlainTextEdit()
        self.code_ai_reply.setObjectName("codeAiReply")
        self.code_ai_reply.setReadOnly(True)
        self.code_ai_reply.setMaximumHeight(84)
        self.code_ai_reply.setPlaceholderText(
            "JARVIS code replies appear here."
        )
        tools_layout.addWidget(self.code_ai_reply)
        tools_box.setVisible(True)
        self._code_tools_tab_layout.addWidget(tools_box, 1)
        self._code_tools_box = tools_box

        # One bottom panel. The CODE TOOLS bar chooses a page; the tab
        # widget's own tab strip stays hidden.
        self.code_bottom_tabs = QTabWidget()
        self.code_bottom_tabs.setObjectName("codeBottomTabs")
        self.code_bottom_tabs.tabBar().setVisible(False)
        self.code_bottom_tabs.addTab(self._code_terminal_box, "Terminal")
        self._code_bottom_last_panel = "Terminal"
        self.code_outline = QTreeWidget()
        self.code_outline.setObjectName("codeOutline")
        self.code_outline.setHeaderHidden(True)
        self.code_outline.itemClicked.connect(self._code_outline_clicked)
        self.code_bottom_tabs.addTab(self.code_outline, "Outline")
        self.code_bottom_tabs.addTab(self._code_tools_tab_page, "Tools")
        self.code_problems = QPlainTextEdit()
        self.code_problems.setObjectName("codeProblems")
        self.code_problems.setReadOnly(True)
        self.code_problems.setPlainText("Open a file to check for problems.")
        self.code_bottom_tabs.addTab(self.code_problems, "Problems")
        # Legacy name kept for older callers.
        self.code_rightbar_tabs = self.code_bottom_tabs
        self.code_rightbar = None
        self.code_bottom_panel = QWidget()
        self.code_bottom_panel.setObjectName("codeBottomPanel")
        bottom_panel_layout = QVBoxLayout(self.code_bottom_panel)
        bottom_panel_layout.setContentsMargins(0, 0, 0, 0)
        bottom_panel_layout.setSpacing(0)
        bottom_panel_layout.addWidget(self.code_bottom_tabs)
        self.code_bottom_splitter = ResizeSplitter(Qt.Vertical)
        self.code_bottom_splitter.setObjectName("codeBottomSplitter")
        self.code_bottom_splitter.setChildrenCollapsible(False)
        self.code_bottom_splitter.setHandleWidth(8)
        self.code_bottom_splitter.setOpaqueResize(True)
        self.code_bottom_splitter.addWidget(editor_pane)
        self.code_bottom_splitter.addWidget(self.code_bottom_panel)
        self.code_bottom_splitter.setStretchFactor(0, 1)
        self.code_bottom_splitter.setStretchFactor(1, 0)
        self._mark_resize_handle(
            self.code_bottom_splitter, 1, "Drag to resize the bottom bar"
        )
        self.code_bottom_splitter.splitterMoved.connect(
            self._on_code_bottom_splitter_moved
        )
        outer_right_layout.addWidget(self.code_bottom_splitter, 1)
        self.code_bottom_tabs.setVisible(False)
        self.code_bottom_panel.setVisible(False)
        self._apply_code_tools_height()
        self._apply_code_tools_bar()
        self._sync_code_bottom_button()

        self._code_autosave_timer = QTimer(self)
        self._code_autosave_timer.setSingleShot(True)
        self._code_autosave_timer.setInterval(1200)
        self._code_autosave_timer.timeout.connect(self._code_autosave_now)
        self._apply_editor_prefs()
        self._install_code_shortcuts()

        layout.addWidget(panel)
        self.code_studio = panel
        self._terminal_seq = 0
        self._terminal_new_tab()

    # ---------- file tree ----------

    def _project_root(self):
        root = getattr(self, "_code_root", None)
        if isinstance(root, Path) and str(root).strip():
            return root
        return PROJECT_ROOT

    SKIP_TREE_DIRS = {
        ".git", "__pycache__", ".venv", "venv", "node_modules",
        ".jarvis_backups", ".cloud-attachments", ".freebuff",
        "voice_notes", ".pytest_cache", ".mypy_cache", "dist", "build",
    }

    def _change_code_root(self):
        from PySide6.QtWidgets import QFileDialog
        start = str(self._project_root())
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose folder to work on", start
        )
        if not chosen:
            return
        path = Path(chosen)
        if not path.is_dir():
            return
        self._code_root = path
        try:
            self.prefs.set("code_root", str(path))
        except Exception:
            pass
        if hasattr(self, "code_project_label"):
            self.code_project_label.setText(f"Project: {path.name or path}")
            self.code_project_label.setVisible(True)
        if hasattr(self, "sidebar_project_label"):
            self.sidebar_project_label.setText(path.name or str(path))
            self.sidebar_project_label.setToolTip(str(path))
        self._refresh_file_tree()

    def _refresh_file_tree(self):
        if not hasattr(self, "file_tree"):
            return
        query = self.code_search.text().strip().lower()
        self.file_tree.blockSignals(True)
        self.file_tree.clear()
        root_path = self._project_root()
        root = QTreeWidgetItem(self.file_tree, [root_path.name or str(root_path)])
        root.setData(0, Qt.UserRole, str(root_path))
        root.setData(0, Qt.UserRole + 1, True)
        root.setIcon(0, ds_icon("folder", self.colors, 16))
        try:
            self._fill_tree(root, root_path, query, depth=0)
        except OSError:
            pass
        root.setExpanded(True)
        self.file_tree.blockSignals(False)
        self._highlight_active_tree_item()
        if hasattr(self, "code_status"):
            self.code_status.setText(
                f"Files under {root_path}"
                + (f" · filter: {query}" if query else "")
            )

    def _tree_item(self, parent, entry, loaded=False):
        item = QTreeWidgetItem(parent, [entry.name])
        item.setData(0, Qt.UserRole, str(entry))
        item.setToolTip(0, str(entry))
        item.setData(0, Qt.UserRole + 1, bool(loaded))
        if entry.is_dir():
            item.setIcon(0, ds_icon("folder", self.colors, 16))
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        else:
            item.setIcon(0, file_icon(entry.name, self.colors, 16))
        return item

    def _fill_tree(self, parent, folder, query, depth):
        if depth > 4:
            return
        try:
            entries = sorted(
                folder.iterdir(),
                key=lambda p: (not p.is_dir(), p.name.lower()),
            )
        except OSError:
            return
        for entry in entries:
            if entry.name in self.SKIP_TREE_DIRS:
                continue
            if query and query in entry.name.lower():
                # A matching name is always shown, with its children.
                item = self._tree_item(parent, entry)
                if entry.is_dir():
                    self._fill_tree(item, entry, query, depth + 1)
                    item.setData(0, Qt.UserRole + 1, True)
                    item.setExpanded(True)
                continue
            if entry.is_dir():
                if not query:
                    # Lazy: one level now, children when the user expands.
                    self._tree_item(parent, entry, loaded=False)
                    continue
                # Filter: keep this folder only if something matches below.
                item = self._tree_item(parent, entry)
                self._fill_tree(item, entry, query, depth + 1)
                if item.childCount() == 0:
                    parent.removeChild(item)
                else:
                    item.setData(0, Qt.UserRole + 1, True)
                    item.setExpanded(True)
                continue
            if not query or query in entry.name.lower():
                self._tree_item(parent, entry)

    def _code_tree_expanded(self, item):
        if item is None or item.data(0, Qt.UserRole + 1):
            return
        raw = item.data(0, Qt.UserRole)
        if not raw:
            return
        folder = Path(str(raw))
        if not folder.is_dir():
            return
        item.setData(0, Qt.UserRole + 1, True)
        self.file_tree.blockSignals(True)
        item.takeChildren()
        self._fill_tree(item, folder, "", depth=1)
        self.file_tree.blockSignals(False)

    def _highlight_active_tree_item(self):
        if not hasattr(self, "file_tree"):
            return
        active = getattr(self, "_code_active", None)
        if not active:
            return
        root_path = self._project_root().resolve()
        try:
            parts = Path(active).resolve().relative_to(root_path).parts
        except ValueError:
            return
        item = self.file_tree.topLevelItem(0)
        if item is None:
            return
        for index, part in enumerate(parts):
            child = None
            for i in range(item.childCount()):
                candidate = item.child(i)
                if Path(str(candidate.data(0, Qt.UserRole))).name == part:
                    child = candidate
                    break
            if child is None:
                return
            item = child
            if index < len(parts) - 1:
                item.setExpanded(True)
        self.file_tree.setCurrentItem(item)
        self.file_tree.scrollToItem(item)

    def _code_open_tree_item(self, item, _column):
        path = item.data(0, Qt.UserRole)
        if not path:
            return
        target = Path(str(path))
        if target.is_dir():
            item.setExpanded(not item.isExpanded())
            return
        self._code_open_file(target)

    def _code_tree_menu(self, position):
        item = self.file_tree.itemAt(position)
        if item is None:
            return
        raw = item.data(0, Qt.UserRole)
        if not raw:
            return
        target = Path(str(raw))
        menu = QMenu(self)
        if target.is_file():
            menu.addAction("Open", lambda: self._code_open_file(target))
            menu.addAction("Open in system editor", lambda: self._open_run_file(str(target)))
        menu.addAction("Rename…", lambda: self._code_rename(target))
        menu.addAction("Delete", lambda: self._code_delete(target))
        menu.exec(self.file_tree.viewport().mapToGlobal(position))

    def _code_new_file(self):
        name, ok = QInputDialog.getText(
            self, "New file", "File name (in project root):", text="new_file.txt"
        )
        if not ok or not name.strip():
            return
        target = self._project_root() / name.strip()
        if target.exists():
            self._set_activity("That file already exists")
            return
        try:
            target.write_text("", encoding="utf-8")
        except OSError as error:
            self._show_error(f"I could not create the file. {error}")
            return
        self._refresh_file_tree()
        self._code_open_file(target)
        self._set_activity(f"Created {target.name}")

    def _code_new_folder(self):
        name, ok = QInputDialog.getText(
            self, "New folder", "Folder name (in project root):", text="new_folder"
        )
        if not ok or not name.strip():
            return
        target = self._project_root() / name.strip()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._show_error(f"I could not create the folder. {error}")
            return
        self._refresh_file_tree()
        self._set_activity(f"Created folder {target.name}")

    def _code_rename(self, target):
        name, ok = QInputDialog.getText(
            self, "Rename", "New name:", text=target.name
        )
        if not ok or not name.strip():
            return
        dest = target.parent / name.strip()
        try:
            target.rename(dest)
        except OSError as error:
            self._show_error(f"I could not rename that. {error}")
            return
        self._refresh_file_tree()
        self._set_activity(f"Renamed to {dest.name}")

    def _code_delete(self, target):
        answer = QMessageBox.question(
            self,
            "Delete",
            f"Delete {target.name}?\nThis cannot be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            if target.is_dir():
                import shutil

                shutil.rmtree(target)
            else:
                target.unlink()
        except OSError as error:
            self._show_error(f"I could not delete that. {error}")
            return
        self._refresh_file_tree()
        self._set_activity(f"Deleted {target.name}")

    # ---------- editor tabs ----------

    def _toggle_code_find(self):
        row = getattr(self, "_code_find_row", None)
        if row is not None:
            row.setVisible(not row.isVisible())
            if row.isVisible() and hasattr(self, "code_find"):
                self.code_find.setFocus()

    def _code_panel_index(self, title):
        tabs = getattr(self, "code_bottom_tabs", None)
        if tabs is None:
            return -1
        for index in range(tabs.count()):
            if tabs.tabText(index).strip().lower() == title.strip().lower():
                return index
        return -1

    def _code_bottom_is_visible(self):
        panel = getattr(self, "code_bottom_panel", None)
        if panel is not None:
            return panel.isVisible()
        tabs = getattr(self, "code_bottom_tabs", None)
        return bool(tabs is not None and tabs.isVisible())

    def _focus_code_panel(self, title):
        focus = {
            "Terminal": getattr(self, "terminal_input", None),
            "Outline": getattr(self, "code_outline", None),
            "Problems": getattr(self, "code_problems", None),
            "Tools": getattr(self, "code_ai_input", None),
        }.get(title)
        if focus is not None:
            try:
                focus.setFocus()
            except RuntimeError:
                pass

    def _sync_code_bottom_button(self):
        button = getattr(self, "code_bottom_btn", None)
        if button is None:
            return
        visible = self._code_bottom_is_visible()
        button.setText("Hide" if visible else "Show")
        button.setToolTip(
            "Collapse the bottom panel" if visible else "Expand the bottom panel"
        )
        button.setAccessibleName(
            "Collapse bottom panel" if visible else "Expand bottom panel"
        )

    def _code_show_panel(self, title):
        tabs = getattr(self, "code_bottom_tabs", None)
        index = self._code_panel_index(title)
        if tabs is None or index < 0:
            return
        was_visible = self._code_bottom_is_visible()
        tabs.setCurrentIndex(index)
        panel = getattr(self, "code_bottom_panel", None)
        if panel is not None:
            panel.setVisible(True)
        tabs.setVisible(True)
        self._code_panel_name = title
        self._code_bottom_last_panel = title
        for name, button in getattr(self, "_code_panel_buttons", {}).items():
            button.setChecked(name == title)
        self._apply_code_tools_height()
        if not was_visible:
            QTimer.singleShot(0, self._apply_code_tools_height)
        self._sync_code_bottom_button()
        self._focus_code_panel(title)

    def _collapse_code_bottom_panel(self):
        tabs = getattr(self, "code_bottom_tabs", None)
        panel = getattr(self, "code_bottom_panel", None)
        if tabs is None or not self._code_bottom_is_visible():
            return False
        if self._code_panel_name:
            self._code_bottom_last_panel = self._code_panel_name
        if panel is not None and panel.height() >= self.CODE_BOTTOM_MIN_HEIGHT:
            height = max(
                self.CODE_BOTTOM_MIN_HEIGHT,
                min(self.CODE_BOTTOM_MAX_HEIGHT, int(panel.height())),
            )
            self.prefs.set("code_tools_height", height)
        if panel is not None:
            panel.setVisible(False)
        tabs.setVisible(False)
        self._code_panel_name = ""
        for button in getattr(self, "_code_panel_buttons", {}).values():
            button.setChecked(False)
        self._sync_code_bottom_button()
        return True

    def _expand_code_bottom_panel(self, title=None):
        tabs = getattr(self, "code_bottom_tabs", None)
        if tabs is None:
            return False
        title = title or getattr(self, "_code_bottom_last_panel", "Terminal")
        if self._code_panel_index(title) < 0:
            title = "Terminal"
        index = self._code_panel_index(title)
        if index < 0:
            return False
        tabs.setCurrentIndex(index)
        panel = getattr(self, "code_bottom_panel", None)
        if panel is not None:
            panel.setVisible(True)
        tabs.setVisible(True)
        self._code_panel_name = title
        self._code_bottom_last_panel = title
        for name, button in getattr(self, "_code_panel_buttons", {}).items():
            button.setChecked(name == title)
        self._apply_code_tools_height()
        QTimer.singleShot(0, self._apply_code_tools_height)
        self._sync_code_bottom_button()
        self._focus_code_panel(title)
        return True

    def toggle_code_bottom_panel(self):
        if self._code_bottom_is_visible():
            self._collapse_code_bottom_panel()
        else:
            self._expand_code_bottom_panel()

    def _toggle_code_panel(self, title):
        tabs = getattr(self, "code_bottom_tabs", None)
        if tabs is None:
            return
        if tabs.isVisible() and self._code_panel_name == title:
            self._collapse_code_bottom_panel()
            return
        self._code_show_panel(title)

    def _apply_code_tools_bar(self):
        bar = getattr(self, "code_tools_bar", None)
        if bar is not None:
            bar.setVisible(bool(self.prefs.get("code_tools_bar", True)))

    def _apply_code_tools_height(self):
        tabs = getattr(self, "code_bottom_tabs", None)
        if tabs is None:
            return
        height = int(self.prefs.get("code_tools_height", 190) or 190)
        height = max(
            self.CODE_BOTTOM_MIN_HEIGHT,
            min(self.CODE_BOTTOM_MAX_HEIGHT, height),
        )
        tabs.setMinimumHeight(0)
        tabs.setMaximumHeight(height)
        panel = getattr(self, "code_bottom_panel", None)
        if panel is not None:
            panel.setMinimumHeight(self.CODE_BOTTOM_MIN_HEIGHT)
            panel.setMaximumHeight(self.CODE_BOTTOM_MAX_HEIGHT)
        splitter = getattr(self, "code_bottom_splitter", None)
        if splitter is None or panel is None or not self._code_bottom_is_visible():
            return
        total = splitter.height()
        if total <= 0:
            return
        handle = splitter.handleWidth()
        max_bottom = max(
            self.CODE_BOTTOM_MIN_HEIGHT,
            total - handle - 120,
        )
        target = max(
            self.CODE_BOTTOM_MIN_HEIGHT,
            min(self.CODE_BOTTOM_MAX_HEIGHT, height, max_bottom),
        )
        top = max(120, total - handle - target)
        self._code_bottom_syncing = True
        try:
            splitter.setSizes([top, target])
        finally:
            self._code_bottom_syncing = False

    def _on_code_bottom_splitter_moved(self, _pos, _index):
        if getattr(self, "_code_bottom_syncing", False):
            return
        panel = getattr(self, "code_bottom_panel", None)
        if panel is None or not panel.isVisible():
            return
        height = max(
            self.CODE_BOTTOM_MIN_HEIGHT,
            min(self.CODE_BOTTOM_MAX_HEIGHT, int(panel.height())),
        )
        self.prefs.set("code_tools_height", height)
        tabs = getattr(self, "code_bottom_tabs", None)
        if tabs is not None:
            tabs.setMaximumHeight(height)

    def _toggle_code_terminal(self):
        self._toggle_code_panel("Terminal")

    def _toggle_code_tools(self):
        self._toggle_code_panel("Tools")

    # ---------- VS Code keys, quick open, command palette ----------

    def _in_code_mode(self):
        return getattr(self, "_workspace_mode", "Chat") == "Code"

    def _new_from_shortcut(self):
        if self._in_code_mode():
            self._code_new_file()
        else:
            self.new_conversation()

    def _apply_editor_prefs(self):
        values = self.prefs.get("code_editor") or {}
        editor = getattr(self, "code_editor", None)
        if editor is not None:
            editor.apply_settings(values)

    def _code_editor_settings(self):
        if not hasattr(self, "code_editor"):
            return
        values = self.prefs.get("code_editor") or {}
        dialog = CodeSettingsDialog(values, self.colors, self.fonts, self)
        if not dialog.exec():
            return
        values = dialog.values()
        self.prefs.set("code_editor", values)
        self.code_editor.apply_settings(values)
        self._set_activity("Editor settings saved.")

    def _code_autosave_now(self):
        values = self.prefs.get("code_editor") or {}
        if values.get("auto_save") and self._code_dirty:
            self._code_save_all()

    def _install_code_shortcuts(self):
        """The common VS Code keys, guarded to the Code workspace."""
        self._code_shortcuts = []

        def bind(sequence, handler, guard=None):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(
                lambda: handler() if (guard is None or guard()) else None
            )
            self._code_shortcuts.append(shortcut)

        code = self._in_code_mode
        editor = self.code_editor.hasFocus

        bind("Ctrl+S", self._code_save_active, code)
        bind("Ctrl+Shift+S", self._code_save_all, code)
        bind("Ctrl+W", self._code_close_active_tab, code)
        bind("Ctrl+Tab", lambda: self._code_step_tab(1), code)
        bind("Ctrl+Shift+Tab", lambda: self._code_step_tab(-1), code)
        bind("Ctrl+P", self._code_quick_open, code)
        bind("Ctrl+Shift+P", self._code_command_palette, code)
        bind("Ctrl+Shift+E", self._code_focus_explorer)
        bind("Ctrl+B", self.toggle_sidebar)
        bind("Ctrl+G", self._code_go_to_line, code)
        bind("Ctrl+Shift+G", self._toggle_code_tools, code)
        bind("Ctrl+Shift+O", self._code_show_outline, code)
        bind("Ctrl+Shift+M", self._code_show_problems, code)
        bind(QKeySequence(Qt.CTRL | Qt.Key_QuoteLeft), self._toggle_code_terminal, code)
        bind(QKeySequence(Qt.CTRL | Qt.Key_J), self._toggle_code_terminal, code)
        bind("F3", self._code_find_next, code)
        bind("Shift+F3", self._code_find_previous, code)
        bind(
            "Ctrl+F", lambda: self._open_code_find(False),
            lambda: code() and editor(),
        )
        bind(
            "Ctrl+H", lambda: self._open_code_find(True),
            lambda: code() and editor(),
        )

    def _code_quick_open(self):
        items = [
            {"label": relative, "hint": "", "data": relative}
            for relative in self._project_files()
        ]
        dialog = QuickPickDialog(
            "Quick open", items, self.colors, self.fonts,
            "Type a file name…", self,
        )
        if dialog.exec() and dialog.chosen():
            self._code_open_file(self._project_root() / str(dialog.chosen()))

    def _code_command_palette(self):
        commands = self._code_commands()
        items = [
            {"label": title, "hint": hint, "data": action}
            for title, hint, action in commands
        ]
        dialog = QuickPickDialog(
            "Command palette", items, self.colors, self.fonts,
            "Type a command…", self,
        )
        if dialog.exec() and callable(dialog.chosen()):
            dialog.chosen()()

    def _code_commands(self):
        return [
            ("File: New File", "Ctrl+N", self._code_new_file),
            ("File: New Folder", "", self._code_new_folder),
            ("File: Save", "Ctrl+S", self._code_save_active),
            ("File: Save All", "Ctrl+Shift+S", self._code_save_all),
            ("File: Quick Open", "Ctrl+P", self._code_quick_open),
            ("File: Close Editor", "Ctrl+W", self._code_close_active_tab),
            ("File: Refresh Explorer", "", self._refresh_file_tree),
            ("Edit: Find", "Ctrl+F", lambda: self._open_code_find(False)),
            ("Edit: Replace", "Ctrl+H", lambda: self._open_code_find(True)),
            ("Edit: Go to Line", "Ctrl+G", self._code_go_to_line),
            ("Edit: Toggle Comment", "Ctrl+/", self.code_editor.toggle_comment),
            ("View: Explorer", "Ctrl+Shift+E", self._code_focus_explorer),
            ("View: Toggle Sidebar", "Ctrl+B", self.toggle_sidebar),
            ("View: Toggle Terminal", "Ctrl+`", self._toggle_code_terminal),
            ("View: Problems", "Ctrl+Shift+M", self._code_show_problems),
            ("View: Outline", "Ctrl+Shift+O", self._code_show_outline),
            ("Git: Show Changes", "", lambda: self._refresh_git(prefer_diff=True)),
            ("Git: Show Status", "", lambda: self._refresh_git(prefer_diff=False)),
            ("Code: Editor Settings", "", self._code_editor_settings),
            ("Help: Keyboard Shortcuts", "", self._code_show_shortcuts),
        ]

    def _project_files(self, limit=4000):
        root = self._project_root()
        skip = set(self.SKIP_TREE_DIRS) | {"models"}
        found = []

        for folder, folders, files in os.walk(root):
            folders[:] = sorted(name for name in folders if name not in skip)
            for name in sorted(files):
                path = Path(folder) / name
                try:
                    found.append(path.relative_to(root).as_posix())
                except ValueError:
                    continue
                if len(found) >= limit:
                    return found

        return found

    def _code_step_tab(self, step):
        if not self._code_open:
            return
        try:
            index = self._code_open.index(self._code_active)
        except ValueError:
            index = 0
        self._show_code_file(self._code_open[(index + step) % len(self._code_open)])

    def _code_close_active_tab(self):
        active = getattr(self, "_code_active", None)
        if active in self._code_open:
            self._code_close_tab(self._code_open.index(active))

    def _code_focus_explorer(self):
        if not self._in_code_mode():
            self._set_workspace_mode("Code")
        if getattr(self, "_sidebar_collapsed", False):
            self.toggle_sidebar()
        self.file_tree.setFocus()

    def _code_show_rightbar_tab(self, name):
        # Kept for shortcuts. The old right sidebar is now the bottom
        # panel that the CODE TOOLS bar controls.
        titles = {
            "outline": "Outline",
            "tools": "Tools",
            "problems": "Problems",
            "terminal": "Terminal",
        }
        title = titles.get(str(name).strip().lower())
        if title is not None:
            self._code_show_panel(title)

    def _code_show_problems(self):
        self._code_show_rightbar_tab("problems")

    def _code_show_outline(self):
        self._code_show_rightbar_tab("outline")

    def _open_code_find(self, replace=False):
        row = getattr(self, "_code_find_row", None)
        if row is None:
            return
        row.setVisible(True)
        target = self.code_find_replace if replace else self.code_find
        target.setFocus()
        target.selectAll()

    def _code_find_previous(self):
        editor = self._editor_for(self._code_active) if self._code_active else None
        needle = self.code_find.text()
        if not needle:
            self._open_code_find(False)
            return
        if editor is None:
            self._set_activity("Open a file to search in it.")
            return
        found = editor.find(needle, QPlainTextEdit.FindBackward)
        self._set_activity("Found." if found else "Text not found in this file.")
        editor.setFocus()

    def _code_go_to_line(self):
        if not self._code_active:
            self._set_activity("Open a file first.")
            return
        last = max(1, self.code_editor.blockCount())
        line, ok = QInputDialog.getInt(
            self, "Go to line", "Line number:", 1, 1, last, 1
        )
        if not ok:
            return
        cursor = QTextCursor(
            self.code_editor.document().findBlockByNumber(line - 1)
        )
        self.code_editor.setTextCursor(cursor)
        self.code_editor.centerCursor()
        self.code_editor.setFocus()

    def _code_show_shortcuts(self):
        QMessageBox.information(
            self,
            "Code Studio shortcuts",
            "Ctrl+P            Quick open file\n"
            "Ctrl+Shift+P      Command palette\n"
            "Ctrl+Shift+E      Explorer\n"
            "Ctrl+B            Toggle sidebar\n"
            "Ctrl+S            Save\n"
            "Ctrl+Shift+S      Save all\n"
            "Ctrl+W            Close editor\n"
            "Ctrl+Tab          Next editor\n"
            "Ctrl+Shift+Tab    Previous editor\n"
            "Ctrl+F / Ctrl+H   Find / replace\n"
            "F3 / Shift+F3     Find next / previous\n"
            "Ctrl+G            Go to line\n"
            "Ctrl+/            Toggle comment\n"
            "Alt+Up / Down     Move line\n"
            "Shift+Alt+Up/Down Duplicate line\n"
            "Ctrl+Shift+K      Delete line\n"
            "Ctrl+` / Ctrl+J   Terminal\n"
            "Ctrl+Shift+G      Git tools\n"
            "Ctrl+Shift+M      Problems\n"
            "Ctrl+Shift+O      Outline\n"
            "Ctrl+N            New file in Code\n"
            "Ctrl+,            JARVIS settings",
        )

    def _flush_code_editor(self):
        """Save the editor text into memory when switching files."""
        editor = getattr(self, "code_editor", None)
        current = getattr(self, "_code_active", None)
        if editor is not None and current:
            self._code_buffers[current] = editor.toPlainText()
            if current in self._code_saved and editor.toPlainText() != self._code_saved[current]:
                self._code_dirty.add(current)
            elif current in self._code_saved:
                self._code_dirty.discard(current)

    def _code_open_file(self, target):
        target = Path(target)
        if target.suffix.lower() not in self.TEXT_EXTENSIONS and target.suffix:
            self._open_run_file(str(target))
            return
        key = str(target)
        if key in self._code_open:
            self._show_code_file(key)
            return
        # Switching files: keep unsaved text of the current file.
        self._flush_code_editor()
        try:
            if target.stat().st_size > self.MAX_EDITOR_BYTES:
                self._set_activity("File too large for the editor; opened in system editor")
                self._open_run_file(str(target))
                return
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            self._show_error(f"I could not open that file. {error}")
            return

        self._code_buffers[key] = text
        self._code_saved[key] = text
        self._code_open.append(key)
        self._show_code_file(key)
        self._set_activity(f"Opened {target.name}")

    def _show_code_file(self, key):
        """Show one open file in the single editor (VS Code tabs)."""
        editor = self.code_editor
        self._flush_code_editor()
        text = self._code_buffers.get(key, "")
        self._code_suppress = True
        editor.setProperty("path", key)
        editor.setPlainText(text)
        self._code_suppress = False
        self._code_active = key
        name = Path(key).name
        if key in self._code_dirty:
            name = "\u25cf " + name
        self.code_file_label.setText(name + "  \u00b7  " + key)
        self._highlight_active_tree_item()
        self._refresh_code_tabs()
        self._refresh_code_outline()
        self._refresh_code_problems()

    # ---------- VS Code right sidebar helpers ----------

    def _refresh_code_tabs(self):
        """Rebuild editor tab buttons from _code_open (real open files)."""
        bar = getattr(self, "_code_tabs_layout", None)
        if bar is None:
            return
        buttons = getattr(self, "_code_tab_buttons", {})
        for path, btn in list(buttons.items()):
            if path not in self._code_open:
                btn.deleteLater()
                buttons.pop(path, None)
        active = getattr(self, "_code_active", None)
        for path in self._code_open:
            name = Path(path).name
            if path in self._code_dirty:
                name = "\u25cf " + name
            btn = buttons.get(path)
            if btn is None:
                btn = ElidedButton()
                btn.setObjectName("codeTabButton")
                btn.setMinimumWidth(44)
                btn.setMinimumHeight(design_tokens.CONTROL_HEIGHT)
                btn.setMaximumWidth(180)
                btn.setCheckable(True)
                btn.setCursor(Qt.PointingHandCursor)
                btn.setFocusPolicy(Qt.StrongFocus)
                btn.setToolTip(path)
                layout = bar
                # insert before the stretch (last item)
                idx = layout.count() - 1
                layout.insertWidget(idx, btn)
                btn.clicked.connect(
                    lambda _c=False, pp=path: self._show_code_file(pp)
                )
                buttons[path] = btn
            btn.setText(name)
            btn.setIcon(file_icon(name, self.colors, 14))
            btn.setIconSize(QSize(14, 14))
            btn.blockSignals(True)
            btn.setChecked(path == active)
            btn.blockSignals(False)
            btn.setProperty("active", "true" if path == active else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.update()

    def _refresh_code_outline(self):
        """Outline = real def/class/func lines in the open Python-ish file."""
        tree = getattr(self, "code_outline", None)
        if tree is None:
            return
        active = getattr(self, "_code_active", None)
        tree.clear()
        if not active:
            QTreeWidgetItem(tree, ["No file open"])
            return
        text = self._code_buffers.get(active, "")
        lines = text.splitlines()
        import re as _re
        pat = _re.compile(r"^(\s*)(class|def|async def)\s+([A-Za-z_]\w*)")
        found = 0
        for i, line in enumerate(lines, 1):
            m = pat.match(line)
            if not m:
                continue
            kind = m.group(2)
            name = m.group(3)
            item = QTreeWidgetItem(tree, [f"{name}  ({kind})"])
            item.setData(0, Qt.UserRole, i)
            item.setToolTip(0, f"Line {i}")
            found += 1
        if not found:
            QTreeWidgetItem(tree, ["No outline in this file"])

    def _code_outline_clicked(self, item, _col):
        line_no = item.data(0, Qt.UserRole)
        if not line_no:
            return
        editor = getattr(self, "code_editor", None)
        if editor is None:
            return
        block = editor.document().findBlockByNumber(int(line_no) - 1)
        cursor = editor.textCursor()
        cursor.setPosition(block.position())
        editor.setTextCursor(cursor)
        editor.centerCursor()
        editor.setFocus()

    def _refresh_code_problems(self):
        """Problems = real Python syntax errors (compile) in the open file."""
        box = getattr(self, "code_problems", None)
        if box is None:
            return
        active = getattr(self, "_code_active", None)
        if not active:
            box.setPlainText("Open a file to check for problems.")
            return
        if Path(active).suffix.lower() != ".py":
            box.setPlainText("No problems check for this file type.")
            return
        text = self._code_buffers.get(active, "")
        try:
            compile(text, active, "exec")
        except SyntaxError as e:
            box.setPlainText(f"Line {e.lineno}: {e.msg}")
            tabs = getattr(self, "code_rightbar_tabs", None)
            # keep current tab; user switches to Problems to see it
            return
        box.setPlainText("No problems found.")

    def _code_editor_changed(self, *args):
        if self._code_suppress:
            return
        path = getattr(self, "_code_active", None)
        if not path:
            return
        self._code_buffers[path] = self.code_editor.toPlainText()
        self._refresh_code_tabs()
        self._refresh_code_problems()
        self._refresh_code_outline()
        if self.code_editor.toPlainText() == self._code_saved.get(path):
            self._code_dirty.discard(path)
        else:
            self._code_dirty.add(path)
        self._code_update_tab_title(path)
        values = self.prefs.get("code_editor") or {}
        if values.get("auto_save") and hasattr(self, "_code_autosave_timer"):
            self._code_autosave_timer.start()

    def _code_update_tab_title(self, path):
        # No tabs any more. The file name line above the editor is the title.
        if path != getattr(self, "_code_active", None):
            return
        name = Path(path).name
        if path in self._code_dirty:
            name = "\u25cf " + name
        self.code_file_label.setText(name + "  \u00b7  " + path)

    def _code_tab_changed(self, index):
        # Legacy name. Tabs are gone; switching files goes through
        # _show_code_file. Keep this safe for old callers.
        if index < 0 or index >= len(self._code_open):
            return
        self._show_code_file(self._code_open[index])

    def _code_close_tab(self, index):
        if index < 0 or index >= len(self._code_open):
            return
        path = self._code_open[index]
        if path in self._code_dirty:
            answer = QMessageBox.question(
                self,
                "Unsaved changes",
                f"Close {Path(path).name} without saving?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        del self._code_open[index]
        self._code_buffers.pop(path, None)
        self._code_saved.pop(path, None)
        self._code_dirty.discard(path)
        if self._code_active == path:
            self._code_suppress = True
            self.code_editor.clear()
            self._code_suppress = False
            self._code_active = None
            self.code_file_label.setText("No file open. Pick a file in the sidebar.")
            if self._code_open:
                self._show_code_file(self._code_open[0])
        self._highlight_active_tree_item()
        self._refresh_code_tabs()
        self._refresh_code_outline()
        self._refresh_code_problems()

    def _code_save_active(self):
        if not self._code_active:
            self._set_activity("No file is open in Code Studio")
            return
        editor = self._editor_for(self._code_active)
        if editor is None:
            return
        try:
            Path(self._code_active).write_text(editor.toPlainText(), encoding="utf-8")
        except OSError as error:
            self._show_error(f"I could not save that file. {error}")
            return
        self._code_buffers[self._code_active] = editor.toPlainText()
        self._code_saved[self._code_active] = editor.toPlainText()
        self._code_dirty.discard(self._code_active)
        self._code_update_tab_title(self._code_active)
        self._refresh_code_tabs()
        self._refresh_code_problems()
        self._set_activity(f"Saved {Path(self._code_active).name}")

    def _code_save_all(self):
        saved = 0
        self._flush_code_editor()
        for path in list(self._code_open):
            if path not in self._code_dirty:
                continue
            text = self._code_buffers.get(path)
            if text is None:
                continue
            try:
                Path(path).write_text(text, encoding="utf-8")
            except OSError as error:
                self._show_error(f"I could not save that file. {error}")
                continue
            self._code_saved[path] = text
            self._code_dirty.discard(path)
            self._code_update_tab_title(path)
            saved += 1
        self._refresh_code_tabs()
        self._set_activity(
            f"Saved {saved} file(s)" if saved else "No unsaved files"
        )

    def _code_ai_send(self):
        question = self.code_ai_input.text().strip()
        if not question:
            return
        if self.busy:
            self._set_activity("JARVIS is busy. Try again when ready.")
            return
        self._code_last_ai_question = question
        context = ""
        if self._code_active:
            editor = self._editor_for(self._code_active)
            if editor is not None:
                context = editor.toPlainText()[:6000]
        prompt = (
            f"[Code Studio]\n"
            f"Project: {self._project_root()}\n"
            f"Open file: {self._code_active or 'none'}\n"
        )
        if context:
            prompt += f"\n--- open file ---\n{context}\n--- end ---\n"
        prompt += f"\nQuestion: {question}"
        self.code_ai_input.clear()
        self._start_message(
            prompt, "text",
            display_text=f"Code Studio: {question}",
        )
        self._set_activity("Asking JARVIS about code…")

    def _code_ai_apply(self):
        if not self._code_active:
            self._set_activity("Open a file first, then apply the reply.")
            return
        reply = self.code_ai_reply.toPlainText()
        if not reply.strip():
            self._set_activity("No code reply to apply yet.")
            return
        editor = self._editor_for(self._code_active)
        if editor is None:
            return
        name = Path(self._code_active).name
        answer = QMessageBox.question(
            self,
            "Apply reply",
            f"Replace {name} with the last JARVIS reply?\n"
            "Use Undo in the editor to go back.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        cursor = editor.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(reply.rstrip() + "\n")
        editor.setTextCursor(cursor)
        self._set_activity(f"Reply applied to {name}. Press Save to keep it.")

    def _show_code_reply(self, text):
        if hasattr(self, "code_ai_reply"):
            self.code_ai_reply.setPlainText(str(text))

    def _code_find_next(self):
        editor = self._editor_for(self._code_active) if self._code_active else None
        needle = self.code_find.text()
        if not needle:
            self._open_code_find(False)
            return
        if editor is None:
            self._set_activity("Open a file to search in it.")
            return
        found = editor.find(needle)
        self._set_activity("Found." if found else "Text not found in this file.")
        editor.setFocus()

    def _code_replace_current(self):
        editor = self._editor_for(self._code_active) if self._code_active else None
        needle, repl = self.code_find.text(), self.code_find_replace.text()
        if editor is None or not needle:
            return
        cursor = editor.textCursor()
        selected = cursor.selectedText()
        if selected != needle:
            if not editor.find(needle):
                self._set_activity("Text not found in this file.")
                return
            cursor = editor.textCursor()
        cursor.insertText(repl)
        self._set_activity("Replaced one match.")

    def _code_replace_all(self):
        editor = self._editor_for(self._code_active) if self._code_active else None
        needle, repl = self.code_find.text(), self.code_find_replace.text()
        if editor is None or not needle:
            return
        text = editor.toPlainText()
        count = text.count(needle)
        if not count:
            self._set_activity("Text not found in this file.")
            return
        editor.setPlainText(text.replace(needle, repl))
        self._set_activity(f"Replaced {count} match(es).")

    def _editor_for(self, path):
        if path not in self._code_open:
            return None
        if path == getattr(self, "_code_active", None):
            return self.code_editor
        # File is open but not shown. Show it so callers edit real text.
        self._show_code_file(path)
        return self.code_editor

    # ---------- terminal ----------

    def _append_terminal_text(self, view, text):
        """Append terminal output and follow the tail only if already there."""
        if view is None:
            return
        try:
            bar = view.verticalScrollBar()
            old_value = bar.value()
            at_bottom = old_value >= bar.maximum() - 4
            view.appendPlainText(str(text))
            bar = view.verticalScrollBar()
            if at_bottom:
                bar.setValue(bar.maximum())
            else:
                bar.setValue(min(old_value, bar.maximum()))
        except RuntimeError:
            pass

    def _terminal_new_tab(self):
        self._terminal_seq = getattr(self, "_terminal_seq", 0) + 1
        view = QPlainTextEdit()
        view.setObjectName("terminalView")
        view.setReadOnly(True)
        view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        view.setProperty("history", [])
        view.setProperty("proc", None)
        index = self.terminal_tabs.addTab(view, f"Terminal {self._terminal_seq}")
        self.terminal_tabs.setCurrentIndex(index)
        self._append_terminal_text(
            view,
            f"Terminal {self._terminal_seq} ready. Type a command below and press Enter.",
        )
        return view

    def _terminal_current_view(self):
        index = self.terminal_tabs.currentIndex()
        if index < 0:
            return None
        return self.terminal_tabs.widget(index)

    def _terminal_close_tab(self, index):
        widget = self.terminal_tabs.widget(index)
        self.terminal_tabs.removeTab(index)
        if widget is not None:
            proc = widget.property("proc")
            if proc is not None:
                try:
                    if proc.poll() is None:
                        proc.terminate()
                except Exception:
                    pass
                if proc in self._terminal_procs:
                    self._terminal_procs.remove(proc)
            widget.deleteLater()

    def _terminal_stop_current(self):
        view = self._terminal_current_view()
        if view is None:
            return
        proc = view.property("proc")
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                self._append_terminal_text(view, "[stopped]")
            except Exception:
                pass

    def _terminal_clear_current(self):
        view = self._terminal_current_view()
        if view is not None:
            view.clear()

    def _terminal_run_input(self):
        command = self.terminal_input.text().strip()
        if not command:
            return
        self.terminal_input.clear()
        view = self._terminal_current_view()
        if view is None:
            view = self._terminal_new_tab()
        history = list(view.property("history") or [])
        history.append(command)
        view.setProperty("history", history)
        self._append_terminal_text(view, f"$ {command}")
        self._terminal_run(view, command)

    def _terminal_run(self, view, command):
        shell = self._shell_command()
        full = shell + [command]
        try:
            proc = subprocess.Popen(
                full,
                cwd=str(self._project_root()),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as error:
            self._append_terminal_text(view, f"Could not start the shell: {error}")
            return
        view.setProperty("proc", proc)
        self._terminal_procs.append(proc)
        threading.Thread(
            target=self._terminal_pump, args=(view, proc), daemon=True
        ).start()

    def _shell_command(self):
        import sys

        if sys.platform.startswith("win"):
            return ["cmd.exe", "/c"]
        return ["bash", "-lc"]

    def _terminal_pump(self, view, proc):
        try:
            if proc.stdout is not None:
                for line in proc.stdout:
                    text = line.rstrip("\n")
                    if text:
                        try:
                            self.terminal_line.emit(view, text)
                        except Exception:
                            pass
            proc.wait(timeout=5)
        except Exception:
            pass
        finally:
            try:
                if proc in self._terminal_procs:
                    self._terminal_procs.remove(proc)
                if view.property("proc") is proc:
                    view.setProperty("proc", None)
            except Exception:
                pass

    # ---------- git (real commands, real output) ----------

    def _git_run(self, args, timeout=20):
        try:
            out = subprocess.run(
                ["git"] + args,
                cwd=str(self._project_root()),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            output = (out.stdout or "") + (out.stderr or "")
            return out.returncode, output.strip()
        except (OSError, subprocess.TimeoutExpired) as error:
            return -1, str(error)

    def _refresh_git(self, prefer_diff=False):
        code, output = self._git_run(["diff", "--stat"]) if prefer_diff else self._git_run(["status", "--short", "--branch"])
        if prefer_diff and code == 0:
            code2, diff = self._git_run(["diff"])
            output = (output + "\n" + diff[:6000]) if diff else output or "No diff."
            code = code2
        if hasattr(self, "git_status_label"):
            self.git_status_label.setPlainText(
                output if output else "Git: clean working tree."
            )
        self._set_activity(
            "Git status ready" if code == 0 else "Git is not available here"
        )

    def _git_stage_all(self):
        code, output = self._git_run(["add", "-A"])
        self._refresh_git(prefer_diff=False)
        self._set_activity("Staged all changes" if code == 0 else f"Git add failed: {output[:120]}")

    def _git_unstage_all(self):
        code, output = self._git_run(["reset", "-q"])
        self._refresh_git(prefer_diff=False)
        self._set_activity("Unstaged all changes" if code == 0 else f"Git reset failed: {output[:120]}")

    def _git_commit_dialog(self):
        message, ok = QInputDialog.getText(self, "Commit", "Commit message:")
        if not ok or not message.strip():
            return
        code, output = self._git_run(["commit", "-m", message.strip()])
        self._refresh_git(prefer_diff=False)
        self._set_activity(
            "Committed" if code == 0 else f"Commit failed: {output[:160]}"
        )

    def _git_push_pull(self, do_push):
        args = ["push"] if do_push else ["pull"]
        code, output = self._git_run(args, timeout=60)
        self._refresh_git(prefer_diff=False)
        verb = "Push" if do_push else "Pull"
        self._set_activity(
            f"{verb} finished" if code == 0 else f"{verb} failed: {output[:160]}"
        )

    # ==================================================================
    # Studio: right contextual panel
    # ==================================================================

    def _build_context_panel(self):
        tabs = QTabWidget()
        tabs.setObjectName("contextTabs")
        for key, label in CONTEXT_TABS:
            page_widget = QWidget()
            page_layout = QVBoxLayout(page_widget)
            page_layout.setContentsMargins(12, 10, 12, 12)
            page_layout.setSpacing(8)
            body_label = QLabel("Loading…")
            body_label.setFont(self.fonts["small"])
            body_label.setWordWrap(True)
            body_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            page_layout.addWidget(body_label)
            if key == "context":
                # Rich OpenCode-style context panel.
                self._build_context_rich_panel(page_layout)
            page_layout.addStretch(1)
            tabs.addTab(page_widget, label)
            self._context_tabs[key] = page_widget
            setattr(self, f"context_{key}_detail", body_label)
        self.context_tabs_widget = tabs
        tabs.currentChanged.connect(self._context_tab_selected)
        self._context_tabs_card = tabs
        # The whole section now lives on the centre Details page.
        layout = getattr(self, "_details_layout", None)
        if layout is not None:
            layout.insertWidget(1, tabs, 1)
            self._place_details_widgets()
        saved = self.prefs.get("context_tab", "task")
        if saved in self._context_tabs:
            tabs.setCurrentWidget(self._context_tabs[saved])
        self._context_tab_key = saved if saved in self._context_tabs else "task"

    def _build_context_rich_panel(self, page_layout):
        """OpenCode-style context panel: map bar, growth chart, ledger, raw list."""
        from PySide6.QtWidgets import QScrollArea

        self.context_map = _ContextBarWidget(self)
        page_layout.addWidget(self.context_map)

        self.context_map_legend = QLabel("")
        self.context_map_legend.setFont(self.fonts["small"])
        self.context_map_legend.setWordWrap(True)
        page_layout.addWidget(self.context_map_legend)

        growth_label = QLabel("Growth (estimated tokens per message)")
        growth_label.setFont(self.fonts["small"])
        page_layout.addWidget(growth_label)
        self.context_growth = _ContextGrowthWidget(self)
        page_layout.addWidget(self.context_growth)

        self.context_ledger = QLabel("")
        self.context_ledger.setFont(self.fonts["small"])
        self.context_ledger.setWordWrap(True)
        self.context_ledger.setTextInteractionFlags(Qt.TextSelectableByMouse)
        page_layout.addWidget(self.context_ledger)

        raw_label = QLabel("Raw messages")
        raw_label.setFont(self.fonts["small"])
        page_layout.addWidget(raw_label)
        self.context_raw = QTextEdit()
        self.context_raw.setReadOnly(True)
        self.context_raw.setFont(self.fonts["small"])
        self.context_raw.setMinimumHeight(120)
        page_layout.addWidget(self.context_raw)

        self.context_export_btn = QPushButton("Export context JSON")
        self.context_export_btn.clicked.connect(self._export_context_json)
        page_layout.addWidget(self.context_export_btn)

    def _export_context_json(self):
        try:
            import json as _json
            from PySide6.QtWidgets import QFileDialog
            path, _ = QFileDialog.getSaveFileName(
                self, "Export context", "context.json", "JSON (*.json)"
            )
            if not path:
                return
            data = getattr(self, "_context_data", {}) or {}
            with open(path, "w", encoding="utf-8") as f:
                _json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def _context_tab_selected(self, index):
        widget = self.context_tabs_widget.widget(index)
        for key, page in self._context_tabs.items():
            if page is widget:
                self._context_tab_key = key
                self.prefs.set("context_tab", key)
                break
        self._refresh_context_tabs()

    def _refresh_context_tabs(self):
        if not hasattr(self, "context_task_detail"):
            return
        try:
            records = self._tool_records()
            self._refresh_task_tab(records)
            self._refresh_context_tab()
            self._refresh_changes_tab()
            self._refresh_review_tab(records)
            self._refresh_memory_tab()
            self._refresh_agents_tab(records)
            self._refresh_environment_tab(records)
        except Exception:
            pass

    def _tool_records(self):
        row = self.service.current() if hasattr(self, "service") else None
        messages = row.get("messages", []) if row else []
        records = []
        for message in messages:
            if message.get("role") != "tool":
                continue
            try:
                record = json.loads(message.get("text", ""))
            except (ValueError, TypeError):
                continue
            if isinstance(record, dict):
                records.append(record)
        return records

    def _refresh_task_tab(self, records=None):
        if records is None:
            records = self._tool_records()
        state = "Running" if self.busy else ("Completed" if records else "Pending")
        elapsed = ""
        if self._run_started is not None:
            seconds = max(0, int(time.monotonic() - self._run_started))
            elapsed = f"Elapsed {seconds}s. "
        lines = []
        plan = getattr(self, "_plan_state", None)
        if isinstance(plan, dict) and plan:
            marks = {
                "done": "✓", "failed": "✕", "waiting": "!",
                "skipped": "–", "running": "▶",
            }
            lines.append(f"Plan: {plan.get('goal', '')}")
            lines.append(
                f"Plan state: {str(plan.get('status', '')).capitalize()}"
            )
            for number, step in enumerate(plan.get("steps") or [], 1):
                status = str(step.get("status", ""))
                line = (
                    f"{marks.get(status, '○')} {number}. "
                    f"{tool_label(str(step.get('tool', '')))}"
                )
                detail = " ".join(str(step.get("message") or "").split())
                if detail:
                    line += f" — {detail[:160]}"
                lines.append(line)
            lines.append("")
        lines.extend([
            f"State: {state}",
            f"{elapsed}Tool actions in this conversation: {len(records)}.",
        ])
        if records:
            lines.append("")
            for record in records[-8:]:
                status = str(record.get("status", ""))
                mark = "✓" if status == "ok" else "✕"
                lines.append(
                    f"{mark} {tool_label(str(record.get('tool','')))} — {status}"
                )
        else:
            lines.append("")
            lines.append("No tool actions yet in this conversation.")
        if self.busy:
            lines.append("")
            lines.append("Stop is available in the composer.")
        self.context_task_detail.setText("\n".join(lines))

    def _refresh_context_tab(self):
        row = self.service.current() if hasattr(self, "service") else None
        title = str(row.get("title", "New conversation")) if row else "—"
        messages = row.get("messages", []) if row else []
        count = len(messages)
        code_files = ", ".join(
            Path(p).name for p in (self._code_open[-3:] if hasattr(self, "_code_open") else [])
        ) or "none open"

        # Estimate tokens per category (1 token ~ 4 chars).
        def est(text):
            return max(1, len(str(text or "")) // 4)

        try:
            from language.prompts import system_prompt
            sys_prompt = system_prompt(getattr(self, "_reply_language", "en") or "en")
        except Exception:
            sys_prompt = ""
        sys_tokens = est(sys_prompt)

        user_tokens = 0
        assistant_tokens = 0
        tool_tokens = 0
        growth = []
        raw_lines = []
        cumulative = sys_tokens
        for m in messages:
            role = str(m.get("role", ""))
            text = str(m.get("text", ""))
            t = est(text)
            if role == "user":
                user_tokens += t
            elif role == "assistant":
                assistant_tokens += t
            elif role == "tool":
                tool_tokens += t
            cumulative += t
            growth.append(cumulative)
            raw_lines.append(f"[{role}] {text[:200]}")

        total = sys_tokens + user_tokens + assistant_tokens + tool_tokens
        limit = int(getattr(Settings, "LLM_MAX_TOKENS", 0) or 0)
        if limit <= 0:
            limit = 8192
        usage_pct = min(100, int(100 * total / max(1, limit)))

        categories = [
            ("System prompt", sys_tokens, QColor("#F5C842")),
            ("User messages", user_tokens, QColor("#5b8def")),
            ("Assistant replies", assistant_tokens, QColor("#7ec699")),
            ("Tool results", tool_tokens, QColor("#c586c0")),
        ]
        # filter zeros
        categories = [c for c in categories if c[1] > 0]

        self._context_data = {
            "title": title,
            "messages": count,
            "project": self._project_root(),
            "open_code_files": code_files,
            "limit": limit,
            "total_estimated_tokens": total,
            "usage_percent": usage_pct,
            "categories": [(c[0], c[1]) for c in categories],
            "growth": growth,
        }

        text = (
            f"Conversation: {title}\n"
            f"Messages stored: {count}\n"
            f"Project: {self._project_root()}\n"
            f"Open code files: {code_files}\n\n"
            f"Estimated context: {total} / {limit} tokens ({usage_pct}%).\n"
            "Files attached as context appear in the next message text."
        )
        self.context_context_detail.setText(text)

        # Update rich widgets if present.
        try:
            self.context_map.set_segments(categories, total if total > 0 else 1)
            legend_parts = [f"{name}: ~{tok}" for name, tok, _ in categories]
            self.context_map_legend.setText("  ".join(legend_parts))
            self.context_growth.set_values(growth[-40:] if growth else [])
            ledger_lines = ["Ledger (estimated tokens):"]
            for name, tok, _ in categories:
                bar = "#" * max(1, min(40, tok // max(1, total // 40)))
                ledger_lines.append(f"{name:22s} {tok:6d}  {bar}")
            ledger_lines.append(f"{'Total':22s} {total:6d}")
            self.context_ledger.setText("\n".join(ledger_lines))
            self.context_raw.setPlainText("\n".join(raw_lines))
        except Exception:
            pass

    def _refresh_changes_tab(self):
        code, output = self._git_run(["status", "--short"])
        if code != 0:
            text = "Git status is not available in this folder."
        elif not output:
            text = "No changed files."
        else:
            text = "Changed files:\n" + output
        self.context_changes_detail.setText(text)

    def _refresh_review_tab(self, records=None):
        if records is None:
            records = self._tool_records()
        checks = [
            r for r in records
            if any(word in str(r.get("tool", "")).lower() for word in CHECK_HINTS)
        ]
        if not checks:
            text = (
                "No automated checks have run in this conversation yet.\n\n"
                "Run tests or a check with JARVIS, then the results appear here."
            )
        else:
            lines = []
            for record in checks[-6:]:
                status = str(record.get("status", ""))
                mark = "✓" if status == "ok" else "✕"
                message = " ".join(str(record.get("message", "")).split())[:160]
                lines.append(
                    f"{mark} {tool_label(str(record.get('tool','')))} — {status}\n{message}"
                )
            text = "\n\n".join(lines)
        self.context_review_detail.setText(text)

    def _refresh_memory_tab(self):
        row = self.service.current() if hasattr(self, "service") else None
        messages = row.get("messages", []) if row else []
        text = (
            "This conversation is saved on disk and restored on restart.\n"
            f"Messages in this conversation: {len(messages)}\n\n"
            "Long-term memory is managed in Settings."
        )
        self.context_memory_detail.setText(text)

    def _refresh_agents_tab(self, records=None):
        if records is None:
            records = self._tool_records()
        lines = ["This is a single-agent application. There is no multi-agent backend."]
        lines.append(f"Tool actions in this conversation: {len(records)}.")
        if records:
            lines.append("")
            for record in records[-5:]:
                lines.append(
                    f"- {tool_label(str(record.get('tool','')))}: {record.get('status','')}"
                )
        text = "\n".join(lines)
        self.context_agents_detail.setText(text)

    def _refresh_environment_tab(self, records=None):
        model = str(Settings.LLM_MODEL or "no model")
        if records is None:
            records = self._tool_records()
        tools = len(records)
        text = (
            f"Active model (configured): {model}\n"
            f"Provider: LM Studio · local\n"
            f"Project path: {self._project_root()}\n"
            f"Python: {sys.executable}\n"
            f"Tool actions recorded: {tools}\n"
            f"Workspace mode: {self.prefs.get('workspace_mode', 'Chat')}\n"
            f"Prompt mode: {self.prefs.get('prompt_mode', 'Build')}"
        )
        self.context_environment_detail.setText(text)

    # ------------------------------------------------------------------
    # floating HUD
    # ------------------------------------------------------------------

    def _hud_host_handle(self):
        """Native handle for RegisterHotKey. Window must be shown first."""
        try:
            return int(self.winId())
        except Exception:
            return None

    def _install_fallback_shortcut(self, sequence):
        """App-only QShortcut. Used only off Windows or on failure."""
        if getattr(self, "_hud_fallback_shortcut", None) is not None:
            try:
                self._hud_fallback_shortcut.setEnabled(False)
                self._hud_fallback_shortcut.setParent(None)
            except Exception:
                pass
            self._hud_fallback_shortcut = None
        if sequence and str(sequence).strip():
            shortcut = QShortcut(QKeySequence(str(sequence)), self)
            shortcut.setContext(Qt.ApplicationShortcut)
            shortcut.activated.connect(self.toggle_hud)
            self._hud_fallback_shortcut = shortcut

    def _remove_fallback_shortcut(self):
        if getattr(self, "_hud_fallback_shortcut", None) is not None:
            try:
                self._hud_fallback_shortcut.setEnabled(False)
                self._hud_fallback_shortcut.setParent(None)
            except Exception:
                pass
            self._hud_fallback_shortcut = None

    def _register_hud_hotkey(self, sequence):
        """
        Register the global hotkey for sequence.

        Returns (ok, error_text, used_global).
        - Windows success: (True, "", True), fallback removed.
        - Windows failure: (False, message, False), fallback installed
          so JARVIS still works in-app, but the error is never hidden.
        - Non-Windows: (True, "", False), fallback installed.
        Never registers twice: unregister happens inside register().
        """
        from app.ui.hud_hotkey import HotkeyError, WindowsHotkey

        if getattr(self, "_hud_hotkey", None) is None:
            self._hud_hotkey = WindowsHotkey()
        hotkey = self._hud_hotkey
        self._hud_hotkey_error = ""

        if not str(sequence or "").strip():
            hotkey.unregister()
            self._remove_fallback_shortcut()
            return True, "", False

        if not hotkey.is_windows:
            self._install_fallback_shortcut(sequence)
            return True, "", False

        hwnd = self._hud_host_handle()
        if hwnd is None:
            self._install_fallback_shortcut(sequence)
            return False, (
                "JARVIS window is not ready for a global shortcut yet. "
                "The shortcut works inside JARVIS for now."
            ), False

        try:
            result = hotkey.register(hwnd, str(sequence))
        except HotkeyError as error:
            self._hud_hotkey_error = str(error)
            self._install_fallback_shortcut(sequence)
            return False, str(error), False

        if result is None:  # treated as non-Windows by the helper
            self._install_fallback_shortcut(sequence)
            return True, "", False

        self._hud_last_good_shortcut = str(sequence)
        self._remove_fallback_shortcut()
        return True, "", True

    def _unregister_hud_hotkey(self):
        if getattr(self, "_hud_hotkey", None) is not None:
            try:
                self._hud_hotkey.unregister()
            except Exception:
                pass
        self._remove_fallback_shortcut()
        self._hud_hotkey_error = ""

    def _setup_hud(self, *, launch_on_start=False):
        """Create the one HUD instance and its global shortcut.

        Only the startup call may open the HUD for ``hud_launch_on_start``.
        Other callers toggle or show it explicitly; auto-showing there
        makes ``toggle_hud`` hide the HUD right after opening it.
        """
        if getattr(self, "_closed", False):
            return
        if getattr(self, "_hud_setting_up", False):
            return
        self._hud_setting_up = True
        try:
            self._setup_hud_inner(launch_on_start=launch_on_start)
        finally:
            self._hud_setting_up = False

    def _setup_hud_inner(self, *, launch_on_start=False):

        if not self.prefs.get("hud_enabled", True):
            if getattr(self, "hud", None) is not None:
                self.hud.shutdown()
                self.hud.deleteLater()
                self.hud = None
            self._unregister_hud_hotkey()
            return

        if getattr(self, "hud", None) is None:
            from app.ui.hud_window import JarvisHud

            self.hud = JarvisHud(self)
            self.hud.setStyleSheet(qt_theme.stylesheet(self.colors))

        self.hud.apply_prefs()

        sequence = str(self.prefs.get("hud_shortcut", "Ctrl+Shift+H") or "")
        # winId is only stable once shown; if not shown yet the caller
        # shows the window then calls again via showEvent path below.
        self._register_hud_hotkey(sequence)

        if launch_on_start and self.prefs.get("hud_launch_on_start", False):
            # Call the HUD directly. show_hud() would call _setup_hud()
            # again and loop.
            self.hud.show_hud()

    def nativeEvent(self, event_type, message):
        """Receive WM_HOTKEY from Windows and toggle the HUD."""
        try:
            from app.ui.hud_hotkey import is_hotkey_message

            if is_hotkey_message(event_type, message):
                if not getattr(self, "_closed", False):
                    self.toggle_hud()
                return True, 0
        except Exception:
            pass
        return super().nativeEvent(event_type, message)

    def toggle_hud(self):
        """Show, foreground, or hide HUD. Used by hotkey, button, fallback."""
        if not self.prefs.get("hud_enabled", True):
            return
        self._setup_hud()
        hud = getattr(self, "hud", None)
        if hud is None:
            return
        if hud.isVisible():
            # Bring to front if behind another window is handled by
            # show path; a visible HUD toggled from global hotkey
            # should hide (spec). Button does the same toggle.
            hud.hide_hud()
        else:
            hud.show_hud()

    def show_hud(self):
        if not self.prefs.get("hud_enabled", True):
            return
        self._setup_hud()
        if getattr(self, "hud", None) is not None:
            self.hud.show_hud()

    def hide_hud(self):
        if getattr(self, "hud", None) is not None:
            self.hud.hide_hud()

    def set_hud_shortcut(self, sequence):
        """
        Save + re-register a new shortcut. Returns (ok, error_text).
        Used by Settings. On failure the saved value is kept (so the
        recorder shows what the user picked) but the error is returned
        and the app fallback keeps JARVIS usable in-window.
        """
        self.prefs.set("hud_shortcut", str(sequence or ""))
        ok, error, _global = self._register_hud_hotkey(sequence)
        return ok, error

    def _refresh_hud_after_settings(self):
        """Called when HUD settings change. Reuses the one instance."""
        if not self.prefs.get("hud_enabled", True):
            if getattr(self, "hud", None) is not None:
                self.hud.shutdown()
                self.hud.deleteLater()
                self.hud = None
            self._unregister_hud_hotkey()
            return

        if getattr(self, "hud", None) is None:
            self._setup_hud()
            return

        self.hud.apply_prefs()
        sequence = str(self.prefs.get("hud_shortcut", "Ctrl+Shift+H") or "")
        self._register_hud_hotkey(sequence)

    # ------------------------------------------------------------------
    # shutdown
    # ------------------------------------------------------------------

    def _stop_terminals(self):
        for proc in list(getattr(self, "_terminal_procs", [])):
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
        self._terminal_procs = []

    def showEvent(self, event):
        super().showEvent(event)
        # The main window and the HUD take turns.
        hud = getattr(self, "hud", None)
        if hud is not None:
            try:
                hud.hide_for_main()
            except Exception:
                pass
        # winId exists now; (re)register the global hotkey once.
        try:
            if self.prefs.get("hud_enabled", True) and not getattr(
                self, "_closed", False
            ):
                sequence = str(
                    self.prefs.get("hud_shortcut", "Ctrl+Shift+H") or ""
                )
                self._register_hud_hotkey(sequence)
        except Exception:
            pass

    def closeEvent(self, event):
        if self._closed:
            event.accept()
            return

        if self.settings_dialog is not None:
            try:
                self.settings_dialog.reject()
            except Exception:
                pass

        self._closed = True
        self._stop_terminals()

        self._unregister_hud_hotkey()

        if getattr(self, "hud", None) is not None:
            try:
                self.hud.shutdown()
                self.hud.deleteLater()
            except Exception:
                pass

        bridge = getattr(self, "wt_bridge", None)
        if bridge is not None:
            try:
                bridge.stop()
            except Exception:
                pass
            self.wt_bridge = None

        for action in (
            self.voice_loop.stop,
            self.voice.stop_all,
            self.service.close,
        ):
            try:
                action()
            except Exception:
                pass

        self._poll_timer.stop()
        self._status_timer.stop()
        self._session_timer.stop()
        super().closeEvent(event)
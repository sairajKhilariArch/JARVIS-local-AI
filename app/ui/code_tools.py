"""
VS Code-style tools for the Code Studio.

`QuickPickDialog` is one reusable popup for Quick Open (Ctrl+P) and the
Command Palette (Ctrl+Shift+P). `CodeSettingsDialog` holds the editor
choices that really change the editor: font size, tab size, spaces, word
wrap, auto save and line numbers.

Both dialogs only return a choice. The window runs the real action.
"""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.ui.design_system import Button, Switch


class QuickPickDialog(QDialog):
    """One searchable list. Enter or one click picks an item."""

    def __init__(
        self,
        title,
        items,
        colors,
        fonts,
        placeholder="Search…",
        parent=None,
    ):
        super().__init__(parent)
        self.colors = colors
        self.fonts = fonts
        self._items = list(items)
        self._chosen = None
        self.setObjectName("quickPick")
        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(620, 420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        heading = QLabel(title.upper())
        heading.setFont(fonts["tiny"])
        heading.setStyleSheet(f"color:{colors['subtle']};")
        layout.addWidget(heading)

        self.search = QLineEdit()
        self.search.setObjectName("quickPickSearch")
        self.search.setPlaceholderText(placeholder)
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(36)
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.setObjectName("quickPickList")
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(1)
        layout.addWidget(self.list, 1)

        hint = QLabel("Enter or click to open  ·  Esc to close")
        hint.setFont(fonts["tiny"])
        hint.setStyleSheet(f"color:{colors['subtle']};")
        layout.addWidget(hint)

        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._accept_current)
        self.list.itemClicked.connect(self._accept_item)
        self.list.itemActivated.connect(self._accept_item)
        self.search.installEventFilter(self)

        self._filter("")
        self.search.setFocus()

    # ------------------------------------------------------------------

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.KeyPress:
            key = event.key()

            if key in (Qt.Key_Down, Qt.Key_Up) and self.list.count():
                row = self.list.currentRow()
                step = 1 if key == Qt.Key_Down else -1
                self.list.setCurrentRow(
                    max(0, min(self.list.count() - 1, row + step))
                )
                return True

        return super().eventFilter(obj, event)

    def _filter(self, text):
        needle = str(text or "").strip().lower()
        self.list.clear()

        for item in self._items:
            label = str(item.get("label", ""))
            hint = str(item.get("hint", ""))

            if needle and needle not in label.lower() and needle not in hint.lower():
                continue

            row = QListWidgetItem(
                label + (f"      {hint}" if hint else "")
            )
            row.setData(Qt.UserRole, item.get("data"))
            row.setToolTip(hint or label)
            row.setFont(self.fonts["small"])
            self.list.addItem(row)

        if self.list.count():
            self.list.setCurrentRow(0)

    def _accept_current(self):
        item = self.list.currentItem()

        if item is None and self.list.count():
            item = self.list.item(0)

        if item is not None:
            self._accept_item(item)

    def _accept_item(self, item):
        if item is None:
            return

        self._chosen = item.data(Qt.UserRole)
        self.accept()

    def chosen(self):
        return self._chosen


class CodeSettingsDialog(QDialog):
    """Editor choices that change the real editor and are saved."""

    def __init__(self, values, colors, fonts, parent=None):
        super().__init__(parent)
        self.colors = colors
        self.fonts = fonts
        values = dict(values or {})
        self.setObjectName("codeSettingsDialog")
        self.setWindowTitle("Editor settings")
        self.setModal(True)
        self.resize(460, 380)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)

        heading = QLabel("EDITOR SETTINGS")
        heading.setFont(fonts["tiny"])
        heading.setStyleSheet(f"color:{colors['subtle']};")
        layout.addWidget(heading)

        self.font_size = QSpinBox()
        self.font_size.setRange(9, 24)
        self.font_size.setValue(int(values.get("font_size", 12) or 12))
        self.font_size.setSuffix(" px")
        self._row(layout, "Font size", "Code text size in points.", self.font_size)

        self.tab_size = QComboBox()
        for size in (2, 4, 8):
            self.tab_size.addItem(f"{size} spaces", size)
        index = self.tab_size.findData(int(values.get("tab_size", 4) or 4))
        if index >= 0:
            self.tab_size.setCurrentIndex(index)
        self._row(layout, "Tab size", "How far one Tab moves.", self.tab_size)

        self.spaces = Switch("Insert spaces")
        self.spaces.setChecked(bool(values.get("spaces", True)))
        self._row(layout, "Insert spaces", "Use spaces instead of a tab character.", self.spaces)

        self.word_wrap = Switch("Word wrap")
        self.word_wrap.setChecked(bool(values.get("word_wrap", False)))
        self._row(layout, "Word wrap", "Wrap long lines inside the window.", self.word_wrap)

        self.auto_save = Switch("Auto save")
        self.auto_save.setChecked(bool(values.get("auto_save", False)))
        self._row(layout, "Auto save", "Save a changed file after a short pause.", self.auto_save)

        self.line_numbers = Switch("Line numbers")
        self.line_numbers.setChecked(bool(values.get("line_numbers", True)))
        self._row(layout, "Line numbers", "Show the number column.", self.line_numbers)

        layout.addStretch(1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = Button("Cancel", kind="secondary")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        save = Button("Save changes", kind="primary")
        save.clicked.connect(self.accept)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _row(self, layout, title, hint, control):
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 2, 0, 2)
        row_layout.setSpacing(10)
        text = QVBoxLayout()
        text.setSpacing(1)
        label = QLabel(title)
        label.setFont(self.fonts["small"])
        text.addWidget(label)
        note = QLabel(hint)
        note.setFont(self.fonts["tiny"])
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{self.colors['subtle']};")
        text.addWidget(note)
        row_layout.addLayout(text, 1)
        row_layout.addWidget(control, 0, Qt.AlignVCenter)
        layout.addWidget(row)

    def values(self):
        return {
            "font_size": int(self.font_size.value()),
            "tab_size": int(self.tab_size.currentData() or 4),
            "spaces": bool(self.spaces.isChecked()),
            "word_wrap": bool(self.word_wrap.isChecked()),
            "auto_save": bool(self.auto_save.isChecked()),
            "line_numbers": bool(self.line_numbers.isChecked()),
        }

"""
PySide6 settings dialog for JARVIS.

Eight pages: General, AI, Voice & Responses, Computer, Access, HUD,
Bars and About. The Access page
lists the persistent folder grants, toggles read/modify access, and lets the
user add, repoint or remove a folder. Values come from the same Preferences
and FolderAccessStore objects used by the main window.
"""

import threading
import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pathlib import Path

from app.ui import qt_theme
from app.ui.design_system import PAGE_ICONS, Button, Switch, SwitchRow, icon
from app.ui.prefs import VOICE_MODES
from app.ui._version import APP_VERSION
from app.ui.services import probe_lmstudio
from computer_control.folder_access import FolderAccessError
from config.settings import Settings


LANGUAGES = {
    "auto": "Automatic (match my message)",
    "en": "English",
    "hi": "Hindi",
    "mr": "Marathi",
}

PAGES = (
    ("general", "General", "settings"),
    ("ai", "AI Models", "bot"),
    ("voice", "Voice & Responses", "mic"),
    ("computer", "Computer", "monitor"),
    ("access", "Access", "shield-check"),
    ("hud", "HUD", "eye"),
    ("saarthi", "Saarthi", "sparkles"),
    ("bars", "Bars", "palette"),
    ("about", "About", "info"),
)


class CompactScroll(QScrollArea):
    """A settings page that never forces the dialog wider."""

    def minimumSizeHint(self):
        return QSize(260, 220)

    def sizeHint(self):
        return QSize(620, 520)


class CompactPage(QWidget):
    """The page body; its rows shrink with the settings window."""

    def minimumSizeHint(self):
        return QSize(220, 180)

    def sizeHint(self):
        return QSize(600, 480)


class CompactTable(QTableWidget):
    """A table that can shrink inside the settings column."""

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return QSize(320, min(hint.height(), 320))

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(620, hint.height())


class FolderPathDialog(QDialog):
    """Small modal for editing one stored folder path."""

    def __init__(self, parent=None, title="Folder path", initial=""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(540)
        self.resize(600, 160)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.path_edit = QLineEdit(initial)
        self.path_edit.setPlaceholderText("C:\\Users\\YourName\\Folder")
        form.addRow("Folder path:", self.path_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.path_edit.setFocus()
        self.path_edit.selectAll()

    def path(self):
        return self.path_edit.text().strip()


class QtSettingsDialog(QDialog):
    models_ready = Signal(list, str)
    mics_ready = Signal(list, str)

    def __init__(self, app, access_store=None, page="general"):
        super().__init__(app)

        self.app = app
        self.colors = app.colors
        self.fonts = app.fonts
        self.access_store = access_store
        if self.access_store is None:
            self.access_store = getattr(
                getattr(app, "service", None), "folder_access", None
            )

        self.setWindowTitle("JARVIS settings")
        self.resize(1080, 760)
        self.setMinimumSize(900, 640)
        self.setModal(True)
        self.setObjectName("settingsDialog")

        self._pages = {}
        self._nav_buttons = {}
        self._closed = False
        self._built_pages = set()

        self._build()

        # Build pages on first use only. Building all 6 pages (about
        # 370 widgets) at open made the first open slow on a real screen.
        self._page_builders = {
            "general": ("General", "Appearance, language and startup.", self._build_general),
            "ai": ("AI", "The local model and its connection.", self._build_ai),
            "voice": ("Voice & Responses", "Voices, spoken replies and reply language.", self._build_voice),
            "computer": ("Computer", "Mouse, keyboard, screen and risky actions.", self._build_computer),
            "access": ("Access", "Folder grants and permissions.", self._build_access),
            "hud": ("HUD", "Floating window over other apps.", self._build_hud),
            "bars": (
                "Bars",
                "Left, right and bottom bars. Each bar has its own settings.",
                self._build_bars,
            ),
            "saarthi": (
                "Saarthi Studio",
                "Connection to the Saarthi Studio development engine.",
                self._build_saarthi,
            ),
            "about": ("About", "Version, privacy and shortcuts.", self._build_about),
        }
        # Create empty page shells so nav order and stack exist at once.
        for key, (title, description, _builder) in self._page_builders.items():
            self._page(key, title, description)

        self._show_page(page if page in self._page_builders else "general")

        QShortcut(QKeySequence("Escape"), self).activated.connect(self.reject)

    # ------------------------------------------------------------------
    # layout
    # ------------------------------------------------------------------

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QFrame()
        header.setObjectName("headerBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(24, 18, 24, 18)
        header_layout.setSpacing(12)

        titles = QWidget()
        titles_layout = QVBoxLayout(titles)
        titles_layout.setContentsMargins(0, 0, 0, 0)
        titles_layout.setSpacing(2)
        title = QLabel("Settings")
        title.setFont(self.fonts["title"])
        subtitle = QLabel("Preferences for this computer")
        subtitle.setFont(self.fonts["small"])
        subtitle.setStyleSheet(f"color:{self.colors['muted']};")
        titles_layout.addWidget(title)
        titles_layout.addWidget(subtitle)
        header_layout.addWidget(titles, 1)

        close = Button("✕", kind="tertiary")
        close.setObjectName("iconButton")
        close.setFixedSize(32, 32)
        close.clicked.connect(self.reject)
        header_layout.addWidget(close)

        outer.addWidget(header)

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(18, 0, 18, 18)
        body_layout.setSpacing(14)

        nav = QListWidget()
        nav.setObjectName("history")
        nav.setFixedWidth(190)
        nav.setWordWrap(True)
        for key, label, icon_name in PAGES:
            item = QListWidgetItem(label)
            item.setIcon(icon(icon_name, self.colors, 18))
            item.setData(Qt.ItemDataRole.UserRole, key)
            nav.addItem(item)
        nav.currentItemChanged.connect(self._show_page)
        self.nav = nav
        body_layout.addWidget(nav, 0)

        self.stack = QStackedWidget()
        body_layout.addWidget(self.stack, 1)

        outer.addWidget(body, 1)

    def _page(self, key, title, description=""):
        scroll = CompactScroll()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        inner = CompactPage()
        inner.setMinimumWidth(0)
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(22, 20, 22, 24)
        layout.setSpacing(14)

        scroll.setWidget(inner)
        self.stack.addWidget(scroll)
        self._pages[key] = (scroll, layout, title, description)
        return layout

    def _section(self, parent, title, description=""):
        box = QFrame()
        box.setObjectName("section")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(16, 14, 16, 16)
        box_layout.setSpacing(6)

        heading = QLabel(title)
        heading.setFont(self.fonts["bold"])
        box_layout.addWidget(heading)

        if description:
            note = QLabel(description)
            note.setFont(self.fonts["small"])
            note.setWordWrap(True)
            note.setStyleSheet(f"color:{self.colors['muted']};")
            box_layout.addWidget(note)

        parent.addWidget(box)
        return box_layout

    def _row(self, parent, label, description="", widget=None):
        row = QFrame()
        row.setObjectName("row")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(14)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(1)
        label_widget = QLabel(label)
        label_widget.setFont(self.fonts["bold"])
        left_layout.addWidget(label_widget)

        if description:
            note = QLabel(description)
            note.setFont(self.fonts["tiny"])
            note.setWordWrap(True)
            note.setStyleSheet(f"color:{self.colors['subtle']};")
            left_layout.addWidget(note)

        row_layout.addWidget(left, 1)

        if widget is not None:
            row_layout.addWidget(
                widget, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )

        parent.addWidget(row)
        return row

    def _check(self, parent, label, description, checkbox):
        # checkbox is a Switch (subclass of QCheckBox). Row shows On/Off text.
        if isinstance(checkbox, Switch):
            parent.addWidget(SwitchRow(label, description, checkbox))
        else:
            self._row(parent, label, description, checkbox)

    def _voice_label(self, voice_id, info):
        name = info.get("name") or info.get("label") or voice_id
        gender = str(info.get("gender") or "").strip()
        suffix = f" \u00b7 {gender}" if gender else ""
        default = " \u00b7 Default" if info.get("default") else ""
        return f"{name}{suffix}{default}"

    def _active_engine_id(self):
        """Engine that really speaks now. Piper when unsure."""
        try:
            return str(self.app.voice.status().get("speech_engine") or "piper")
        except Exception:
            return "piper"

    def _voice_info(self, voice_id):
        """Details for one voice id, from the active engine's list."""
        if self._active_engine_id() == "maya":
            from voice.maya_engine import VOICES

            for info in VOICES:
                if info["name"] == voice_id:
                    return info
            return {}
        return getattr(Settings, "PIPER_VOICES", {}).get(voice_id or "", {})

    def _fill_voice_box(self, box, code):
        """Fill one voice list for the engine that speaks now."""
        from voice.maya_engine import DEFAULT_VOICE, voices_for

        box.blockSignals(True)
        try:
            box.clear()
            if self._active_engine_id() == "maya":
                saved = dict(self.app.prefs.get("maya_voice_choices") or {})
                picked = str(saved.get(code) or DEFAULT_VOICE)
                for info in voices_for(code):
                    box.addItem(
                        f'{info["name"]} \u00b7 {info["gender"]}', info["name"]
                    )
                index = box.findData(picked)
                if index < 0 and box.count():
                    index = 0
                if index >= 0:
                    box.setCurrentIndex(index)
                box.setEnabled(box.count() > 0)
                return

            catalog = getattr(Settings, "PIPER_VOICES", {})
            picked = Settings.PIPER_VOICE_CHOICES.get(code)
            for voice_id, info in catalog.items():
                if info.get("language") != code:
                    continue
                if not Path(info.get("path", "")).is_file():
                    continue
                box.addItem(self._voice_label(voice_id, info), voice_id)
                if voice_id == picked:
                    box.setCurrentIndex(box.count() - 1)
            if box.count() == 0:
                box.addItem("No voice downloaded", "")
            box.setEnabled(box.count() > 0 and bool(box.itemData(0)))
        finally:
            box.blockSignals(False)

    def _voice_hint_text(self):
        if self._active_engine_id() == "maya":
            return (
                "Maya has 20 voices of its own. Nothing to download. "
                "The first reply waits while Maya loads on the GPU."
            )
        return (
            "Add a voice: download a Piper voice to models/piper, for "
            "example en_US-lessac-medium.onnx and its .onnx.json file. "
            "Then reopen Settings. Source: "
            + str(getattr(Settings, "PIPER_VOICE_SOURCE", ""))
        )

    def _update_voice_tools(self):
        hint = getattr(self, "voice_hint_label", None)
        if hint is not None:
            hint.setText(self._voice_hint_text())
        button = getattr(self, "copy_voice_command_button", None)
        if button is not None:
            button.setEnabled(self._active_engine_id() != "maya")

    def _response_code(self):
        stored = self.app.prefs.get("language")
        if stored in LANGUAGES:
            return stored
        if Settings.LANGUAGE_AUTO_DETECT:
            return "auto"
        code = str(Settings.DEFAULT_REPLY_LANGUAGE or "en").lower()
        return code if code in LANGUAGES else "auto"

    def _set_response_language(self, code):
        self.app.prefs.set("language", code)
        Settings.LANGUAGE_AUTO_DETECT = code == "auto"
        if code != "auto":
            Settings.DEFAULT_REPLY_LANGUAGE = code
        # Apply to the live assistant now, not only after restart. The
        # next message already uses this. When fixed, set it at once so
        # service.language() (spoken replies) matches text replies.
        try:
            service = getattr(self.app, "service", None)
            assistant = getattr(service, "assistant", None) if service else None
            if assistant is not None and code != "auto":
                assistant.language = code
        except Exception:
            pass
        try:
            voice = getattr(self.app, "voice", None)
            speaker = getattr(voice, "_speaker", None) if voice else None
            registry = getattr(speaker, "registry", None) if speaker else None
            if registry is not None and code != "auto":
                registry.default_language = code
        except Exception:
            pass
        if hasattr(self, "response_language_box"):
            box = self.response_language_box
            box.blockSignals(True)
            box.setCurrentText(LANGUAGES.get(code, LANGUAGES["auto"]))
            box.blockSignals(False)
        if hasattr(self, "language_box"):
            box = self.language_box
            box.blockSignals(True)
            box.setCurrentText(LANGUAGES.get(code, LANGUAGES["auto"]))
            box.blockSignals(False)
        self._refresh_voice_labels()

    def _refresh_voice_warning(self):
        if not hasattr(self, "voice_warning_label"):
            return
        if self._active_engine_id() == "maya":
            self.voice_warning_label.setText(
                "Maya speaks English, Hindi and Marathi with its own "
                "voices. It needs about 10 GB of GPU memory."
            )
            self.voice_warning_label.setStyleSheet(
                f"color:{self.colors.get('muted', '')};"
            )
            return
        code = self._response_code()
        picked = None
        for lang, box in getattr(self, "voice_boxes", {}).items():
            if box.currentIndex() >= 0:
                picked = (lang, box.itemData(box.currentIndex()))
        if code == "auto":
            self.voice_warning_label.setText(
                "Automatic: JARVIS uses the voice for the language of each reply."
            )
            self.voice_warning_label.setStyleSheet(
                f"color:{self.colors.get('muted', '')};"
            )
            return
        # compatible installed voices for this response language
        catalog = getattr(Settings, "PIPER_VOICES", {})
        good = []
        for voice_id, info in catalog.items():
            if info.get("language") != code:
                continue
            if Path(info.get("path", "")).is_file():
                good.append(self._voice_label(voice_id, info))
        if not good:
            self.voice_warning_label.setText(
                "No voice is installed for this response language. "
                "Download one below, or pick another response language."
            )
            self.voice_warning_label.setStyleSheet(
                f"color:{self.colors.get('error', '#EF4444')};"
            )
            return
        selected = (self.voice_boxes.get(code) if code in getattr(self, "voice_boxes", {}) else None)
        selected_id = selected.itemData(selected.currentIndex()) if selected is not None and selected.currentIndex() >= 0 else None
        if selected_id and catalog.get(selected_id, {}).get("language") == code:
            self.voice_warning_label.setText(
                f"Selected voice is ready for {LANGUAGES[code]}."
            )
            self.voice_warning_label.setStyleSheet(
                f"color:{self.colors.get('success', '#22C55E')};"
            )
        else:
            self.voice_warning_label.setText(
                "This voice does not match the response language. "
                "Use one of these: " + "; ".join(good) + "."
            )
            self.voice_warning_label.setStyleSheet(
                f"color:{self.colors.get('warning', '#F59E0B')};"
            )

    def _combo(self, parent, values, current, command, width=260):
        box = QComboBox()
        box.addItems(values)
        box.setEditable(False)
        box.setMinimumWidth(width)
        box.currentTextChanged.connect(command)
        parent.addWidget(box, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return box

    # ------------------------------------------------------------------
    # pages
    # ------------------------------------------------------------------

    def _build_general(self, layout):
        layout_page = self._section(
            layout,
            "Appearance",
            "Make JARVIS look the way you like.",
        )

        # Two colour lists: dark colours and light colours. 6 in each.
        # Old saved keys (dark, cyan, blue, light) still work.
        current = self.app.prefs.get("theme", "OpenCode")
        if current not in qt_theme.PALETTES:
            current = "OpenCode"

        self._dark_theme_keys = list(qt_theme.DARK_THEMES)
        self._light_theme_keys = list(qt_theme.LIGHT_THEMES)
        dark_names = [qt_theme.PALETTES[k]["name"] for k in self._dark_theme_keys]
        light_names = [qt_theme.PALETTES[k]["name"] for k in self._light_theme_keys]

        self.theme_dark_box = self._combo(
            layout_page,
            dark_names,
            qt_theme.PALETTES[current]["name"],
            lambda _t="": self._theme_group_changed("dark"),
        )
        self.theme_light_box = self._combo(
            layout_page,
            light_names,
            qt_theme.PALETTES[current]["name"],
            lambda _t="": self._theme_group_changed("light"),
        )
        # Backwards-compatible name: some code reads theme_box.
        self.theme_box = self.theme_dark_box

        if current in self._dark_theme_keys:
            self.theme_dark_box.setCurrentIndex(
                self._dark_theme_keys.index(current)
            )
        elif current in self._light_theme_keys:
            self.theme_light_box.setCurrentIndex(
                self._light_theme_keys.index(current)
            )

        self.animation_var = Switch("Smooth animations")
        self.animation_var.setChecked(bool(self.app.prefs.get("animations", True)))
        self.animation_var.toggled.connect(self._animation_changed)
        self._check(
            layout_page,
            "Smooth animations",
            "Show small motion while thinking or recording.",
            self.animation_var,
        )

        # Response language lives in Voice & Responses. Keep this combo
        # hidden for compatibility; it is synced by _set_response_language.
        self.language_box = QComboBox()
        self.language_box.addItems(list(LANGUAGES.values()))
        self.language_box.setCurrentText(
            LANGUAGES.get(self._response_code(), LANGUAGES["auto"])
        )
        self.language_box.currentTextChanged.connect(self._language_changed)
        self.language_box.setVisible(False)
        layout.addWidget(self.language_box)

        layout_page = self._section(
            layout,
            "Startup",
            "Choose how the window opens. Saved for the next start.",
        )

        self.sidebar_var = Switch(
            "Expand the sidebar (labels and conversations)"
        )
        self.sidebar_var.setChecked(bool(self.app.prefs.get("sidebar", True)))
        self.sidebar_var.toggled.connect(self._sidebar_changed)
        self._check(
            layout_page,
            "Conversation sidebar",
            "Collapse it to icons for a wider chat area.",
            self.sidebar_var,
        )

        self.panel_var = Switch("Show the activity panel")
        self.panel_var.setChecked(bool(self.app.prefs.get("right_panel", True)))
        self.panel_var.toggled.connect(self._panel_changed)
        self._check(
            layout_page,
            "Activity panel",
            "See the connection and voice status at a glance.",
            self.panel_var,
        )

        layout.addWidget(
            QLabel(
                "JARVIS keeps all conversations on this computer."
            )
        )

    def _build_bars(self, layout):
        prefs = self.app.prefs

        self._section(
            layout,
            "Bars",
            "The left, right and bottom bars keep their own settings. "
            "Changes apply at once. Drag the divider in the main window "
            "to resize a bar with the mouse.",
        )

        left = self._section(
            layout,
            "Left bar",
            "Holds conversations and the code explorer.",
        )
        self.bars_left_var = Switch("Expand the left bar")
        self.bars_left_var.setChecked(bool(prefs.get("sidebar", True)))
        self.bars_left_var.toggled.connect(self._bars_left_toggled)
        self._check(
            left,
            "Expand the left bar",
            "Show labels and lists. Off keeps the narrow icon rail.",
            self.bars_left_var,
        )
        self.bars_left_width = QSpinBox()
        self.bars_left_width.setRange(200, 480)
        self.bars_left_width.setSuffix(" px")
        self.bars_left_width.setValue(
            max(200, min(480, int(prefs.get("sidebar_width", 240) or 240)))
        )
        self.bars_left_width.valueChanged.connect(
            self._bars_left_width_changed
        )
        self._row(
            left,
            "Width",
            "Width of the expanded left bar.",
            self.bars_left_width,
        )

        right = self._section(
            layout,
            "Right bar",
            "Shows activity, connection and voice state.",
        )
        self.bars_right_var = Switch("Show the right bar")
        self.bars_right_var.setChecked(bool(prefs.get("right_panel", True)))
        self.bars_right_var.toggled.connect(self._bars_right_toggled)
        self._check(
            right,
            "Show the right bar",
            "Off gives the chat more room.",
            self.bars_right_var,
        )
        self.bars_right_width = QSpinBox()
        self.bars_right_width.setRange(220, 480)
        self.bars_right_width.setSuffix(" px")
        self.bars_right_width.setValue(
            max(220, min(480, int(prefs.get("right_panel_width", 256) or 256)))
        )
        self.bars_right_width.valueChanged.connect(
            self._bars_right_width_changed
        )
        self._row(
            right,
            "Width",
            "Width of the right bar.",
            self.bars_right_width,
        )

        bottom = self._section(
            layout,
            "Bottom bar",
            "The CODE TOOLS bar in Code Studio. It holds Find, Terminal, "
            "Outline, Tools and Problems.",
        )
        self.bars_bottom_var = Switch("Show the CODE TOOLS bar")
        self.bars_bottom_var.setChecked(bool(prefs.get("code_tools_bar", True)))
        self.bars_bottom_var.toggled.connect(self._bars_bottom_toggled)
        self._check(
            bottom,
            "Show the CODE TOOLS bar",
            "Off hides the bar. Code shortcuts still work.",
            self.bars_bottom_var,
        )
        self.bars_bottom_height = QSpinBox()
        self.bars_bottom_height.setRange(140, 520)
        self.bars_bottom_height.setSuffix(" px")
        self.bars_bottom_height.setValue(
            max(140, min(520, int(prefs.get("code_tools_height", 190) or 190)))
        )
        self.bars_bottom_height.valueChanged.connect(
            self._bars_bottom_height_changed
        )
        self._row(
            bottom,
            "Panel height",
            "Height of the open tool panel in Code Studio.",
            self.bars_bottom_height,
        )

    def _sync_bar_switch(self, name, on):
        widget = getattr(self, name, None)
        if widget is None:
            return
        widget.blockSignals(True)
        widget.setChecked(bool(on))
        widget.blockSignals(False)

    def _bars_left_toggled(self, on):
        wanted = bool(on)
        if wanted != bool(self.app.prefs.get("sidebar", True)):
            self.app.toggle_sidebar()
        self._sync_bar_switch("sidebar_var", wanted)

    def _bars_right_toggled(self, on):
        wanted = bool(on)
        if wanted != bool(self.app.prefs.get("right_panel", True)):
            self.app.toggle_right_panel()
        self._sync_bar_switch("panel_var", wanted)

    def _bars_bottom_toggled(self, on):
        self.app.prefs.set("code_tools_bar", bool(on))
        if hasattr(self.app, "_apply_code_tools_bar"):
            self.app._apply_code_tools_bar()

    def _bars_left_width_changed(self, value):
        self.app.prefs.set("sidebar_width", int(value))
        if hasattr(self.app, "_apply_sidebar_width"):
            self.app._apply_sidebar_width()

    def _bars_right_width_changed(self, value):
        self.app.prefs.set("right_panel_width", int(value))
        if hasattr(self.app, "_apply_right_panel_width"):
            self.app._apply_right_panel_width()

    def _bars_bottom_height_changed(self, value):
        self.app.prefs.set("code_tools_height", int(value))
        if hasattr(self.app, "_apply_code_tools_height"):
            self.app._apply_code_tools_height()

    def _build_ai(self, layout):
        page = self._section(
            layout,
            "Local AI model",
            "JARVIS talks to LM Studio on this computer. Nothing is sent "
            "to an online service.",
        )

        self.model_box = QComboBox()
        self.model_box.addItem(str(Settings.LLM_MODEL))
        self.model_box.setEditable(False)
        self.model_box.setMinimumWidth(380)
        self.model_box.currentTextChanged.connect(self._model_changed)
        self._row(page, "Current model", "Used for new answers.", self.model_box)

        page = self._section(
            layout,
            "Answer style",
            "These settings apply to new answers. The conversation is kept.",
        )

        self.temperature_spin = QDoubleSpinBox()
        self.temperature_spin.setRange(0.0, 2.0)
        self.temperature_spin.setSingleStep(0.1)
        self.temperature_spin.setDecimals(1)
        self.temperature_spin.setValue(
            float(Settings.LLM_TEMPERATURE)
        )
        self.temperature_spin.setMinimumWidth(140)
        self.temperature_spin.valueChanged.connect(
            self._temperature_changed
        )
        self._row(
            page,
            "Creativity",
            "0 is focused. 1 is more creative. Most tasks work well at 0.7.",
            self.temperature_spin,
        )

        self.tokens_spin = QSpinBox()
        self.tokens_spin.setRange(0, 32768)
        self.tokens_spin.setSingleStep(128)
        self.tokens_spin.setSpecialValueText("Model default")
        self.tokens_spin.setSuffix(" tokens")
        self.tokens_spin.setValue(int(Settings.LLM_MAX_TOKENS or 0))
        self.tokens_spin.setMinimumWidth(180)
        self.tokens_spin.valueChanged.connect(self._tokens_changed)
        self._row(
            page,
            "Maximum answer",
            "0 lets the model choose the answer length.",
            self.tokens_spin,
        )

        page = self._section(
            layout,
            "Model status",
            "LM Studio must be running with a model loaded.",
        )

        self.ai_status = QLabel("Checking the connection…")
        self.ai_status.setFont(self.fonts["small"])
        self.ai_status.setWordWrap(True)
        self.ai_status.setStyleSheet(
            f"color:{self.colors['muted']}; background:transparent;"
        )
        page.addWidget(self.ai_status)

        buttons = QWidget()
        buttons_layout = QHBoxLayout(buttons)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(8)

        self.refresh_button = Button("Refresh models")
        self.refresh_button.clicked.connect(self.refresh_models)
        buttons_layout.addWidget(self.refresh_button)

        test_button = Button("Test connection")
        test_button.clicked.connect(self.refresh_models)
        buttons_layout.addWidget(test_button)

        page.addWidget(buttons)

        page = self._section(
            layout,
            "Connection",
            "LM Studio must be running with a model loaded.",
        )
        self._row(page, "Address", str(Settings.LM_STUDIO_BASE_URL))
        self._row(
            page,
            "How to change it",
            "Edit LM_STUDIO_BASE_URL in config/settings.py, then restart.",
        )

        self.refresh_models()

    def _build_voice(self, layout):
        page = self._section(
            layout,
            "Voice & Responses",
            "Speech runs on this computer. Text chat and spoken replies "
            "use the same response language.",
        )

        try:
            status = self.app.voice.status()
        except Exception:
            status = {}

        recognition = "Ready" if status.get("whisper") else "Unavailable"
        output = "Ready" if status.get("piper") else "Unavailable"

        self._row(page, "Speech recognition", recognition)
        self._row(page, "Spoken answers", output)

        row = self._row(
            page,
            "Microphone",
            "Choose the microphone JARVIS should listen to.",
        )
        self.microphones = []
        self.mic_box = QComboBox()
        self.mic_box.addItem("Default microphone")
        self.mic_box.setMinimumWidth(360)
        self.mic_box.currentIndexChanged.connect(self._mic_changed)
        row.layout().addWidget(self.mic_box, 0, Qt.AlignmentFlag.AlignLeft)

        refresh_mics = Button("Refresh microphones")
        refresh_mics.clicked.connect(self.load_microphones)
        page.addWidget(refresh_mics)

        page = self._section(
            layout,
            "Output Voice",
            "Choose the voice JARVIS uses for spoken replies. Only voices "
            "with a downloaded file can be picked.",
        )

        row = self._row(
            page,
            "Voice output",
            "Text always stays in the chat.",
        )
        self.mode_box = QComboBox()
        self.mode_box.addItems(list(VOICE_MODES.values()))
        self.mode_box.setCurrentText(VOICE_MODES[self.app.prefs.voice_mode])
        self.mode_box.currentTextChanged.connect(self._mode_changed)
        row.layout().addWidget(self.mode_box, 0, Qt.AlignmentFlag.AlignLeft)

        # Speech engine (TTS): Piper is always available. Maya 2
        # Native appears only when its service files are installed.
        # Switching unloads the other engine first (agent rule).
        row = self._row(
            page,
            "Speech engine",
            "Only one runs at a time. Piper stays as the fallback.",
        )
        self.engine_box = QComboBox()
        self.engine_box.setMinimumWidth(300)
        labels = {"piper": "Piper (works now, CPU voice)"}
        try:
            engines = list(self.app.voice.status().get("speech_engines") or [])
        except Exception:
            engines = ["piper"]
        if "maya" in engines:
            labels["maya"] = "Maya 2 Native (natural voice, GPU)"
        active_engine = "piper"
        try:
            active_engine = self.app.voice.status().get("speech_engine") or "piper"
        except Exception:
            pass
        saved_engine = str(self.app.prefs.get("speech_engine") or active_engine)
        for engine_id, label in labels.items():
            self.engine_box.addItem(label, engine_id)
        chosen = saved_engine if saved_engine in labels else active_engine
        for index in range(self.engine_box.count()):
            if self.engine_box.itemData(index) == chosen:
                self.engine_box.setCurrentIndex(index)
                break
        self.engine_box.currentIndexChanged.connect(self._engine_changed)
        row.layout().addWidget(
            self.engine_box, 0, Qt.AlignmentFlag.AlignLeft
        )
        self.engine_note = QLabel("")
        self.engine_note.setWordWrap(True)
        self.engine_note.setFont(self.fonts["small"])
        page.addWidget(self.engine_note)

        self.voice_boxes = {}
        self.voice_preview_buttons = {}

        for code, name in (("en", "English"), ("hi", "Hindi"), ("mr", "Marathi")):
            row = self._row(
                page,
                f"{name} voice",
                "Names come from the active speech engine.",
            )
            box = QComboBox()
            box.setMinimumWidth(300)
            box.currentIndexChanged.connect(
                lambda _i, c=code: self._voice_changed(c)
            )
            self._fill_voice_box(box, code)
            row.layout().addWidget(box, 0, Qt.AlignmentFlag.AlignLeft)
            self.voice_boxes[code] = box

            preview = Button("Preview Voice", kind="secondary")
            preview.setEnabled(box.isEnabled())
            preview.clicked.connect(
                lambda _checked=False, c=code: self._preview_voice(c)
            )
            row.layout().addWidget(
                preview, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            self.voice_preview_buttons[code] = preview

        self.voice_selected_label = QLabel("")
        self.voice_selected_label.setWordWrap(True)
        self.voice_selected_label.setFont(self.fonts["small"])
        page.addWidget(self.voice_selected_label)

        self.voice_warning_label = QLabel("")
        self.voice_warning_label.setWordWrap(True)
        self.voice_warning_label.setFont(self.fonts["small"])
        page.addWidget(self.voice_warning_label)

        hint = QLabel(self._voice_hint_text())
        hint.setWordWrap(True)
        hint.setFont(self.fonts["tiny"])
        hint.setStyleSheet(f"color:{self.colors['muted']};")
        page.addWidget(hint)
        self.voice_hint_label = hint

        copy_cmd = Button("Copy download command", kind="secondary", tool_tip="Copies a curl command for the selected voice.")
        copy_cmd.clicked.connect(self._copy_download_command)
        copy_cmd.setEnabled(self._active_engine_id() != "maya")
        page.addWidget(copy_cmd)
        self.copy_voice_command_button = copy_cmd

        page = self._section(
            layout,
            "Response Language",
            "This controls both text in chat and spoken replies. It does "
            "not change the language you speak or type.",
        )

        row = self._row(
            page,
            "JARVIS Response Language",
            "Automatic follows your message. A fixed choice always wins.",
        )
        self.response_language_box = QComboBox()
        self.response_language_box.setMinimumWidth(300)
        self.response_language_box.addItems(list(LANGUAGES.values()))
        self.response_language_box.setCurrentText(
            LANGUAGES.get(self._response_code(), LANGUAGES["auto"])
        )
        self.response_language_box.currentTextChanged.connect(
            self._response_language_changed
        )
        row.layout().addWidget(
            self.response_language_box, 0, Qt.AlignmentFlag.AlignLeft
        )

        self.response_language_label = QLabel("")
        self.response_language_label.setWordWrap(True)
        self.response_language_label.setFont(self.fonts["small"])
        page.addWidget(self.response_language_label)
        self._refresh_voice_labels()
        self.wake_var = Switch("Listen for “Hey Jarvis”")
        self.wake_var.setChecked(bool(self.app.prefs.get("wake_word")))
        self.wake_var.toggled.connect(self._wake_changed)
        self._check(
            page,
            "Wake word",
            "When on, you can start talking without pressing Speak.",
            self.wake_var,
        )

        test_voice = Button("Test voice")
        test_voice.clicked.connect(self.test_voice)
        page.addWidget(test_voice)

        self.load_microphones()

    def _build_computer(self, layout):
        page = self._section(
            layout,
            "Computer control",
            "Let JARVIS use the mouse, keyboard, applications and screen. "
            "Changes to the two permission switches apply after a restart.",
        )

        self.control_var = Switch("Allow computer control")
        self.control_var.setChecked(bool(Settings.COMPUTER_CONTROL_ENABLED))
        self.control_var.toggled.connect(self._control_changed)
        self._check(
            page,
            "Computer control",
            "Mouse, keyboard and application windows.",
            self.control_var,
        )

        self.screen_var = Switch("Allow screen reading")
        self.screen_var.setChecked(bool(Settings.SCREEN_CAPTURE_ENABLED))
        self.screen_var.toggled.connect(self._screen_changed)
        self._check(
            page,
            "Screen reading",
            "JARVIS takes one picture only when you ask, reads the text, "
            "then deletes the picture.",
            self.screen_var,
        )

        self.confirm_var = Switch("Ask before a risky action")
        self.confirm_var.setChecked(bool(Settings.TOOL_CONFIRM_DESTRUCTIVE))
        self.confirm_var.toggled.connect(self._confirm_changed)
        self._check(
            page,
            "Risky actions",
            "Shortcuts that can close a window or lock the computer need "
            "your confirmation.",
            self.confirm_var,
        )

        page.addWidget(
            QLabel(
                "JARVIS never runs shell commands, PowerShell or code from "
                "the model. Only registered tools can run."
            )
        )

    def _build_access(self, layout):
        page = self._section(
            layout,
            "Folders JARVIS can access",
            "JARVIS can only use the folders in this list. Read lets it list, "
            "open and read files. Change lets it create, write, rename, move "
            "or copy files. Everything outside this list stays blocked.",
        )

        if self.access_store is None:
            page.addWidget(
                QLabel(
                    "Access storage is unavailable. Restart JARVIS."
                )
            )
            return

        legend = QLabel(
            "Read = look at files  ·  Change = create or edit files"
        )
        legend.setFont(self.fonts["tiny"])
        legend.setStyleSheet(f"color:{self.colors['muted']};")
        page.addWidget(legend)

        self.access_table = CompactTable(0, 4, self)
        self.access_table.setObjectName("accessTable")
        self.access_table.setHorizontalHeaderLabels(
            ["Folder and location", "Read", "Change", "Status"]
        )
        self.access_table.setWordWrap(True)
        self.access_table.verticalHeader().setVisible(False)
        self.access_table.verticalHeader().setDefaultSectionSize(48)
        self.access_table.setAlternatingRowColors(True)
        self.access_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.access_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )
        self.access_table.setTextElideMode(Qt.ElideRight)
        self.access_table.setMinimumSize(0, 0)
        self.access_table.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Expanding
        )
        header = self.access_table.horizontalHeader()
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 58)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(2, 70)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(3, 96)
        page.addWidget(self.access_table, 1)

        buttons = QWidget()
        buttons_layout = QHBoxLayout(buttons)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(8)

        edit_button = Button("Change location", tool_tip="Point this row at a different folder")
        edit_button.clicked.connect(self._edit_selected_path)
        buttons_layout.addWidget(edit_button)

        remove_button = Button("Remove folder", tool_tip="Stop allowing JARVIS to use this folder")
        remove_button.clicked.connect(self._remove_selected)
        buttons_layout.addWidget(remove_button)

        buttons_layout.addStretch(1)
        page.addWidget(buttons)

        add_section = self._section(
            page,
            "Add a folder",
            "Pick a folder on this computer. Read is enough for looking at "
            "files. Turn on Change only if JARVIS should also create or "
            "edit files there.",
        )

        self.access_path_var = QLineEdit()
        self.access_path_var.setPlaceholderText("C:\\Users\\You\\Documents")
        self.access_path_var.setMinimumWidth(420)
        browse = Button("Browse…")
        browse.clicked.connect(self._browse_folder)
        add_section.addWidget(self.access_path_var)
        add_section.addWidget(browse)

        options = QWidget()
        options_layout = QHBoxLayout(options)
        options_layout.setContentsMargins(0, 0, 0, 0)
        options_layout.setSpacing(16)

        # The words are the buttons. No separate switch or label.
        self.access_read_var = Button("Read files (list, open, search)", kind="tertiary", tool_tip="Read files (list, open, search)")
        self.access_read_var.setObjectName("settingToggle")
        self.access_read_var.setCheckable(True)
        self.access_read_var.setChecked(True)
        self.access_modify_var = Button("Change files (create, write, rename, move, copy)", kind="tertiary", tool_tip="Change files (create, write, rename, move, copy)")
        self.access_modify_var.setObjectName("settingToggle")
        self.access_modify_var.setCheckable(True)
        self.access_modify_var.setChecked(True)
        options_layout.addWidget(self.access_read_var)
        options_layout.addWidget(self.access_modify_var)
        add_section.addWidget(options)

        add_button = Button("Add folder", kind="primary")
        add_button.clicked.connect(self._add_folder)
        add_section.addWidget(add_button)

        self.access_status = QLabel("")
        self.access_status.setFont(self.fonts["tiny"])
        self.access_status.setWordWrap(True)
        self.access_status.setStyleSheet(
            f"color:{self.colors['muted']}; background:transparent;"
        )
        add_section.addWidget(self.access_status)

        self._refresh_access()

    def _refresh_access(self):
        if not hasattr(self, "access_table"):
            return

        self.access_table.setRowCount(0)
        self._access_paths = []

        if self.access_store is None:
            self.access_status.setText("Access storage is unavailable.")
            return

        entries = self.access_store.entries()

        if not entries:
            self.access_status.setText("No folders yet. Add one above.")
            return

        for row, entry in enumerate(entries):
            self.access_table.insertRow(row)
            self._access_paths.append(entry.path)

            path_text = str(entry.path)
            if len(path_text) > 58:
                path_text = path_text[:26].rstrip() + "…" + path_text[-28:].lstrip()

            label = entry.name + ("  (default)" if entry.is_default else "")
            folder_item = QTableWidgetItem(f"{label}\n{path_text}")
            folder_item.setToolTip(f"{entry.name}\n{entry.path}")
            self.access_table.setItem(row, 0, folder_item)

            read_check = Switch()
            read_check.setToolTip(
                "Allow JARVIS to list, open and read files in this folder"
            )
            read_check.setChecked(bool(entry.can_read))
            read_check.stateChanged.connect(
                lambda checked, path=entry.path: self._set_permission(
                    path, "read", bool(checked)
                )
            )
            self.access_table.setCellWidget(row, 1, read_check)

            modify_check = Switch()
            modify_check.setToolTip(
                "Allow JARVIS to create, write, rename, move or copy files "
                "in this folder"
            )
            modify_check.setChecked(bool(entry.can_modify))
            modify_check.stateChanged.connect(
                lambda checked, path=entry.path: self._set_permission(
                    path, "modify", bool(checked)
                )
            )
            self.access_table.setCellWidget(row, 2, modify_check)

            if entry.path.is_dir():
                status = "Available"
            elif entry.path.exists():
                status = "Not a folder"
            else:
                status = "Missing"
            status_item = QTableWidgetItem(status)
            status_item.setToolTip(
                str(entry.path)
                if entry.path.is_dir()
                else f"This path is not available:\n{entry.path}"
            )
            if not entry.path.is_dir():
                status_item.setForeground(QColor(self.colors["error"]))
            self.access_table.setItem(row, 3, status_item)

        count = len(entries)
        noun = "folder" if count == 1 else "folders"
        self.access_status.setText(
            f"{count} {noun}. Change a location if a path moved."
        )
        if entries:
            self.access_table.setCurrentCell(0, 0)

    def _selected_entry(self):
        row = self.access_table.currentRow()
        if 0 <= row < len(self._access_paths):
            return self._access_paths[row]
        return None

    def _set_permission(self, path, mode, value):
        if self.access_store is None:
            return

        try:
            entry = self.access_store.get(path)
            if entry is None:
                return

            if mode == "read":
                self.access_store.set_permissions(
                    path,
                    can_read=bool(value),
                    can_modify=bool(entry.can_modify and value),
                )
            else:
                self.access_store.set_permissions(
                    path, can_read=True, can_modify=bool(value)
                )
        except FolderAccessError as error:
            self.access_status.setText(str(error))
            return

        self._refresh_access()
        self.access_status.setText("Permissions saved.")

    def _add_folder(self):
        if self.access_store is None:
            return

        path = self.access_path_var.text().strip()

        if not path:
            self.access_status.setText("Choose or type a folder path first.")
            return

        try:
            self.access_store.add(
                path,
                can_read=bool(self.access_read_var.isChecked()),
                can_modify=bool(self.access_modify_var.isChecked()),
            )
        except FolderAccessError as error:
            self.access_status.setText(str(error))
            return

        self.access_path_var.clear()
        self._refresh_access()
        self.access_status.setText(f"Added {path}.")

    def _browse_folder(self):
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Choose a folder for JARVIS",
        )
        if chosen:
            self.access_path_var.setText(chosen)

    def _edit_selected_path(self):
        path = self._selected_entry()
        if path is None:
            self.access_status.setText("Select a folder first.")
            return

        dialog = FolderPathDialog(self, "Update folder path", str(path))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_path = dialog.path()
        if not new_path:
            return

        try:
            self.access_store.update_path(path, new_path.strip())
        except FolderAccessError as error:
            self.access_status.setText(str(error))
            return

        self._refresh_access()
        self.access_status.setText(f"Updated {new_path.strip()}.")

    def _remove_selected(self):
        path = self._selected_entry()
        if path is None:
            self.access_status.setText("Select a folder first.")
            return

        answer = QMessageBox.question(
            self,
            "Remove folder",
            f"Remove access to\n\n{path}\n\nJARVIS will no longer use this folder.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        try:
            self.access_store.remove(path)
        except FolderAccessError as error:
            self.access_status.setText(str(error))
            return

        self._refresh_access()
        self.access_status.setText("Removed.")

    def _build_hud(self, layout):
        prefs = self.app.prefs

        page = self._section(
            layout,
            "Floating HUD",
            "A small window that stays over other apps. It uses the same "
            "conversation, model and voice as the main window. Closing it "
            "does not close JARVIS.",
        )

        self.hud_enabled_var = Switch("Enable HUD")
        self.hud_enabled_var.setChecked(bool(prefs.get("hud_enabled", True)))
        self.hud_enabled_var.toggled.connect(self._hud_changed)
        self._check(page, "Enable HUD", "Show the floating window. Turn off to remove it. JARVIS keeps running.", self.hud_enabled_var)

        self.hud_top_var = Switch("Always on top")
        self.hud_top_var.setChecked(bool(prefs.get("hud_always_on_top", True)))
        self.hud_top_var.toggled.connect(self._hud_changed)
        self._check(page, "Always on top", "Stay above other windows. Off means other windows can cover the HUD.", self.hud_top_var)

        self.hud_launch_var = Switch("Open HUD on start")
        self.hud_launch_var.setChecked(bool(prefs.get("hud_launch_on_start", False)))
        self.hud_launch_var.toggled.connect(self._hud_changed)
        self._check(page, "Open HUD on start", "Show the HUD as soon as JARVIS starts.", self.hud_launch_var)

        self.hud_voice_var = Switch("Voice in HUD")
        self.hud_voice_var.setChecked(bool(prefs.get("hud_voice", True)))
        self.hud_voice_var.toggled.connect(self._hud_changed)
        self._check(page, "Voice in HUD", "Use the microphone buttons in the HUD (small and full size).", self.hud_voice_var)

        self.hud_activity_var = Switch("Show activity")
        self.hud_activity_var.setChecked(bool(prefs.get("hud_show_activity", True)))
        self.hud_activity_var.toggled.connect(self._hud_changed)
        self._check(page, "Show activity", "Show status, steps and recent activity in the HUD. Approval prompts always show.", self.hud_activity_var)

        self.hud_notifications_var = Switch("HUD notifications")
        self.hud_notifications_var.setChecked(bool(prefs.get("hud_notifications", True)))
        self.hud_notifications_var.toggled.connect(self._hud_changed)
        self._check(page, "HUD notifications", "Small notes for finished tasks, approval waits, failures and disconnects. Dismiss with the X or Esc.", self.hud_notifications_var)

        self.hud_screen_var = Switch("Allow screen reading in HUD")
        self.hud_screen_var.setChecked(bool(prefs.get("hud_screen_permission", False)))
        self.hud_screen_var.toggled.connect(self._hud_changed)
        self._check(
            page,
            "Allow screen reading in HUD",
                        "Only when you press the screen button. You pick entire "
            "screen, one window, or an area, see a preview, then JARVIS "
            "analyses it with a loaded vision model, or reads text with "
            "OCR if none is loaded. Nothing runs in the background.",
            self.hud_screen_var,
        )

        # Shortcut: QKeySequenceEdit records the real keys.
        from PySide6.QtWidgets import QKeySequenceEdit

        self.hud_shortcut_edit = QKeySequenceEdit()
        seq = str(prefs.get("hud_shortcut", "Ctrl+Shift+H") or "")
        if seq:
            self.hud_shortcut_edit.setKeySequence(QKeySequence(seq))
        self.hud_shortcut_edit.keySequenceChanged.connect(self._hud_shortcut_changed)
        self._row(page, "Show / hide shortcut", "Press keys, then they are saved.", self.hud_shortcut_edit)
        self.hud_shortcut_error = QLabel("")
        self.hud_shortcut_error.setObjectName("hudError")
        self.hud_shortcut_error.setWordWrap(True)
        self.hud_shortcut_error.setVisible(False)
        page.addWidget(self.hud_shortcut_error)

        # Transparency 40..100
        self.hud_transparency_spin = QSpinBox()
        self.hud_transparency_spin.setRange(40, 100)
        self.hud_transparency_spin.setSuffix(" %")
        self.hud_transparency_spin.setValue(int(prefs.get("hud_transparency", 95)))
        self.hud_transparency_spin.valueChanged.connect(self._hud_transparency_changed)
        self._row(page, "Transparency", "100 is solid. Lower is see-through.", self.hud_transparency_spin)

        # Position / size are saved by dragging. Show them read-only + reset.
        pos = prefs.get("hud_position")
        size = prefs.get("hud_size")
        pos_text = f"{pos[0]}, {pos[1]}" if isinstance(pos, (list, tuple)) else "default"
        size_text = f"{size[0]} x {size[1]}" if isinstance(size, (list, tuple)) else "default"
        self.hud_position_label = QLabel(f"Position: {pos_text}   Size: {size_text}")
        page.addWidget(self.hud_position_label)

        reset = Button("Reset HUD position and size")
        reset.clicked.connect(self._hud_reset_geometry)
        page.addWidget(reset)

        show = Button("Show HUD now")
        show.clicked.connect(self._hud_show_now)
        page.addWidget(show)

        page.addWidget(
            QLabel(
                "Tip: The shortcut is a Windows global shortcut. It works "
                "even when another app is in front or JARVIS is minimized. "
                "If another app already uses those keys, JARVIS shows an "
                "error here and keeps the old shortcut working in JARVIS."
            )
        )

        page.addWidget(
            QLabel(
                "Keys in the HUD: Enter sends. Shift+Enter new line. "
                "Ctrl+L focuses the message box. Ctrl+Shift+M mic on/off. "
                "Ctrl+Shift+N new chat. Esc closes a note or panel. "
                "The show/hide shortcut above works in every app."
            )
        )

    def _hud_push(self):
        self.app.prefs.set("hud_enabled", bool(self.hud_enabled_var.isChecked()), save=False)
        self.app.prefs.set("hud_always_on_top", bool(self.hud_top_var.isChecked()), save=False)
        self.app.prefs.set("hud_launch_on_start", bool(self.hud_launch_var.isChecked()), save=False)
        self.app.prefs.set("hud_voice", bool(self.hud_voice_var.isChecked()), save=False)
        self.app.prefs.set("hud_show_activity", bool(self.hud_activity_var.isChecked()), save=False)
        self.app.prefs.set("hud_notifications", bool(self.hud_notifications_var.isChecked()), save=False)
        self.app.prefs.set("hud_screen_permission", bool(self.hud_screen_var.isChecked()), save=False)
        self.app.prefs.save()
        if hasattr(self.app, "_refresh_hud_after_settings"):
            self.app._refresh_hud_after_settings()

    def _hud_changed(self, _checked=False):
        self._hud_push()

    def _hud_shortcut_changed(self, _seq=None):
        seq = self.hud_shortcut_edit.keySequence().toString()
        error_label = getattr(self, "hud_shortcut_error", None)

        if hasattr(self.app, "set_hud_shortcut"):
            ok, error = self.app.set_hud_shortcut(seq)
        else:
            self.app.prefs.set("hud_shortcut", seq)
            ok, error = True, ""

        if error_label is not None:
            if error:
                error_label.setText(error)
                error_label.setVisible(True)
            else:
                error_label.setText("")
                error_label.setVisible(False)

        if not ok:
            # Registration failed (for example keys already in use).
            # Restore the recorder to the last working shortcut so the
            # UI never pretends the new one is active. The app fallback
            # in the main window still covers in-JARVIS use.
            last = str(getattr(
                self.app, "_hud_last_good_shortcut", ""
            ) or "")
            if last and last != seq:
                self.hud_shortcut_edit.blockSignals(True)
                self.hud_shortcut_edit.setKeySequence(QKeySequence(last))
                self.hud_shortcut_edit.blockSignals(False)
            return

        # Main window already remembers the last accepted shortcut.

    def _hud_transparency_changed(self, value):
        self.app.prefs.set("hud_transparency", int(value), save=False)
        self.app.prefs.save()
        hud = getattr(self.app, "hud", None)
        if hud is not None:
            hud.apply_prefs()

    def _hud_reset_geometry(self):
        self.app.prefs.set("hud_position", None, save=False)
        self.app.prefs.set("hud_size", None, save=False)
        self.app.prefs.set("hud_collapsed", False, save=False)
        self.app.prefs.save()
        self.hud_position_label.setText("Position: default   Size: default")
        hud = getattr(self.app, "hud", None)
        if hud is not None:
            hud._collapsed = False
            hud._expanded_size = None
            hud._restore_geometry()
            hud._apply_collapse_restored()

    def _hud_show_now(self):
        if hasattr(self.app, "show_hud"):
            self.app.show_hud()

    def _build_saarthi(self, layout):
        colors = self.colors
        self._saarthi_last_success = None
        page = self._section(
            layout,
            "Saarthi Studio connection",
            "JARVIS talks to Saarthi Studio only through its local HTTPS Host API. "
            "The connection is configured in the environment and stays off by default.",
        )
        self.saarthi_status_label = QLabel("Checking…")
        self.saarthi_status_label.setWordWrap(True)
        self.saarthi_status_label.setFont(self.fonts["bold"])
        page.addWidget(self.saarthi_status_label)

        self.saarthi_enabled_label = QLabel("")
        page.addWidget(self.saarthi_enabled_label)
        self.saarthi_host_label = QLabel("")
        self.saarthi_host_label.setWordWrap(True)
        self.saarthi_host_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        page.addWidget(self.saarthi_host_label)
        self.saarthi_tls_label = QLabel("")
        self.saarthi_tls_label.setWordWrap(True)
        page.addWidget(self.saarthi_tls_label)
        self.saarthi_last_label = QLabel("Last successful connection: Never")
        page.addWidget(self.saarthi_last_label)
        self.saarthi_error_label = QLabel("")
        self.saarthi_error_label.setWordWrap(True)
        self.saarthi_error_label.setStyleSheet(f"color:{colors['error_text']};")
        page.addWidget(self.saarthi_error_label)

        self.saarthi_check_button = Button(
            "Check connection", kind="secondary", icon_name="refresh",
            colors=colors,
        )
        self.saarthi_check_button.clicked.connect(self._saarthi_check_clicked)
        page.addWidget(self.saarthi_check_button, 0, Qt.AlignLeft)

        note = QLabel(
            "HTTPS and loopback only. TLS certificate verification is always on "
            "and cannot be disabled here. The bearer token is read only from "
            "SAARTHI_HOST_TOKEN, is never displayed, and is never stored in "
            "JARVIS preferences. Connection checks run in the background."
        )
        note.setWordWrap(True)
        note.setFont(self.fonts["small"])
        note.setStyleSheet(f"color:{colors['muted']};")
        page.addWidget(note)

        tip = QLabel(
            "To change the address or token, set SAARTHI_ENABLED, "
            "SAARTHI_HOST_API_URL and SAARTHI_HOST_TOKEN in the environment, "
            "then restart JARVIS. Task submission and run controls are on the "
            "Saarthi page in the main window."
        )
        tip.setWordWrap(True)
        tip.setFont(self.fonts["small"])
        tip.setStyleSheet(f"color:{colors['muted']};")
        page.addWidget(tip)

        self._saarthi_timer = QTimer(self)
        self._saarthi_timer.setInterval(500)
        self._saarthi_timer.timeout.connect(self._refresh_saarthi_status)
        self._saarthi_timer.start()
        self._refresh_saarthi_status()

    def _saarthi_worker(self):
        return getattr(getattr(self.app, "service", None), "saarthi", None)

    def _saarthi_check_clicked(self):
        worker = self._saarthi_worker()
        if worker is None:
            self._refresh_saarthi_status()
            return
        try:
            worker.request_check()
        except Exception:
            pass
        self.saarthi_status_label.setText("Connecting…")
        QTimer.singleShot(150, self._refresh_saarthi_status)

    def _refresh_saarthi_status(self):
        if not hasattr(self, "saarthi_status_label") or self._closed:
            return
        from app.saarthi.ui_model import connection_view

        worker = self._saarthi_worker()
        config = getattr(worker, "config", None)
        enabled = bool(config.enabled) if config is not None else False
        host = str(config.base_url) if config is not None else "Not configured"
        if worker is None and not enabled:
            try:
                from app.saarthi.config import SaarthiConfig

                fallback = SaarthiConfig.from_env()
                enabled = bool(fallback.enabled)
                host = str(fallback.base_url)
            except Exception:
                pass
        self.saarthi_enabled_label.setText(
            "Saarthi integration: Enabled"
            if enabled else "Saarthi integration: Disabled"
        )
        self.saarthi_host_label.setText(f"Host API address: {host}")
        self.saarthi_tls_label.setText(
            "TLS verification status: On — certificate verification is required"
        )
        status = None
        checking = False
        if worker is not None:
            try:
                status = worker.last_status()
            except Exception:
                status = None
            try:
                checking = bool(worker.polling)
            except Exception:
                checking = False
        view = connection_view(enabled, status, checking=checking)
        self.saarthi_status_label.setText(f"Connection status: {view['label']}")
        error = ""
        if isinstance(status, dict):
            error = str(status.get("error_message") or "") if "error_category" in status else ""
            if view["key"] == "connected":
                self._saarthi_last_success = time.strftime("%Y-%m-%d %H:%M:%S")
        self.saarthi_error_label.setText(error)
        self.saarthi_error_label.setVisible(bool(error))
        self.saarthi_last_label.setText(
            "Last successful connection: "
            + (self._saarthi_last_success or "Never in this session")
        )
        self.saarthi_check_button.setEnabled(worker is not None and enabled)
        self.saarthi_check_button.setText(
            "Reconnect" if view["key"] != "connected" else "Check connection"
        )

    def _build_about(self, layout):
        page = self._section(layout, "JARVIS")
        version = QLabel(
            f"Version {APP_VERSION}\n\nA local personal assistant for Windows. It can "
            "talk, listen, control applications and help with code, using a "
            "model that runs on this computer."
        )
        version.setWordWrap(True)
        page.addWidget(version)

        page = self._section(layout, "Privacy")
        privacy = QLabel(
            "Conversations, preferences and backups stay in this project "
            "folder. Folder permissions are stored in "
            "memory/folder_access.db. Weather and web answers use the "
            "internet only when you ask for them."
        )
        privacy.setWordWrap(True)
        page.addWidget(privacy)

        page = self._section(layout, "Keyboard shortcuts")
        for keys, action in (
            ("Ctrl + N", "New conversation"),
            ("Ctrl + K", "Search conversations"),
            ("Ctrl + ,", "Open settings"),
            ("Enter", "Send a message"),
            ("Shift + Enter", "New line"),
            ("Escape", "Stop recording, speech or an answer"),
        ):
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            keys_label = QLabel(keys)
            keys_label.setMinimumWidth(150)
            keys_label.setFont(self.fonts["small"])
            action_label = QLabel(action)
            action_label.setFont(self.fonts["small"])
            action_label.setStyleSheet(
                f"color:{self.colors['muted']};"
            )
            row_layout.addWidget(keys_label)
            row_layout.addWidget(action_label, 1)
            page.addWidget(row)

        close = Button("Close settings", kind="primary")
        close.clicked.connect(self.accept)
        layout.addWidget(close)

    def showEvent(self, event):
        # A reused dialog must accept worker results again.
        self._closed = False
        super().showEvent(event)
        # Refresh the visible page so saved values are current.
        try:
            current = self.stack.currentWidget()
            for key, (scroll, _layout, _t, _d) in self._pages.items():
                if scroll is current:
                    self._ensure_page_built(key)
                    if key in self._built_pages:
                        self._refresh_saved_values(key)
                    break
        except Exception:
            pass

    def done(self, result):
        self._closed = True
        super().done(result)

    def closeEvent(self, event):
        self._closed = True
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # callbacks
    # ------------------------------------------------------------------

    def _ensure_page_built(self, key):
        """Build one settings page the first time it is shown."""
        if key in self._built_pages or key not in self._page_builders:
            return
        self._built_pages.add(key)
        _title, _desc, builder = self._page_builders[key]
        layout = self._pages[key][1]
        builder(layout)

    def _set_checked(self, widget, value):
        if widget is None:
            return
        widget.blockSignals(True)
        widget.setChecked(bool(value))
        widget.blockSignals(False)

    def _set_box_index(self, box, index):
        if box is None or index is None or index < 0:
            return
        box.blockSignals(True)
        box.setCurrentIndex(index)
        box.blockSignals(False)

    def _set_box_text(self, box, text):
        if box is None:
            return
        box.blockSignals(True)
        box.setCurrentText(text)
        box.blockSignals(False)

    def _refresh_saved_values(self, key):
        """Show saved values again on a reused dialog.

        Pages build once. A later open must not show old values.
        All widgets use blocked signals here: refresh never saves
        and never restarts voice or changes the model.
        """
        prefs = self.app.prefs

        if key == "general":
            current = prefs.get("theme", "OpenCode")
            if current not in qt_theme.PALETTES:
                current = "OpenCode"
            if hasattr(self, "_dark_theme_keys") and hasattr(self, "theme_dark_box"):
                if current in self._dark_theme_keys:
                    self._set_box_index(
                        self.theme_dark_box,
                        self._dark_theme_keys.index(current),
                    )
            if hasattr(self, "_light_theme_keys") and hasattr(self, "theme_light_box"):
                if current in self._light_theme_keys:
                    self._set_box_index(
                        self.theme_light_box,
                        self._light_theme_keys.index(current),
                    )
            self._set_checked(
                getattr(self, "animation_var", None),
                prefs.get("animations", True),
            )
            self._set_checked(
                getattr(self, "sidebar_var", None),
                prefs.get("sidebar", True),
            )
            self._set_checked(
                getattr(self, "panel_var", None),
                prefs.get("right_panel", True),
            )
            self._set_box_text(
                getattr(self, "language_box", None),
                LANGUAGES.get(self._response_code(), LANGUAGES["auto"]),
            )

        elif key == "ai":
            model = prefs.get("model") or str(Settings.LLM_MODEL or "")
            box = getattr(self, "model_box", None)
            if box is not None and model:
                index = box.findText(model)
                if index >= 0:
                    self._set_box_index(box, index)
                else:
                    box.blockSignals(True)
                    box.clear()
                    box.addItem(model)
                    box.setCurrentIndex(0)
                    box.blockSignals(False)
            spin = getattr(self, "temperature_spin", None)
            if spin is not None:
                saved = prefs.get("temperature")
                value = (
                    float(saved)
                    if isinstance(saved, (int, float))
                    else float(Settings.LLM_TEMPERATURE)
                )
                spin.blockSignals(True)
                spin.setValue(max(0.0, min(2.0, value)))
                spin.blockSignals(False)
            spin = getattr(self, "tokens_spin", None)
            if spin is not None:
                saved = prefs.get("max_tokens")
                value = (
                    int(saved)
                    if isinstance(saved, int)
                    else int(Settings.LLM_MAX_TOKENS or 0)
                )
                spin.blockSignals(True)
                spin.setValue(max(0, value))
                spin.blockSignals(False)

        elif key == "voice":
            self._set_box_text(
                getattr(self, "mode_box", None),
                VOICE_MODES[prefs.voice_mode],
            )
            self._set_box_text(
                getattr(self, "response_language_box", None),
                LANGUAGES.get(self._response_code(), LANGUAGES["auto"]),
            )
            self._set_checked(
                getattr(self, "wake_var", None),
                prefs.get("wake_word", False),
            )
            choices = prefs.get("voice_choices") or {}
            for code, box in getattr(self, "voice_boxes", {}).items():
                voice_id = choices.get(code)
                if not voice_id:
                    continue
                for index in range(box.count()):
                    if box.itemData(index) == voice_id:
                        self._set_box_index(box, index)
                        break
            self._refresh_voice_labels()

        elif key == "hud":
            self._set_checked(getattr(self, "hud_enabled_var", None), prefs.get("hud_enabled", True))
            self._set_checked(getattr(self, "hud_top_var", None), prefs.get("hud_always_on_top", True))
            self._set_checked(getattr(self, "hud_launch_var", None), prefs.get("hud_launch_on_start", False))
            self._set_checked(getattr(self, "hud_voice_var", None), prefs.get("hud_voice", True))
            self._set_checked(getattr(self, "hud_activity_var", None), prefs.get("hud_show_activity", True))
            self._set_checked(getattr(self, "hud_notifications_var", None), prefs.get("hud_notifications", True))
            self._set_checked(getattr(self, "hud_screen_var", None), prefs.get("hud_screen_permission", False))
            edit = getattr(self, "hud_shortcut_edit", None)
            if edit is not None:
                edit.blockSignals(True)
                seq = str(prefs.get("hud_shortcut", "Ctrl+Shift+H") or "")
                edit.setKeySequence(QKeySequence(seq) if seq else QKeySequence())
                edit.blockSignals(False)
            err = getattr(self, "hud_shortcut_error", None)
            if err is not None:
                live_err = str(getattr(self.app, "_hud_hotkey_error", "") or "")
                if live_err:
                    err.setText(live_err)
                    err.setVisible(True)
                else:
                    err.setText("")
                    err.setVisible(False)
            spin = getattr(self, "hud_transparency_spin", None)
            if spin is not None:
                spin.blockSignals(True)
                spin.setValue(int(prefs.get("hud_transparency", 95)))
                spin.blockSignals(False)
            label = getattr(self, "hud_position_label", None)
            if label is not None:
                pos = prefs.get("hud_position")
                size = prefs.get("hud_size")
                pos_text = f"{pos[0]}, {pos[1]}" if isinstance(pos, (list, tuple)) else "default"
                size_text = f"{size[0]} x {size[1]}" if isinstance(size, (list, tuple)) else "default"
                label.setText(f"Position: {pos_text}   Size: {size_text}")

        elif key == "bars":
            self._set_checked(
                getattr(self, "bars_left_var", None),
                prefs.get("sidebar", True),
            )
            self._set_checked(
                getattr(self, "bars_right_var", None),
                prefs.get("right_panel", True),
            )
            self._set_checked(
                getattr(self, "bars_bottom_var", None),
                prefs.get("code_tools_bar", True),
            )
            for name, key_name, default, low, high in (
                ("bars_left_width", "sidebar_width", 240, 200, 480),
                ("bars_right_width", "right_panel_width", 256, 220, 480),
                ("bars_bottom_height", "code_tools_height", 190, 140, 520),
            ):
                spin = getattr(self, name, None)
                if spin is None:
                    continue
                try:
                    value = int(prefs.get(key_name, default) or default)
                except (TypeError, ValueError):
                    value = default
                spin.blockSignals(True)
                spin.setValue(max(low, min(high, value)))
                spin.blockSignals(False)

        elif key == "computer":
            control = prefs.get("computer_control")
            self._set_checked(
                getattr(self, "control_var", None),
                Settings.COMPUTER_CONTROL_ENABLED
                if control is None
                else control,
            )
            screen = prefs.get("screen_capture")
            self._set_checked(
                getattr(self, "screen_var", None),
                Settings.SCREEN_CAPTURE_ENABLED if screen is None else screen,
            )
            confirm = prefs.get("confirm_destructive")
            self._set_checked(
                getattr(self, "confirm_var", None),
                Settings.TOOL_CONFIRM_DESTRUCTIVE
                if confirm is None
                else confirm,
            )

    def _show_page(self, current, previous=None):
        if isinstance(current, str):
            key = current
        else:
            key = (
                current.data(Qt.ItemDataRole.UserRole)
                if current is not None
                else None
            )
        if key is None or key not in self._pages:
            return

        was_built = key in self._built_pages
        self._ensure_page_built(key)
        self.stack.setCurrentWidget(self._pages[key][0])
        if was_built:
            # Reused dialog: show saved values, then refresh live lists.
            self._refresh_saved_values(key)
            if key == "ai" and hasattr(self, "refresh_models"):
                self.refresh_models()
            elif key == "voice" and hasattr(self, "load_microphones"):
                self.load_microphones()
            elif key == "access" and hasattr(self, "_refresh_access"):
                self._refresh_access()
            elif key == "saarthi" and hasattr(self, "_refresh_saarthi_status"):
                self._refresh_saarthi_status()

        if isinstance(current, str) and hasattr(self, "nav"):
            for row in range(self.nav.count()):
                item = self.nav.item(row)
                if item.data(Qt.ItemDataRole.UserRole) == key:
                    self.nav.blockSignals(True)
                    self.nav.setCurrentRow(row)
                    self.nav.blockSignals(False)
                    break

    def _apply_theme_key(self, key):
        self.app.set_theme(key)
        self.colors = self.app.colors
        self.setStyleSheet(qt_theme.stylesheet(self.colors))
        # Colour dots and labels use the new palette.
        try:
            self._refresh_theme_swatches()
        except Exception:
            pass
        # Keep both boxes in step without firing their handlers twice.
        for box, keys in (
            (getattr(self, "theme_dark_box", None), getattr(self, "_dark_theme_keys", [])),
            (getattr(self, "theme_light_box", None), getattr(self, "_light_theme_keys", [])),
        ):
            if box is not None and key in keys:
                box.blockSignals(True)
                box.setCurrentIndex(keys.index(key))
                box.blockSignals(False)

    def _theme_group_changed(self, _group):
        box = self.theme_dark_box if _group == "dark" else self.theme_light_box
        keys = self._dark_theme_keys if _group == "dark" else self._light_theme_keys
        idx = box.currentIndex()
        if 0 <= idx < len(keys):
            self._apply_theme_key(keys[idx])

    def _theme_changed(self, text):
        # Kept for old callers. text is a palette display name.
        for key, palette in qt_theme.PALETTES.items():
            if palette["name"] == text:
                self._apply_theme_key(key)
                return

    def _refresh_theme_swatches(self):
        pass

    def _animation_changed(self):
        self.app.prefs.set("animations", bool(self.animation_var.isChecked()))

    def _language_changed(self, text):
        code = "auto"
        for key, value in LANGUAGES.items():
            if value == text:
                code = key
                break
        self._set_response_language(code)

    def _sidebar_changed(self):
        wanted = bool(self.sidebar_var.isChecked())
        if wanted != bool(self.app.prefs.get("sidebar", True)):
            self.app.toggle_sidebar()
        self._sync_bar_switch("bars_left_var", wanted)

    def _panel_changed(self):
        wanted = bool(self.panel_var.isChecked())
        if wanted != bool(self.app.prefs.get("right_panel", True)):
            self.app.toggle_right_panel()
        self._sync_bar_switch("bars_right_var", wanted)

    def _model_changed(self, text):
        model = text.strip()
        if not model:
            return

        Settings.LLM_MODEL = model
        self.app.prefs.set("model", model)
        llm = getattr(self.app.service.assistant, "llm", None)
        if llm is not None:
            llm.model = model
        self.ai_status.setText(f"New answers will use {model}.")

    def _temperature_changed(self, value):
        temperature = max(0.0, min(2.0, float(value)))
        Settings.LLM_TEMPERATURE = temperature
        self.app.prefs.set("temperature", temperature)

        if hasattr(self, "ai_status"):
            self.ai_status.setText(
                f"New answers will use creativity {temperature:.1f}."
            )

    def _tokens_changed(self, value):
        tokens = max(0, int(value))
        Settings.LLM_MAX_TOKENS = tokens
        self.app.prefs.set("max_tokens", tokens)

        if hasattr(self, "ai_status"):
            if tokens:
                message = f"New answers can use up to {tokens} tokens."
            else:
                message = "New answers use the model's default length."

            self.ai_status.setText(message)

    def refresh_models(self):
        if self._closed:
            return

        self.ai_status.setText("Checking LM Studio…")

        def worker():
            models, error = probe_lmstudio()
            if not self._closed:
                try:
                    self.models_ready.emit(models, error)
                except RuntimeError:
                    # The dialog was deleted while the probe was running.
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def _models_ready(self, models, error):
        if self._closed:
            return

        if error:
            self.ai_status.setText(
                "LM Studio is not reachable. Start LM Studio and load a model."
            )
            return

        if not models:
            self.ai_status.setText("Connected, but no model is loaded.")
            return

        self.model_box.clear()
        self.model_box.addItems([str(model) for model in models])

        if Settings.LLM_MODEL not in [str(model) for model in models]:
            self.model_box.setCurrentIndex(0)
            self._model_changed(self.model_box.currentText())

        self.ai_status.setText("Connected. Choose a model above.")

    def load_microphones(self):
        if self._closed:
            return

        def worker():
            rows = []
            error = ""

            try:
                import sounddevice as sd

                for index, info in enumerate(sd.query_devices()):
                    if info.get("max_input_channels", 0) > 0:
                        rows.append(f"{index}: {info.get('name', 'Input')}")
            except Exception as problem:
                error = str(problem)

            if self._closed:
                return
            try:
                self.mics_ready.emit(rows, error)
            except RuntimeError:
                # The dialog was deleted while the query was running.
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _set_microphones(self, rows, error):
        if self._closed:
            return

        self.microphones = rows
        current = self.mic_box.currentText()
        self.mic_box.blockSignals(True)
        self.mic_box.clear()
        self.mic_box.addItem(["Default microphone"] + rows)
        self.mic_box.blockSignals(False)

        saved = Settings.VOICE_INPUT_DEVICE
        position = 0

        if isinstance(saved, int):
            for index, row in enumerate(rows, start=1):
                if row.startswith(f"{saved}:"):
                    position = index
                    break

        self.mic_box.setCurrentIndex(position)

        if error:
            self.mic_box.setCurrentIndex(0)
            if hasattr(self, "access_status"):
                self.access_status.setText(f"Microphones: {error}")
        elif current:
            self.mic_box.setCurrentText(current)

    def _mic_changed(self, _index=None):
        choice = self.mic_box.currentIndex()

        if choice <= 0:
            Settings.VOICE_INPUT_DEVICE = None
            self.app.prefs.set("microphone", None)
            self._restart_voice_loop()
            return

        try:
            index = int(self.mic_box.currentText().split(":", 1)[0])
        except ValueError:
            return

        Settings.VOICE_INPUT_DEVICE = index
        self.app.prefs.set("microphone", index)
        self._restart_voice_loop()

    def _restart_voice_loop(self):
        """Apply a new microphone without leaving an old stream open."""

        listener = getattr(self.app, "voice_loop", None)

        if listener is None or not listener.running:
            return

        mode = "continuous" if self.app._continuous_active else "wake"
        listener.stop()
        listener.start(mode)

    def _mode_changed(self, _text=None):
        label = self.mode_box.currentText()
        for code, value in VOICE_MODES.items():
            if value == label:
                self.app.prefs.set("voice_mode", code)
                break
        self.app._update_voice_toggle()

    def _wake_changed(self, checked=False):
        enabled = bool(checked)
        self.app.prefs.set("wake_word", enabled)

        if enabled:
            self.app._start_wake()
        else:
            self.app._stop_wake()

    def _control_changed(self, checked=False):
        value = bool(checked)
        Settings.COMPUTER_CONTROL_ENABLED = value
        self.app.prefs.set("computer_control", value)

    def _screen_changed(self, checked=False):
        value = bool(checked)
        Settings.SCREEN_CAPTURE_ENABLED = value
        self.app.prefs.set("screen_capture", value)

    def _confirm_changed(self, checked=False):
        value = bool(checked)
        Settings.TOOL_CONFIRM_DESTRUCTIVE = value
        self.app.prefs.set("confirm_destructive", value)

        executor = getattr(
            getattr(self.app.service.assistant, "tool_system", None),
            "executor",
            None,
        )
        if executor is not None:
            executor.confirm_destructive = value

    def _refresh_voice_labels(self):
        code = self._response_code()
        if hasattr(self, "voice_selected_label"):
            if code == "auto":
                self.voice_selected_label.setText(
                    "Selected: Automatic voice per reply language."
                )
            else:
                box = getattr(self, "voice_boxes", {}).get(code)
                voice_id = None
                if box is not None and box.currentIndex() >= 0:
                    voice_id = box.itemData(box.currentIndex())
                info = self._voice_info(voice_id)
                label = self._voice_label(voice_id or "", info) if voice_id else "none"
                self.voice_selected_label.setText(
                    f"Selected voice: {label} ({LANGUAGES.get(code, code)})."
                )
        if hasattr(self, "response_language_label"):
            if code == "auto":
                self.response_language_label.setText(
                    "Active: Automatic. JARVIS follows your message language "
                    "for text and voice."
                )
            else:
                self.response_language_label.setText(
                    f"Active: {LANGUAGES[code]}. JARVIS replies in "
                    f"{LANGUAGES[code]} for text and voice."
                )
        self._refresh_voice_warning()

    def _response_language_changed(self, text):
        code = "auto"
        for key, value in LANGUAGES.items():
            if value == text:
                code = key
                break
        self._set_response_language(code)
        self._refresh_voice_labels()

    def _engine_changed(self, index):
        if index < 0:
            return
        engine_id = self.engine_box.itemData(index)
        agent = None
        try:
            agent = self.app.voice.speech_agent()
        except Exception:
            agent = None
        if agent is None:
            self.engine_note.setText("Speech service is not ready.")
            return
        # Switching is lazy: nothing loads now. The new engine loads
        # on the next spoken reply, in the background. set_engine
        # unloads the old engine first, so memory is freed, not held.
        if agent.set_engine(engine_id):
            self.app.prefs.set("speech_engine", engine_id)
            # The voice names belong to the engine. Refill every list
            # so the boxes never show Piper ids while Maya speaks.
            for code, box in getattr(self, "voice_boxes", {}).items():
                self._fill_voice_box(box, code)
            self._update_voice_tools()
            self._refresh_voice_labels()
            if engine_id == "maya":
                self.engine_note.setText(
                    "Maya 2 Native will load on the next spoken reply. "
                    "It needs about 10 GB of GPU memory on its own. "
                    "If that fails, Piper speaks instead."
                )
            else:
                self.engine_note.setText(
                    "Piper is active. Maya stopped and its GPU memory is free."
                )
        else:
            self.engine_note.setText(agent.last_error or "Engine not available.")
            box = self.engine_box
            box.blockSignals(True)
            for i in range(box.count()):
                if box.itemData(i) == agent.active_engine_id:
                    box.setCurrentIndex(i)
                    break
            box.blockSignals(False)

    def _preview_voice(self, code):
        box = getattr(self, "voice_boxes", {}).get(code)
        if box is None or box.currentIndex() < 0:
            return
        voice_id = box.itemData(box.currentIndex())
        if not voice_id:
            return
        voice = getattr(self.app, "voice", None)
        if voice is None:
            return
        # Pause continuous listening while the sample plays.
        loop = getattr(self.app, "voice_loop", None)
        paused = False
        if loop is not None and getattr(loop, "running", False):
            try:
                loop.pause()
                paused = True
            except Exception:
                pass
        try:
            if hasattr(voice, "preview_voice"):
                result = voice.preview_voice(code, voice_id)
                # VoiceService returns (result, done); FakeVoice may return bool.
                if isinstance(result, tuple):
                    ok_holder, done = result
                    if done is not None:
                        done.wait(30)
                    ok = bool(ok_holder.get("ok")) if isinstance(ok_holder, dict) else bool(ok_holder)
                else:
                    ok = bool(result)
            elif hasattr(voice, "speak"):
                ok = bool(voice.speak("This is a voice preview.", language=code))
            else:
                ok = False
        finally:
            if paused:
                try:
                    loop.after_reply()
                except Exception:
                    pass
        if not ok:
            try:
                self.app._set_activity(
                    "Voice preview did not play. Maya may still be loading."
                )
            except Exception:
                pass

    def _copy_download_command(self):
        from PySide6.QtWidgets import QApplication

        code = self._response_code()
        if code == "auto":
            boxes = getattr(self, "voice_boxes", {})
            code = "en"
            for lang in ("en", "hi", "mr"):
                if lang in boxes and boxes[lang].isEnabled():
                    code = lang
                    break
        box = getattr(self, "voice_boxes", {}).get(code)
        voice_id = None
        if box is not None and box.currentIndex() >= 0:
            voice_id = box.itemData(box.currentIndex())
        catalog = getattr(Settings, "PIPER_VOICES", {})
        info = catalog.get(voice_id or "", {})
        path = Path(info.get("path", "")) if voice_id else None
        if path is None or not str(path):
            return
        stem = path.name
        if stem.endswith(".onnx"):
            stem = stem[:-5]
        # Piper catalog layout: <lang>/<locale>/<name>/<quality>/<file>
        parts = stem.split("-")
        locale = parts[0] if parts else "en_US"
        voice_name = "-".join(parts[1:]) if len(parts) > 1 else stem
        lang_dir = locale.split("_")[0]
        base = (
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
            f"{lang_dir}/{locale}/{voice_name}/medium/{stem}.onnx"
        )
        cmd = f'curl -L -o "models/piper/{stem}.onnx" "{base}"'
        QApplication.clipboard().setText(cmd)

    def _voice_changed(self, code):
        box = self.voice_boxes.get(code)

        if box is None or box.currentIndex() < 0:
            return

        voice_id = box.itemData(box.currentIndex())

        if not voice_id:
            return

        if self._active_engine_id() == "maya":
            choices = dict(self.app.prefs.get("maya_voice_choices") or {})
            choices[code] = voice_id
            self.app.prefs.set("maya_voice_choices", choices)
        else:
            choices = dict(self.app.prefs.get("voice_choices") or {})
            choices[code] = voice_id
            self.app.prefs.set("voice_choices", choices)
            Settings.PIPER_VOICE_CHOICES[code] = voice_id

        changed = self.app.voice.set_voice(code, voice_id)

        if not changed:
            self.app._set_activity("Voice saved. It applies on next start.")
        self._refresh_voice_labels()
    def test_voice(self):
        if self.app.voice_loop.running:
            self.app.voice_loop.pause()

        if not self.app.voice.speak("This is the JARVIS voice test."):
            self.app.voice_loop.after_reply()
"""
Floating HUD for JARVIS.

One compact always-on-top window that uses the same DesktopService,
VoiceService and conversation as the main window. It never creates a
second backend. Closing the HUD only hides it; JARVIS keeps running.

Phase 8 polish: compact mode keeps identity, status, mic and a mini
input. Keyboard: Enter sends, Shift+Enter new line, Esc dismisses,
Ctrl+L focuses the input, Ctrl+Shift+M toggles the mic. Notifications
come only from real events. The HUD reuses the one conversation,
voice and window systems; hiding it never stops background work.

Phase 7 voice: the HUD mic uses the main window's one VoiceService.
Push-to-talk and hands-free mode both come from there, so there is
never a second microphone or Whisper stream. HUD voice states come
from real flags: recording, speaking, the listener state, or a real
microphone error. The HUD never shows Listening unless the mic is on.
"""

import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPainterPath,
    QPen,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.ui import design_tokens, qt_theme
from app.ui.copy_text import conversation_text
from app.ui.design_system import Button, Switch, apply_icon, refresh_icons, icon as ds_icon


def _escape(text):
    from html import escape

    return escape(str(text), quote=True)


class HudCanvas(QWidget):
    """Paints a rounded translucent panel behind the HUD controls."""

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self.colors = colors
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        # Phase 8.1: while collapsed the window height must follow
        # the 178px compact target, not the expanded-mode size hint
        # (303px). The layout minimum in compact mode is ~119px, so
        # allowing the hint to drop to it never clips controls.
        self._compact_hint = False

    def sizeHint(self):
        hint = super().sizeHint()
        if self._compact_hint and self.layout() is not None:
            minimum = self.layout().minimumSize()
            if minimum.height() > 0 and hint.height() > minimum.height():
                hint.setHeight(minimum.height())
        return hint

    def minimumSizeHint(self):
        # The layout minimum is what Qt enforces on a shown window.
        # In compact mode it is ~119px; without this override the
        # cached expanded hint (303px) grew the window back up.
        if self._compact_hint and self.layout() is not None:
            return self.layout().minimumSize()
        return super().minimumSizeHint()

    def set_colors(self, colors):
        self.colors = colors
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            rect = self.rect()
            if rect.width() <= 0 or rect.height() <= 0 or rect.height() > 10000:
                return
            painter.setRenderHint(QPainter.Antialiasing, True)
            bg = QColor(self.colors.get("panel", "#1a2233"))
            bg.setAlpha(int(255 * 0.97))
            rect = rect.adjusted(1, 1, -1, -1)
            path = QPainterPath()
            path.addRoundedRect(rect, 14, 14)
            painter.fillPath(path, bg)
            painter.setPen(QPen(QColor(self.colors.get("border_soft", "#334155"))))
            painter.drawPath(path)
        finally:
            painter.end()


class HudInput(QPlainTextEdit):
    """Multi-line HUD input: Enter sends, Shift+Enter breaks the line."""

    textSubmitted = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ShiftModifier:
                super().keyPressEvent(event)
                return
            self.textSubmitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class JarvisHud(QWidget):
    """Floating JARVIS HUD. One instance lives on the main window."""

    def __init__(self, main_window):
        super().__init__(None)
        self.main = main_window
        self.prefs = main_window.prefs
        self.service = main_window.service
        self.voice = main_window.voice
        self.colors = main_window.colors
        self.fonts = main_window.fonts

        self.setObjectName("jarvisHud")
        self.setWindowTitle("JARVIS HUD")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(320, 178)

        self._drag_offset = None
        self._collapsed = bool(self.prefs.get("hud_collapsed", False))
        self._expanded_size = None
        self._tool_mark = main_window.service.audit_mark()
        self._busy = False
        self._last_status = {}
        self._screen_capture = None
        self._ocr = None
        self._activity_snapshot = None
        self._last_reply_role = ""
        self._history_expanded = set()
        self._history_rows = []
        self._approval_key = ""
        self._terminal_until = 0.0
        self.approval_snapshot = None
        self._hud_attachments = []
        self._hud_sending = False
        self._live_text = ""
        # Phase 7 voice state (real facts only).
        self._voice_muted = False
        self._voice_error_text = ""
        self._listener_state = ""
        self._last_speech_text = ""
        self._speech_heard_at = 0.0
        # Phase 8: one in-HUD notification at a time, real events only.
        self._notif_key = ""
        self._notif_until = 0.0
        self._approval_notified = ""
        self._lm_was_connected = None
        # Follow latest message only while the user is at the bottom.
        self._follow_bottom = True
        # Edge resize drag state.
        self._resize_edge = None
        self._resize_start = None

        self._build()
        self.apply_prefs()
        self._restore_geometry()
        # _apply_collapse ran inside _build before geometry restore.
        # Re-apply so a collapsed start keeps 118px and expanded keeps
        # the restored size (never the huge default max height).
        self._apply_collapse_restored()

    # ------------------------------------------------------------------
    # build
    # ------------------------------------------------------------------

    def _build(self):
        self.canvas = HudCanvas(self.colors, self)
        outer = QVBoxLayout(self.canvas)
        outer.setContentsMargins(10, 8, 10, 10)
        outer.setSpacing(6)

        # Header: icon + name, status dots, buttons.
        header = QWidget(self.canvas)
        header.setObjectName("hudHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)

        self.logo = QLabel("J", header)
        self.logo.setObjectName("hudLogo")
        self.logo.setFixedSize(26, 26)
        self.logo.setAlignment(Qt.AlignCenter)
        header_layout.addWidget(self.logo)

        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(0)
        self.title_label = QLabel("JARVIS", header)
        self.title_label.setObjectName("hudTitle")
        self.status_label = QLabel("Ready", header)
        self.status_label.setObjectName("hudStatus")
        title_box.addWidget(self.title_label)
        title_box.addWidget(self.status_label)
        header_layout.addLayout(title_box)
        header_layout.addStretch(1)

        self.conn_dot = QLabel("●", header)
        self.conn_dot.setFixedSize(16, 16)
        self.conn_dot.setAlignment(Qt.AlignCenter)
        self.conn_dot.setToolTip("Model connection")
        header_layout.addWidget(self.conn_dot)
        self.mic_dot = QLabel("●", header)
        self.mic_dot.setFixedSize(16, 16)
        self.mic_dot.setAlignment(Qt.AlignCenter)
        self.mic_dot.setToolTip("Microphone state")
        header_layout.addWidget(self.mic_dot)

        # Clear word buttons. The older glyphs were hard to recognise.
        # Collapse and close now live in the menu, so they cannot be
        # confused with the Main and Menu buttons.
        self.expand_btn = Button("Collapse", kind="hud_text", parent=header)
        self.expand_btn.setObjectName("hudActionButton")
        self.expand_btn.setFixedHeight(design_tokens.HUD_HEADER_BUTTON_HEIGHT)
        self.expand_btn.setToolTip("Expand or collapse the HUD body")
        self.expand_btn.setCursor(Qt.PointingHandCursor)
        self.expand_btn.clicked.connect(self.toggle_collapse)
        self.expand_btn.setVisible(False)

        self.screen_btn = Button("Screen", kind="hud_text", parent=header)
        self.screen_btn.setObjectName("hudActionButton")
        self.screen_btn.setFixedHeight(design_tokens.HUD_HEADER_BUTTON_HEIGHT)
        self.screen_btn.setToolTip("Look at the screen: menu, preview, then analyse")
        self.screen_btn.setCursor(Qt.PointingHandCursor)
        self.screen_btn.clicked.connect(self.screen_action)
        header_layout.addWidget(self.screen_btn)

        self.hide_btn = Button("Main", kind="hud_text", parent=header)
        self.hide_btn.setObjectName("hudActionButton")
        self.hide_btn.setFixedHeight(design_tokens.HUD_HEADER_BUTTON_HEIGHT)
        self.hide_btn.setToolTip("Hide the HUD and show the main window")
        self.hide_btn.setCursor(Qt.PointingHandCursor)
        self.hide_btn.clicked.connect(self.hide_hud)
        header_layout.addWidget(self.hide_btn)

        self.close_btn = Button("Close", kind="hud_text", parent=header)
        self.close_btn.setObjectName("hudActionButton")
        self.close_btn.setFixedHeight(design_tokens.HUD_HEADER_BUTTON_HEIGHT)
        self.close_btn.setToolTip("Close the HUD and show the main window")
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_hud)
        self.close_btn.setVisible(False)

        # One menu, like the main window top bar. It can return to the
        # main window and reach the same view actions.
        self.view_menu_button = Button("Menu", kind="hud_text", parent=header)
        self.view_menu_button.setObjectName("hudActionButton")
        self.view_menu_button.setFixedHeight(design_tokens.HUD_HEADER_BUTTON_HEIGHT)
        self.view_menu_button.setToolTip("View menu")
        self.view_menu_button.setAccessibleName("View menu")
        self.view_menu_button.setCursor(Qt.PointingHandCursor)
        self.view_menu_button.setStyleSheet(
            "QPushButton::menu-indicator { image: none; width: 0px; }"
        )
        self.view_menu = QMenu(self.view_menu_button)
        self.view_menu.aboutToShow.connect(self._refresh_view_menu)
        self.hud_main_action = self.view_menu.addAction("Show main window")
        self.hud_main_action.triggered.connect(self.open_full)
        self.hud_size_action = self.view_menu.addAction("Collapse HUD")
        self.hud_size_action.triggered.connect(self.toggle_collapse)
        self.view_menu.addSeparator()
        self.hud_left_action = self.view_menu.addAction("Left panel")
        self.hud_left_action.setCheckable(True)
        self.hud_left_action.triggered.connect(
            lambda: self._run_in_main(self.main.toggle_sidebar)
        )
        self.hud_right_action = self.view_menu.addAction("Right panel")
        self.hud_right_action.setCheckable(True)
        self.hud_right_action.triggered.connect(
            lambda: self._run_in_main(self.main.toggle_right_panel)
        )
        self.hud_hud_action = self.view_menu.addAction("Hide HUD")
        self.hud_hud_action.setCheckable(True)
        self.hud_hud_action.setChecked(True)
        self.hud_hud_action.triggered.connect(self.hide_hud)
        self.hud_details_action = self.view_menu.addAction("Details")
        self.hud_details_action.setCheckable(True)
        self.hud_details_action.triggered.connect(
            lambda: self._run_in_main(self.main._toggle_details_page)
        )
        self.view_menu.addSeparator()
        self.hud_settings_action = self.view_menu.addAction("Settings")
        self.hud_settings_action.triggered.connect(
            lambda: self._run_in_main(
                lambda: self.main.open_settings("general")
            )
        )
        self.view_menu_button.setMenu(self.view_menu)
        header_layout.addWidget(self.view_menu_button)

        self._header = header
        outer.addWidget(header)

        # Body: messages + activity. Collapses away.
        self.body = QWidget(self.canvas)
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(6)

        self.messages_label = QLabel("", self.body)
        self.messages_label.setObjectName("hudMessages")
        self.messages_label.setWordWrap(True)
        self.messages_label.setAlignment(
            Qt.AlignLeft | Qt.AlignTop
        )
        self.messages_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        self.messages_label.setContextMenuPolicy(Qt.CustomContextMenu)
        self.messages_label.customContextMenuRequested.connect(
            self._open_messages_menu
        )
        # Scroll area: long chats scroll inside. The window height
        # stays fixed by the user, never grows with message count.
        self.messages_scroll = QScrollArea(self.body)
        self.messages_scroll.setObjectName("hudMessagesScroll")
        self.messages_scroll.setWidgetResizable(True)
        self.messages_scroll.setFrameShape(QFrame.NoFrame)
        self.messages_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarAlwaysOff
        )
        self.messages_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded
        )
        self.messages_scroll.setWidget(self.messages_label)
        self.messages_scroll.verticalScrollBar().valueChanged.connect(
            self._on_scroll_changed
        )
        body_layout.addWidget(self.messages_scroll, 1)

        self.activity_label = QLabel("", self.body)
        self.activity_label.setObjectName("hudActivity")
        self.activity_label.setWordWrap(True)
        body_layout.addWidget(self.activity_label)

        self.error_label = QLabel("", self.body)
        self.error_label.setObjectName("hudError")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        body_layout.addWidget(self.error_label)

        # Phase 4: live state, steps, approval, history. All fed by
        # app/ui/hud_activity.py from real pipeline/workflow/audit data.
        self.state_label = QLabel("", self.body)
        self.state_label.setObjectName("hudState")
        self.state_label.setWordWrap(True)
        self.state_label.setVisible(False)
        body_layout.addWidget(self.state_label)

        self.steps_label = QLabel("", self.body)
        self.steps_label.setObjectName("hudSteps")
        self.steps_label.setWordWrap(True)
        self.steps_label.setVisible(False)
        body_layout.addWidget(self.steps_label)

        self.approval_box = QWidget(self.body)
        self.approval_box.setObjectName("hudApproval")
        approval_layout = QVBoxLayout(self.approval_box)
        approval_layout.setContentsMargins(0, 0, 0, 0)
        approval_layout.setSpacing(4)
        self.approval_title = QLabel("Waiting for approval", self.approval_box)
        self.approval_title.setObjectName("hudTitle")
        self.approval_title.setWordWrap(True)
        approval_layout.addWidget(self.approval_title)
        self.approval_text = QLabel("", self.approval_box)
        self.approval_text.setObjectName("hudActivity")
        self.approval_text.setWordWrap(True)
        approval_layout.addWidget(self.approval_text)
        approval_row = QHBoxLayout()
        approval_row.setContentsMargins(0, 0, 0, 0)
        approval_row.setSpacing(6)
        self.approve_btn = Button("Approve", kind="hud_primary", parent=self.approval_box)
        self.approve_btn.setCursor(Qt.PointingHandCursor)
        self.approve_btn.clicked.connect(self._on_approve)
        approval_row.addWidget(self.approve_btn)
        self.reject_btn = Button("Reject", kind="hud_text", parent=self.approval_box)
        self.reject_btn.setCursor(Qt.PointingHandCursor)
        self.reject_btn.clicked.connect(self._on_reject)
        approval_row.addWidget(self.reject_btn)
        approval_row.addStretch(1)
        approval_layout.addLayout(approval_row)
        self.approval_box.setVisible(False)
        body_layout.addWidget(self.approval_box)

        self.history_box = QWidget(self.body)
        self.history_box.setObjectName("hudHistory")
        history_layout = QVBoxLayout(self.history_box)
        history_layout.setContentsMargins(0, 0, 0, 0)
        history_layout.setSpacing(2)
        self.history_title = QLabel("Recent activity", self.history_box)
        self.history_title.setObjectName("hudStatus")
        history_layout.addWidget(self.history_title)
        self.history_list = QLabel("", self.history_box)
        self.history_list.setObjectName("hudActivity")
        self.history_list.setWordWrap(True)
        self.history_list.setTextInteractionFlags(
            Qt.TextSelectableByMouse
        )
        history_layout.addWidget(self.history_list)
        self.history_rows_box = QWidget(self.history_box)
        self.history_rows_box.setObjectName("hudHistoryRows")
        self.history_rows_layout = QVBoxLayout(self.history_rows_box)
        self.history_rows_layout.setContentsMargins(0, 0, 0, 0)
        self.history_rows_layout.setSpacing(2)
        history_layout.addWidget(self.history_rows_box)
        self.history_box.setVisible(False)
        body_layout.addWidget(self.history_box)

        self.cancel_btn = Button("Cancel running task", kind="hud_text", parent=self.body)
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.setToolTip(
            "Stop the current answer, or cancel a waiting workflow. "
            "Shown only when cancellation can really happen."
        )
        self.cancel_btn.clicked.connect(self._on_cancel_task)
        self.cancel_btn.setVisible(False)
        body_layout.addWidget(self.cancel_btn)

        outer.addWidget(self.body, 1)

        # Composer (Phase 5): chips, then Attach + input + mic + Send.
        self.attach_chips_box = QWidget(self.canvas)
        self.attach_chips_box.setObjectName("hudAttachChips")
        self.attach_chips_layout = QVBoxLayout(self.attach_chips_box)
        self.attach_chips_layout.setContentsMargins(0, 0, 0, 0)
        self.attach_chips_layout.setSpacing(2)
        self.attach_chips_box.setVisible(False)
        outer.addWidget(self.attach_chips_box)

        # Phase 7 voice row: state word, mute, hands-free, stop speaking.
        self.voice_row = QWidget(self.canvas)
        voice_layout = QHBoxLayout(self.voice_row)
        voice_layout.setContentsMargins(0, 0, 0, 0)
        # A small gap keeps the whole voice row inside a 400 px HUD.
        voice_layout.setSpacing(2)

        self.voice_state_label = QLabel("Mic off", self.voice_row)
        self.voice_state_label.setObjectName("hudVoiceState")
        self.voice_state_label.setToolTip(
            "Microphone state (real, from the one shared voice system)"
        )
        voice_layout.addWidget(self.voice_state_label)

        self.mic_mute_btn = Button("Mute mic", kind="hud_text", parent=self.voice_row)
        self.mic_mute_btn.setToolTip(
            "Mute or unmute the microphone in the HUD"
        )
        self.mic_mute_btn.setCursor(Qt.PointingHandCursor)
        self.mic_mute_btn.clicked.connect(self.toggle_mute)
        voice_layout.addWidget(self.mic_mute_btn)

        self.handsfree_label = QLabel("Hands-free", self.voice_row)
        self.handsfree_label.setObjectName("hudFooter")
        voice_layout.addWidget(self.handsfree_label)

        self.handsfree_switch = Switch(parent=self.voice_row)
        self.handsfree_switch.setAccessibleName("Hands-free listening")
        self.handsfree_switch.setToolTip(
            "Listen for commands without pressing the mic button. "
            "JARVIS listens again after it finishes speaking."
        )
        self.handsfree_switch.toggled.connect(self._on_handsfree_toggled)
        voice_layout.addWidget(self.handsfree_switch)

        self.stop_speaking_btn = Button("Stop speaking", kind="hud_text", parent=self.voice_row)
        self.stop_speaking_btn.setToolTip("Stop JARVIS speaking now")
        self.stop_speaking_btn.setCursor(Qt.PointingHandCursor)
        self.stop_speaking_btn.clicked.connect(self.stop_speaking)
        self.stop_speaking_btn.setVisible(False)
        voice_layout.addWidget(self.stop_speaking_btn)

        voice_layout.addStretch(1)
        outer.addWidget(self.voice_row)

        # Phase 8 compact row: mic + mini input. Always visible, even
        # in compact mode, so the collapsed HUD stays useful.
        self.compact_row = QWidget(self.canvas)
        self.compact_row.setObjectName("hudCompactRow")
        compact_layout = QHBoxLayout(self.compact_row)
        compact_layout.setContentsMargins(0, 0, 0, 0)
        compact_layout.setSpacing(6)

        self.compact_mic_btn = Button("Mic", kind="hud_text", parent=self.compact_row)
        self.compact_mic_btn.setObjectName("hudActionButton")
        self.compact_mic_btn.setFixedHeight(design_tokens.HUD_COMPACT_HEIGHT)
        self.compact_mic_btn.setToolTip(
            "Microphone: click to start. Click again to stop and send. "
            "(Ctrl+Shift+M)"
        )
        self.compact_mic_btn.setCursor(Qt.PointingHandCursor)
        self.compact_mic_btn.clicked.connect(self.toggle_mic)
        compact_layout.addWidget(self.compact_mic_btn)

        self.compact_input = HudInput(self.compact_row)
        self.compact_input.setObjectName("hudInput")
        self.compact_input.setPlaceholderText("Ask…")
        self.compact_input.setToolTip(
            "Enter sends, Shift+Enter adds a new line, Ctrl+L focuses the message box"
        )
        self.compact_input.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.compact_input.setMinimumHeight(30)
        self.compact_input.setMaximumHeight(48)
        self.compact_input.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Maximum
        )
        self.compact_input.textSubmitted.connect(self._send_compact)
        compact_layout.addWidget(self.compact_input, 1)

        self.compact_new_btn = Button("New", kind="hud_text", parent=self.compact_row)
        self.compact_new_btn.setFixedHeight(design_tokens.HUD_COMPACT_HEIGHT)
        self.compact_new_btn.setToolTip(
            "Start a new conversation (same history as the main window)"
        )
        self.compact_new_btn.setCursor(Qt.PointingHandCursor)
        self.compact_new_btn.clicked.connect(self.new_conversation)
        compact_layout.addWidget(self.compact_new_btn)

        outer.addWidget(self.compact_row)

        # Phase 8 notification bar: one real event, dismissible.
        self.notif_box = QWidget(self.canvas)
        self.notif_box.setObjectName("hudNotif")
        notif_layout = QHBoxLayout(self.notif_box)
        notif_layout.setContentsMargins(6, 3, 6, 3)
        notif_layout.setSpacing(6)
        self.notif_label = QLabel("", self.notif_box)
        self.notif_label.setObjectName("hudNotifText")
        self.notif_label.setWordWrap(True)
        notif_layout.addWidget(self.notif_label, 1)
        self.notif_close_btn = Button("✕", kind="hud_icon", parent=self.notif_box)
        self.notif_close_btn.setFixedSize(24, 24)
        self.notif_close_btn.setAccessibleName("Dismiss notification")
        self.notif_close_btn.setToolTip("Dismiss this notification (Esc)")
        self.notif_close_btn.setCursor(Qt.PointingHandCursor)
        self.notif_close_btn.clicked.connect(self.dismiss_notification)
        notif_layout.addWidget(self.notif_close_btn)
        self.notif_box.setVisible(False)
        outer.addWidget(self.notif_box)

        self.composer = QWidget(self.canvas)
        composer_layout = QHBoxLayout(self.composer)
        composer_layout.setContentsMargins(0, 0, 0, 0)
        composer_layout.setSpacing(6)
        composer_layout.setContentsMargins(0, 0, 0, 0)

        self.attach_btn = Button("Attach", kind="hud_attach", parent=self.composer)
        self.attach_btn.setFixedHeight(design_tokens.HUD_COMPOSER_HEIGHT)
        self.attach_btn.setToolTip(
            "Attach text, code or picture files. Pictures need a local "
            "vision model in LM Studio."
        )
        self.attach_btn.setCursor(Qt.PointingHandCursor)
        self.attach_btn.clicked.connect(self.attach_files_dialog)
        composer_layout.addWidget(self.attach_btn)

        self.input_edit = HudInput(self.composer)
        self.input_edit.setObjectName("hudInput")
        self.input_edit.setPlaceholderText("Ask…")
        self.input_edit.setToolTip(
            "Enter sends, Shift+Enter adds a new line, Ctrl+L focuses the message box"
        )
        self.input_edit.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.input_edit.setMinimumHeight(32)
        self.input_edit.setMaximumHeight(72)
        self.input_edit.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Maximum
        )
        self.input_edit.textSubmitted.connect(self.send_text)
        self.input_edit.textChanged.connect(
            lambda: self._sync_send_buttons()
        )
        composer_layout.addWidget(self.input_edit, 1)

        self.mic_btn = Button("Mic", kind="hud_text", parent=self.composer)
        self.mic_btn.setObjectName("hudActionButton")
        self.mic_btn.setFixedHeight(design_tokens.HUD_COMPOSER_HEIGHT)
        self.mic_btn.setToolTip(
            "Click to start listening. Click again to stop and send. "
            "(Ctrl+Shift+M)"
        )
        self.mic_btn.setCursor(Qt.PointingHandCursor)
        self.mic_btn.clicked.connect(self.toggle_mic)
        composer_layout.addWidget(self.mic_btn)

        self.send_btn = Button("Send", kind="hud_primary", parent=self.composer)
        self.send_btn.setMinimumHeight(design_tokens.HUD_COMPOSER_HEIGHT)
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setToolTip("Send message (Enter)")
        self.send_btn.clicked.connect(self.send_text)
        composer_layout.addWidget(self.send_btn)

        self.stop_btn = Button("Stop", kind="hud_text", parent=self.composer)
        self.stop_btn.setFixedHeight(design_tokens.HUD_COMPOSER_HEIGHT)
        self.stop_btn.setToolTip("Stop the current answer")
        self.stop_btn.setCursor(Qt.PointingHandCursor)
        self.stop_btn.clicked.connect(self.stop_generation)
        self.stop_btn.setVisible(False)
        composer_layout.addWidget(self.stop_btn)

        outer.addWidget(self.composer)

        # Footer: model, voice, actions. At narrow widths the row scrolls
        # sideways instead of squeezing labels or clipping button text.
        footer = QWidget(self.canvas)
        footer.setObjectName("hudFooterBar")
        footer_outer = QVBoxLayout(footer)
        footer_outer.setContentsMargins(0, 0, 0, 0)
        footer_outer.setSpacing(0)

        self.footer_scroll = QScrollArea(footer)
        self.footer_scroll.setObjectName("hudFooterScroll")
        self.footer_scroll.setWidgetResizable(True)
        self.footer_scroll.setFrameShape(QFrame.NoFrame)
        self.footer_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.footer_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.footer_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.footer_scroll.setMinimumWidth(80)

        footer_content = QWidget(self.footer_scroll)
        footer_content.setObjectName("hudFooterContent")
        footer_layout = QHBoxLayout(footer_content)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(8)
        self.model_label = QLabel("", footer_content)
        self.model_label.setObjectName("hudFooter")
        self.model_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        footer_layout.addWidget(self.model_label)
        self.voice_label = QLabel("", footer_content)
        self.voice_label.setObjectName("hudFooter")
        self.voice_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        footer_layout.addWidget(self.voice_label)
        self.copy_btn = Button("Copy reply", kind="hud_text", parent=footer_content)
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.setToolTip(
            "Copy the latest JARVIS reply to the clipboard"
        )
        self.copy_btn.clicked.connect(self.copy_last_reply)
        footer_layout.addWidget(self.copy_btn)

        self.new_btn = Button("New chat", kind="hud_text", parent=footer_content)
        self.new_btn.setCursor(Qt.PointingHandCursor)
        self.new_btn.setToolTip(
            "Start a new conversation (Ctrl+Shift+N). Same history as "
            "the main window."
        )
        self.new_btn.clicked.connect(self.new_conversation)
        footer_layout.addWidget(self.new_btn)

        self.open_btn = Button("Open JARVIS", kind="hud_text", parent=footer_content)
        self.open_btn.setCursor(Qt.PointingHandCursor)
        self.open_btn.setToolTip("Open the full JARVIS window")
        self.open_btn.clicked.connect(self.open_full)
        footer_layout.addWidget(self.open_btn)
        footer_layout.addStretch(1)

        self.footer_scroll.setWidget(footer_content)
        self.footer_scroll.horizontalScrollBar().rangeChanged.connect(
            self._sync_footer_height
        )
        footer_outer.addWidget(self.footer_scroll)
        outer.addWidget(footer)

        self.setLayout(QVBoxLayout(self))
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.layout().setSpacing(0)
        self.layout().addWidget(self.canvas)

        self._setup_shortcuts()
        self._fit_hud_controls()
        self._apply_collapse()

    def _fit_button(self, button):
        """Give a button enough room for its full label at the current font."""
        if button is None or button.objectName() == "hudIconButton":
            return
        try:
            button.ensurePolished()
            width = max(1, button.sizeHint().width())
            if button.minimumWidth() != width:
                button.setMinimumWidth(width)
            button.setSizePolicy(
                QSizePolicy.Minimum, button.sizePolicy().verticalPolicy()
            )
        except (RuntimeError, TypeError, ValueError):
            pass

    def _fit_hud_controls(self):
        """Fit every HUD button to its text and keep rows inside the window."""
        for name in (
            "expand_btn", "screen_btn", "hide_btn", "close_btn",
            "view_menu_button", "approve_btn", "reject_btn", "cancel_btn",
            "compact_mic_btn", "compact_new_btn", "attach_btn", "mic_btn",
            "send_btn", "stop_btn", "copy_btn", "new_btn", "open_btn",
        ):
            self._fit_button(getattr(self, name, None))
        self._sync_footer_height()
        try:
            self.canvas.layout().invalidate()
            required = self.canvas.layout().minimumSize().width()
            self.setMinimumWidth(max(320, required))
        except (RuntimeError, TypeError, AttributeError):
            pass

    def _sync_footer_height(self, *_args):
        """Reserve the footer's real height, plus its bar only when needed."""
        scroll = getattr(self, "footer_scroll", None)
        if scroll is None or scroll.widget() is None:
            return
        heights = []
        for name in ("model_label", "voice_label", "copy_btn", "new_btn", "open_btn"):
            widget = getattr(self, name, None)
            if widget is None:
                continue
            try:
                widget.ensurePolished()
                heights.append(widget.sizeHint().height())
            except RuntimeError:
                continue
        item_height = max(heights or [32])
        bar = scroll.horizontalScrollBar()
        try:
            extra = bar.sizeHint().height() if bar.maximum() > bar.minimum() else 0
        except RuntimeError:
            extra = 0
        height = max(32, item_height + extra)
        if scroll.height() != height:
            scroll.setFixedHeight(height)
            scroll.updateGeometry()

    # ------------------------------------------------------------------
    # preferences and lifecycle
    # ------------------------------------------------------------------

    def apply_prefs(self):
        always = bool(self.prefs.get("hud_always_on_top", True))
        flags = self.windowFlags()
        if always and not (flags & Qt.WindowStaysOnTopHint):
            self.setWindowFlags(flags | Qt.WindowStaysOnTopHint)
        elif not always and (flags & Qt.WindowStaysOnTopHint):
            self.setWindowFlags(flags & ~Qt.WindowStaysOnTopHint)
        opacity = max(40, min(100, int(self.prefs.get("hud_transparency", 95))))
        self.setWindowOpacity(opacity / 100.0)
        show_act = bool(self.prefs.get("hud_show_activity", True))
        self.activity_label.setVisible(show_act)
        if not show_act:
            self.state_label.setVisible(False)
            self.steps_label.setVisible(False)
            self.history_box.setVisible(False)
            # Approval still shows when waiting: the user must see it.
            if self.approval_snapshot is None:
                self.approval_box.setVisible(False)
            self.cancel_btn.setVisible(False)
        voice_on = bool(self.prefs.get("hud_voice", True))
        self.mic_btn.setEnabled(voice_on and not self._voice_muted)
        self.compact_mic_btn.setEnabled(voice_on and not self._voice_muted)
        self.attach_btn.setEnabled(not self._collapsed)
        if not voice_on:
            # Turning voice off in settings stops HUD mic use at once.
            pass
        self._apply_collapse()
        self.refresh_footer()
        self._fit_hud_controls()
        if self.isVisible():
            self._raise()

    def _screen_geometry(self):
        """Available area of the screen this window is mostly on.

        Multi-monitor: the screen holding the window centre wins, so
        clamping keeps the HUD on the screen the user is using. Falls
        back to the primary screen, then a sane 1280x720 box.
        """
        try:
            centre = self.frameGeometry().center()
            scr = QApplication.screenAt(centre)
            if scr is None:
                scr = QApplication.primaryScreen()
            if scr is not None:
                geo = scr.availableGeometry()
                if geo.width() > 0 and geo.height() > 0:
                    return geo
        except Exception:
            pass
        return type("Geo", (), {"left": lambda s: 0, "top": lambda s: 0,
                                "right": lambda s: 1280,
                                "bottom": lambda s: 720,
                                "width": lambda s: 1280,
                                "height": lambda s: 720})()

    # ------------------------------------------------------------------
    # Phase 8 keyboard navigation (app-level only, never global)
    # ------------------------------------------------------------------

    def _setup_shortcuts(self):
        """One set of HUD shortcuts. Called once from _build tail."""
        if getattr(self, "_hud_shortcuts_ready", False):
            return
        self._hud_shortcuts_ready = True
        self._shortcut_focus = QShortcut(
            QKeySequence("Ctrl+L"), self
        )
        self._shortcut_focus.setContext(Qt.WidgetWithChildrenShortcut)
        self._shortcut_focus.activated.connect(self.focus_input)
        self._shortcut_mic = QShortcut(
            QKeySequence("Ctrl+Shift+M"), self
        )
        self._shortcut_mic.setContext(Qt.WidgetWithChildrenShortcut)
        self._shortcut_mic.activated.connect(self.toggle_mic)
        self._shortcut_new = QShortcut(
            QKeySequence("Ctrl+Shift+N"), self
        )
        self._shortcut_new.setContext(Qt.WidgetWithChildrenShortcut)
        self._shortcut_new.activated.connect(self.new_conversation)

    def focus_input(self):
        """Ctrl+L: focus the visible message input."""
        if self._collapsed:
            self.compact_input.setFocus()
        else:
            self.input_edit.setFocus()

    def keyPressEvent(self, event):
        """Escape closes a temporary panel; arrows scroll the chat."""
        if event.key() == Qt.Key_Escape:
            if self.notif_box.isVisible():
                self.dismiss_notification()
                event.accept()
                return
            if self.error_label.isVisible():
                self.error_label.setVisible(False)
                event.accept()
                return
            if self.approval_box.isVisible():
                # Approval needs a real choice; Esc does not approve.
                self.focus_input()
                event.accept()
                return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # Phase 8 notifications: real events only, one at a time
    # ------------------------------------------------------------------

    def notify(self, key, text, seconds=12):
        """Show one notification. Same key never repeats while shown."""
        if not bool(self.prefs.get("hud_notifications", True)):
            return
        if not str(text or "").strip():
            return
        if key == self._notif_key and self.notif_box.isVisible():
            return
        self._notif_key = str(key)
        self._notif_until = time.monotonic() + float(seconds)
        self.notif_label.setText(str(text))
        self.notif_box.setVisible(True)

    def dismiss_notification(self):
        self.notif_box.setVisible(False)
        self._notif_key = ""
        self._notif_until = 0.0

    def _expire_notification(self):
        if (
            self._notif_until
            and time.monotonic() >= self._notif_until
            and self.notif_box.isVisible()
        ):
            self.dismiss_notification()

    # ------------------------------------------------------------------
    # Phase 8 conversation usability
    # ------------------------------------------------------------------

    def _on_scroll_changed(self, value):
        bar = self.messages_scroll.verticalScrollBar()
        self._follow_bottom = value >= bar.maximum() - 4

    def _scroll_messages_bottom(self):
        if not getattr(self, "_follow_bottom", True):
            return
        bar = self.messages_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    def _scroll_to_latest(self):
        self._follow_bottom = True
        bar = self.messages_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    def _send_compact(self):
        text = self.compact_input.toPlainText().strip()
        if not text:
            return
        self.compact_input.clear()
        # Reuse the normal send path and its busy rules.
        self.input_edit.setPlainText(text)
        self.send_text()

    def new_conversation(self):
        """Start a new shared conversation through the main window."""
        main = self.main
        if bool(getattr(main, "busy", False)):
            self.set_status("Please wait for the current answer")
            return
        if hasattr(main, "new_conversation"):
            main.new_conversation()
        else:
            try:
                self.service.new_conversation()
            except Exception:
                return
            self.sync_from_main()
            return
        self._live_text = ""
        self._last_speech_text = ""
        self.sync_from_main()
        self.set_status("Ready")
        self.focus_input()

    def _open_messages_menu(self, pos):
        """Right-click the HUD messages to copy one reply or the chat."""

        menu = QMenu(self.messages_label)
        copy_reply = menu.addAction("Copy latest reply")
        copy_reply.triggered.connect(self.copy_last_reply)
        copy_chat = menu.addAction("Copy all conversation")
        copy_chat.triggered.connect(self.copy_conversation)
        menu.exec(self.messages_label.mapToGlobal(pos))

    def copy_conversation(self):
        """Copy every message in the shared conversation."""

        try:
            messages = self.service.messages()
        except Exception:
            messages = []

        text = conversation_text(messages)

        if not text:
            self.set_status("No messages to copy yet")
            return False

        QApplication.clipboard().setText(text)
        self.set_status("Conversation copied")
        return True

    def copy_last_reply(self):
        """Copy the latest JARVIS reply text to the clipboard."""
        try:
            messages = self.service.messages()
        except Exception:
            messages = []
        for message in reversed(messages or []):
            if message.get("role") == "assistant":
                text = str(message.get("text", "") or "").strip()
                if text:
                    QApplication.clipboard().setText(text)
                    self.set_status("Reply copied")
                    return True
        self.set_status("No reply to copy yet")
        return False

    def _clamp_size(self, width, height):
        """Clamp to screen. Bad/huge saved values become the default."""
        geo = self._screen_geometry()
        max_w = max(320, geo.width() - 8)
        max_h = max(180, geo.height() - 8)
        try:
            width = int(width)
            height = int(height)
        except (TypeError, ValueError):
            return 380, 460
        # A saved height well above any real screen is corrupt (old bug
        # saved the layout height). Fall back to the default size.
        if width < 320 or height < 180 or width > max_w + 200 or height > max_h + 200:
            return (min(380, max_w), min(460, max_h))
        return (max(320, min(max_w, width)),
                max(180, min(max_h, height)))

    def _clamp_pos(self, x, y, width, height):
        geo = self._screen_geometry()
        # Keep at least 60 px of the window on screen both ways.
        nx = max(geo.left() - width + 60, min(geo.right() - 60, int(x)))
        ny = max(geo.top(), min(geo.bottom() - 60, int(y)))
        return nx, ny

    def _keep_on_screen(self):
        """Move/clamp now if the window sticks out vertically."""
        if self._collapsed:
            return
        geo = self._screen_geometry()
        width, height = self._clamp_size(self.width(), self.height())
        if (width, height) != (self.width(), self.height()):
            self.resize(width, height)
        nx, ny = self._clamp_pos(self.x(), self.y(), width, height)
        if (nx, ny) != (self.x(), self.y()):
            self.move(nx, ny)

    def _restore_geometry(self):
        size = self.prefs.get("hud_size")
        pos = self.prefs.get("hud_position")
        if isinstance(size, (list, tuple)) and len(size) == 2:
            width, height = self._clamp_size(size[0], size[1])
        else:
            width, height = self._clamp_size(380, 460)
        self.resize(width, height)
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            try:
                x, y = self._clamp_pos(pos[0], pos[1], width, height)
            except (TypeError, ValueError):
                x, y = 24, 24
            self.move(x, y)
            return
        self.move(24, 24)

    def _save_geometry(self):
        width, height = self.width(), self.height()
        if self._collapsed:
            # Never save the fixed 118 collapsed height as expanded size.
            saved = self._expanded_size
            if saved is not None and saved.height() > 200:
                width, height = saved.width(), saved.height()
            else:
                width, height = 380, 460
        width, height = self._clamp_size(width, height)
        x, y = self._clamp_pos(self.x(), self.y(), width, height)
        self.prefs.set("hud_position", [x, y], save=False)
        self.prefs.set("hud_size", [width, height], save=False)
        self.prefs.set("hud_collapsed", self._collapsed, save=False)
        self.prefs.save()

    def show_hud(self):
        self.apply_prefs()
        self._keep_on_screen()
        self.sync_from_main()
        # The HUD and the main window take turns.
        if self.main is not None and self.main.isVisible():
            self.main.hide()
        self.show()
        self._keep_on_screen()
        self._raise()
        self.input_edit.setFocus()

    def hide_hud(self):
        """Hide the HUD and return to the main window."""
        self._save_geometry()
        self.hide()
        win = self.main
        if win is not None and not win.isVisible():
            if win.isMinimized():
                win.showNormal()
            else:
                win.show()
            win.raise_()
            win.activateWindow()
            if hasattr(win, "input"):
                try:
                    win.input.setFocus()
                except Exception:
                    pass

    def hide_for_main(self):
        """The main window is showing, so put the HUD away only."""
        if self.isVisible():
            self._save_geometry()
            self.hide()

    def close_hud(self):
        """Close the HUD and show the main window. JARVIS keeps running."""
        self.hide_hud()

    def toggle_visible(self):
        if self.isVisible():
            self.hide_hud()
        else:
            self.show_hud()

    def _raise(self):
        self.raise_()
        self.activateWindow()

    def open_full(self):
        self._save_geometry()
        self.hide()
        win = self.main
        if win.isMinimized():
            win.showNormal()
        else:
            win.show()
        win.raise_()
        win.activateWindow()
        if hasattr(win, "input"):
            try:
                win.input.setFocus()
            except Exception:
                pass

    def _run_in_main(self, callback):
        """Return to the main window, then run one real action there."""
        self.open_full()
        QTimer.singleShot(0, callback)

    def _refresh_view_menu(self):
        try:
            self.hud_left_action.setChecked(
                not bool(getattr(self.main, "_sidebar_collapsed", False))
            )
            self.hud_right_action.setChecked(
                bool(getattr(self.main, "_right_panel_visible", True))
            )
            pages = getattr(self.main, "pages", None)
            self.hud_details_action.setChecked(
                pages is not None and pages.currentIndex() == 2
            )
            self.hud_size_action.setText(
                "Expand HUD" if self._collapsed else "Collapse HUD"
            )
            # This menu is open on the HUD, so the HUD is present.
            self.hud_hud_action.setChecked(True)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # expand / collapse and drag
    # ------------------------------------------------------------------

    def _apply_collapse(self):
        collapsed = bool(self._collapsed)
        self.body.setVisible(not collapsed)
        # Compact mode (collapsed) still shows identity (header),
        # status (header), mic + mini input (compact row) and the
        # footer. The full composer, voice row and panels expand.
        # In expanded mode the compact row folds to zero height so there
        # is one input area instead of two duplicate input rows.
        self.composer.setVisible(not collapsed)
        self.voice_row.setVisible(not collapsed)
        if collapsed:
            self.compact_row.setMinimumHeight(0)
            self.compact_row.setMaximumHeight(16777215)
            self.compact_row.setVisible(True)
            self.compact_mic_btn.setVisible(True)
            self.compact_new_btn.setVisible(True)
        else:
            self.compact_row.setFixedHeight(0)
            self.compact_row.setVisible(True)
            self.compact_mic_btn.setVisible(False)
            self.compact_new_btn.setVisible(False)
        self.attach_chips_box.setVisible(
            not collapsed and self.attach_chips_box.isVisible()
        )
        self.expand_btn.setToolTip(
            "Expand HUD (more room)" if collapsed else "Collapse HUD"
        )
        self.setToolTip(
            "JARVIS HUD. Enter send, Ctrl+L message box, "
            "Ctrl+Shift+M mic, Ctrl+Shift+N new chat, Esc close note."
        )
        if collapsed:
            if self.height() > 200:
                self._expanded_size = self.size()
            self.canvas._compact_hint = True
            self.canvas.updateGeometry()
            self.updateGeometry()
            self.setFixedHeight(178)
            # setFixedHeight alone does not shrink an already-shown
            # window on Windows: it kept the expanded height (303px
            # measured on the real desktop). Resize explicitly so the
            # compact height really becomes 178px. Compact content
            # needs only ~119px, so nothing essential is clipped.
            self.resize(self.width(), 178)
        else:
            # Read the saved expanded size FIRST, then clear the fixed
            # collapsed height. (Clearing first shrinks to minimum and
            # resizeEvent overwrites _expanded_size with the minimum.)
            saved = self._expanded_size
            # Clear the fixed collapsed height before restoring size.
            self.canvas._compact_hint = False
            self.canvas.updateGeometry()
            self.updateGeometry()
            self.setMinimumHeight(180)
            self.setMaximumHeight(max(180, self._screen_geometry().height() - 8))
            if saved is not None and saved.height() > 200:
                w, h = self._clamp_size(
                    saved.width(),
                    saved.height(),
                )
                self.resize(w, h)
            elif self.height() < 250:
                w, h = self._clamp_size(380, 460)
                self.resize(w, h)

    def _apply_collapse_restored(self):
        """Apply collapsed state without losing restored geometry."""
        self.body.setVisible(not self._collapsed)
        self.composer.setVisible(not self._collapsed)
        self.voice_row.setVisible(not self._collapsed)
        if self._collapsed:
            self.compact_row.setMinimumHeight(0)
            self.compact_row.setMaximumHeight(16777215)
            self.compact_mic_btn.setVisible(True)
            self.compact_new_btn.setVisible(True)
        else:
            self.compact_row.setFixedHeight(0)
            self.compact_mic_btn.setVisible(False)
            self.compact_new_btn.setVisible(False)
        if self._collapsed:
            self._expanded_size = self.size()
            self.canvas._compact_hint = True
            self.canvas.updateGeometry()
            self.updateGeometry()
            self.setFixedHeight(178)
            self.resize(self.width(), 178)
        else:
            self.canvas._compact_hint = False
            self.canvas.updateGeometry()
            self.updateGeometry()
            self.setMinimumHeight(180)
            self.setMaximumHeight(max(180, self._screen_geometry().height() - 8))
            if self.height() < 180 or self.height() > 2000:
                w, h = self._clamp_size(380, 460)
                self.resize(w, h)

    def toggle_collapse(self):
        self._collapsed = not self._collapsed
        self._apply_collapse()
        self._keep_on_screen()
        self._save_geometry()
        if not self._collapsed:
            self.input_edit.setFocus()

    _EDGE = 8

    def _hit_edge(self, pos):
        """Which border band the point is in. None inside the window."""
        if self._collapsed:
            # Compact height is fixed; only width edges resize.
            if pos.x() < self._EDGE:
                return "L"
            if pos.x() >= self.width() - self._EDGE:
                return "R"
            return None
        edge = ""
        if pos.y() < self._EDGE:
            edge += "T"
        elif pos.y() >= self.height() - self._EDGE:
            edge += "B"
        if pos.x() < self._EDGE:
            edge += "L"
        elif pos.x() >= self.width() - self._EDGE:
            edge += "R"
        return edge or None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            hit = self._hit_edge(pos)
            if hit:
                self._resize_edge = hit
                self._resize_start = (
                    event.globalPosition().toPoint(),
                    self.x(), self.y(), self.width(), self.height(),
                )
                event.accept()
                return
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._resize_edge is not None and self._resize_start is not None:
            g = event.globalPosition().toPoint()
            sx, sy, sw, sh = self._resize_start[1:]
            dx = g.x() - self._resize_start[0].x()
            dy = g.y() - self._resize_start[0].y()
            edge = self._resize_edge
            nx, ny, nw, nh = sx, sy, sw, sh
            if "R" in edge:
                nw = sw + dx
            if "L" in edge:
                nw = sw - dx
                nx = sx + dx
            if "B" in edge:
                nh = sh + dy
            if "T" in edge:
                nh = sh - dy
                ny = sy + dy
            # Clamp to screen and minimums; keep the dragged edge true.
            geo = self._screen_geometry()
            max_w = max(320, geo.width() - 8)
            max_h = max(178, geo.height() - 8)
            nw = max(320, min(max_w, int(nw)))
            nh = max(178, min(max_h, int(nh)))
            if "L" in edge:
                nx = (sx + sw) - nw
            if "T" in edge:
                ny = (sy + sh) - nh
            nx, ny = self._clamp_pos(nx, ny, nw, nh)
            self.move(nx, ny)
            self.resize(nw, nh)
            event.accept()
            return
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        if self._resize_edge is not None:
            self._resize_edge = None
            self._resize_start = None
        self._keep_on_screen()
        self._save_geometry()
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._collapsed:
            return
        # Ignore the automatic shrink right after the fixed compact
        # height is cleared (height collapses to minimum for one beat).
        if self.height() <= 185 and not event.spontaneous():
            return
        self._expanded_size = self.size()

    def moveEvent(self, event):
        super().moveEvent(event)

    def closeEvent(self, event):
        # Closing the HUD window (Alt+F4 / system close) only hides it.
        self.hide_hud()
        event.ignore()

    def shutdown(self):
        self._save_geometry()
        self.hide()

    # ------------------------------------------------------------------
    # sync with main window
    # ------------------------------------------------------------------

    def set_theme(self, colors):
        self.colors = colors
        self.canvas.set_colors(colors)
        self.setStyleSheet(qt_theme.stylesheet(colors))
        refresh_icons(self, colors)
        self.refresh_footer()
        self._fit_hud_controls()

    def sync_from_main(self):
        """Rebuild the message view from the shared conversation."""
        try:
            messages = self.service.messages()
        except Exception:
            messages = []
        self._render_messages(messages)
        self._busy = bool(getattr(self.main, "busy", False))
        self.refresh_footer()
        self._refresh_activity()

    def on_main_event(self, event):
        """Main window forwards polled events here (reply, voice, status)."""
        kind = event.get("type")
        if kind == "stream_chunk":
            self._live_text = str(event.get("text", "") or "")
            stream = {}
            try:
                stream = self.voice.stream_status() or {}
            except Exception:
                stream = {}
            if stream.get("active"):
                self.set_status("Speaking…")
            else:
                self.set_status("Generating…")
            # Re-render from the stored history plus the live tail.
            # The live tail is NOT stored yet, so append it here only.
            try:
                messages = self.service.messages()
            except Exception:
                messages = []
            # Drop any stored assistant tail that duplicates live text:
            # stored history only gains the reply at the reply event.
            self._render_messages(messages, live_text=self._live_text)
        elif kind == "stream_stopped":
            self.set_status("Stopping…")
            self._refresh_activity()
        elif kind == "reply":
            self._last_reply_role = str(event.get("role", "") or "")
            if self._last_reply_role == "error":
                # Notify BEFORE sync: sync refreshes activity, which
                # must not wipe a fresh real-event note.
                body = str(event.get("text", "") or "").strip()
                self.notify(
                    "error:" + body[:80],
                    body[:160] if body else "A task failed. Open JARVIS for details.",
                )
            self.sync_from_main()
            self._busy = False
            if self._last_reply_role == "error":
                self._terminal_until = time.monotonic() + 12
                self.set_status("Failed")
            else:
                # Keep Completed visible briefly via _poll_tick truth;
                # do not force Ready over a real approval wait.
                self._refresh_activity()
                if not self._approval_waiting():
                    self.set_status("Ready")
        elif kind == "stopped":
            self._live_text = ""
            self.sync_from_main()
            self._busy = False
            self._terminal_until = time.monotonic() + 12
            self.set_status("Cancelled")
        elif kind == "speech":
            text = " ".join(str(event.get("text", "")).split())
            if text:
                self._last_speech_text = text
                self._append_local("YOU", text)
                self.set_status("Heard you — sending…")
        elif kind == "activity":
            self._refresh_activity()
        elif kind == "status":
            self._last_status = event.get("data", {}) or {}
            self.refresh_footer()
            self._refresh_dots()
            # Model disconnect is a new fact, not a routine refresh.
            data = self._last_status
            connected = bool(data.get("models")) and not data.get("lm_error")
            was = self._lm_was_connected
            self._lm_was_connected = connected
            if was is True and not connected:
                self.notify(
                    "lm-disconnected",
                    "Model disconnected. Check LM Studio, then it reconnects.",
                )
        elif kind == "recording":
            if not bool(event.get("on", False)) and self.status_label.text() in (
                "Listening…", "Listening",
            ):
                self.set_status("Ready")
            self._refresh_activity()
            self._refresh_dots()
        elif kind == "speaking":
            self._refresh_activity()
            self._refresh_dots()
        elif kind == "speech_state":
            state = str(event.get("state", "") or "")
            labels = {
                "waiting": "Waiting…",
                "preparing": "Preparing speech…",
                "speaking": "Speaking…",
                "interrupted": "Interrupted",
                "completed": "Done speaking",
                "error": "Speech error",
            }
            if state in labels:
                self.set_status(labels[state])
            self._refresh_activity()
            self._refresh_dots()
        elif kind == "voice_state":
            if str(event.get("state", "") or "") == "unavailable":
                self.notify(
                    "mic-unavailable",
                    str(event.get("text", "") or "Microphone unavailable."),
                )
            self._listener_state = str(event.get("state", "") or "")
            if self._listener_state == "unavailable":
                self._voice_error_text = str(event.get("text", "") or "Microphone unavailable")
            elif self._listener_state in ("listening", "waiting", "wake"):
                self._voice_error_text = ""
            self._refresh_activity()
            self._refresh_dots()
            self._sync_voice_controls()
        elif kind == "speech_detected":
            self._speech_heard_at = time.monotonic()
            self._refresh_activity()
            self._sync_voice_controls()
        elif kind == "speech_duplicate":
            self.set_status("Same words again — ignored")
        elif kind == "voice_error":
            # A failed listen must not leave a stuck "Listening…" header.
            if self.status_label.text() in ("Listening…", "Listening"):
                self.set_status("Ready")
            self.notify(
                "voice-error",
                str(event.get("message", "") or "Voice input failed."),
            )
            self._voice_error_text = str(event.get("message", "") or "Microphone error")
            self.error_label.setText(self._voice_error_text)
            self.error_label.setVisible(True)
            self.set_status("Mic error")
            self._refresh_activity()
            self._refresh_dots()
            self._sync_voice_controls()
        self._refresh_activity()

    def _approval_waiting(self):
        return getattr(self, "_activity_snapshot", None) is not None and bool(
            getattr(self, "_activity_snapshot", {}).get("approval")
        )

    def _poll_tick(self):
        """Called by main _poll each tick: keep status truthful."""
        self._busy = bool(getattr(self.main, "busy", False))
        try:
            self._expire_notification()
        except Exception:
            pass
        # New approval waiting is a real event: notify once per item.
        try:
            from app.ui.hud_activity import approval_snapshot

            snap = approval_snapshot(getattr(self.service, "assistant", None))
        except Exception:
            snap = None
        if snap:
            key = str(snap.get("id", "") or snap.get("what", "") or "approval")
            if self._approval_notified != key:
                self._approval_notified = key
                what = str(snap.get("what", "") or "JARVIS needs approval.")
                self.notify(
                    "approval:" + key,
                    f"Needs approval: {what[:120]}",
                    seconds=20,
                )
        elif self._approval_notified:
            self._approval_notified = ""
            if self._notif_key.startswith("approval:"):
                self.dismiss_notification()
        self._refresh_activity()
        try:
            self._sync_send_buttons()
        except Exception:
            pass
        try:
            self._sync_voice_controls()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Phase 4: live activity, steps, approval, history
    # ------------------------------------------------------------------

    def _sync_approve_button(self, approval):
        btn = getattr(self, "approve_btn", None)
        if btn is None:
            return
        if approval.get("stale"):
            btn.setText("Stale")
            btn.setEnabled(False)
        elif approval.get("critical"):
            btn.setText("Approve (confirm)")
            btn.setEnabled(True)
        else:
            btn.setText("Approve")
            btn.setEnabled(True)

    def _on_approve(self):
        from app.ui.hud_activity import approve, approve_critical

        snap = getattr(self, "approval_snapshot", None) or {}
        try:
            if snap.get("kind") == "workflow" and snap.get("critical"):
                ok, msg = approve_critical(self.service)
            else:
                ok, msg = approve(self.service)
        except Exception as error:
            ok, msg = False, f"I could not approve that. {error}"
        if not ok:
            self.error_label.setText(msg)
            self.error_label.setVisible(True)
        self._refresh_activity(force=True)

    def _on_reject(self):
        from app.ui.hud_activity import reject

        try:
            ok, msg = reject(self.service)
        except Exception as error:
            ok, msg = False, f"I could not reject that. {error}"
        if not ok:
            self.error_label.setText(msg)
            self.error_label.setVisible(True)
        self._refresh_activity(force=True)

    def _on_cancel_task(self):
        from app.ui.hud_activity import cancel_current

        try:
            ok, msg = cancel_current(self.service)
        except Exception as error:
            ok, msg = False, f"I could not cancel that. {error}"
        if not ok:
            self.error_label.setText(msg)
            self.error_label.setVisible(True)
        else:
            # If a workflow was cancelled, the engine reply comes back
            # as a normal reply event; also stop a busy send if any.
            if bool(getattr(self.main, "busy", False)):
                try:
                    self.main._set_activity("Stopping")
                except Exception:
                    pass
        self._refresh_activity(force=True)

    def _on_history_open(self, row):
        """Open button inside an expanded history row."""
        from app.ui.hud_activity import open_target_for_row

        ok, msg = open_target_for_row(self.service, row)
        if not ok:
            self.error_label.setText(msg)
            self.error_label.setVisible(True)
        else:
            self.error_label.setVisible(False)

    def _refresh_activity(self, force=False):
        from app.ui.hud_activity import (
            activity_history,
            approval_snapshot,
            clean_activity_text,
            derive_state,
            task_steps_snapshot,
        )

        show_act = bool(self.prefs.get("hud_show_activity", True))
        assistant = getattr(self.service, "assistant", None)

        try:
            state = derive_state(
                self.service,
                assistant,
                voice=self.voice,
                recording=bool(getattr(self.voice, "recording", False))
                or bool(getattr(self.main, "_voice_listening", False)),
                speaking=bool(getattr(self.voice, "speaking", False)),
            )
        except Exception:
            state = "Ready"
        if state in ("Completed", "Failed", "Cancelled"):
            prev = getattr(self, "_last_derived_state", "")
            if prev != state:
                # Key includes the state so a second terminal event
                # of the same kind refreshes, different kinds replace.
                if state == "Completed":
                    self.notify("task-done", "Task finished.")
                elif state == "Failed":
                    self.notify("task-failed", "A task failed. Open JARVIS for details.")
                else:
                    self.notify("task-cancelled", "Task cancelled.")
        self._last_derived_state = state
        # Terminal states from replies: Failed (error reply) and
        # Cancelled (stopped event recently) stay visible briefly.
        until = getattr(self, "_terminal_until", 0.0)
        if time.monotonic() < until and state == "Ready":
            if self._last_reply_role == "error":
                state = "Failed"
            elif self.status_label.text() == "Cancelled":
                state = "Cancelled"
        if state == "Ready" and time.monotonic() >= until:
            self._last_reply_role = ""

        # A screen flow owns the header for up to 120s (capture /
        # analyse states). Do not stomp it with the generic state.
        if time.monotonic() < getattr(self, "_screen_until", 0.0):
            screen_text = self.status_label.text()
            if screen_text in (
                "Capturing screen…", "Analysing image…",
                "Analysis complete", "Vision model unavailable",
                "Capture failed",
            ):
                # Still refresh approval + cancel truth, keep header.
                try:
                    self.approval_box.setVisible(approval is not None)
                    if approval is not None:
                        lines = []
                        if approval.get("what"):
                            lines.append(str(approval["what"]))
                        if approval.get("why"):
                            lines.append(f"Why: {approval['why']}")
                        if approval.get("target"):
                            lines.append(f"Target: {approval['target']}")
                        if approval.get("impact"):
                            lines.append(f"Impact: {approval['impact']}")
                        self.approval_text.setText("\n".join(lines))
                        self.approval_snapshot = approval
                except Exception:
                    pass
                return
        # Header status: map to the exact Phase 4 words. Voice states
        # keep their words only when truly listening/speaking.
        label = state
        if state == "Listening":
            label = "Listening…"
        elif state == "Speaking":
            label = "Speaking…"
        elif state == "Thinking":
            label = "Thinking…"
        elif state == "Stopping":
            label = "Stopping…"
        self.set_status(label)

        try:
            approval = approval_snapshot(assistant)
        except Exception:
            approval = None
        self.approval_snapshot = approval
        key = ""
        if approval:
            key = "|".join([
                str(approval.get("kind", "")),
                str(approval.get("id", "")),
                str(approval.get("what", ""))[:80],
            ])
        shown_key = getattr(self, "_approval_key", "")
        if approval and key == shown_key and not force:
            pass  # keep current text; buttons already wired
        elif approval:
            self._approval_key = key
            lines = []
            if approval.get("what"):
                lines.append(str(approval["what"]))
            if approval.get("why"):
                lines.append(f"Why: {approval['why']}")
            if approval.get("target"):
                lines.append(f"Target: {approval['target']}")
            if approval.get("impact"):
                lines.append(f"Impact: {approval['impact']}")
            if approval.get("critical"):
                lines.append("Critical file: approve sends confirm.")
            if approval.get("stale"):
                lines.append("Stale: the file changed. It cannot be applied.")
            self.approval_text.setText("\n".join(lines))
            try:
                self._sync_approve_button(approval)
            except Exception:
                pass
        elif not approval:
            self._approval_key = ""

        # State + steps + history panels.
        if not show_act:
            self.activity_label.setVisible(False)
            self.state_label.setVisible(False)
            self.steps_label.setVisible(False)
            self.history_box.setVisible(False)
        else:
            self.activity_label.setVisible(True)
            try:
                snap_steps = task_steps_snapshot(self.service, assistant)
            except Exception:
                snap_steps = None
            state_lines = [f"State: {state}"]
            busy_now = bool(
                getattr(self.service, "busy", False)
                or getattr(self.main, "busy", False)
            )
            if snap_steps and snap_steps.get("title"):
                state_lines.append(
                    clean_activity_text(str(snap_steps["title"]), 120)
                )
            if snap_steps and int(snap_steps.get("total") or 0) > 0:
                state_lines.append(
                    f"Steps: {snap_steps.get('done', 0)} of "
                    f"{snap_steps.get('total', 0)} done"
                )
            self.state_label.setText("\n".join(state_lines))
            self.state_label.setVisible(True)

            if snap_steps and snap_steps.get("steps"):
                step_lines = []
                for step in snap_steps["steps"][:8]:
                    mark = str(step.get("mark", "pending"))
                    name = clean_activity_text(
                        str(step.get("stage", "")).replace("_", " "),
                        60,
                    )
                    if mark == "done":
                        step_lines.append(f"✓ {name}")
                    elif mark == "current":
                        step_lines.append(f"▶ {name} (current)")
                    elif mark == "failed":
                        step_lines.append(f"✗ {name} (failed)")
                    else:
                        step_lines.append(f"○ {name}")
                self.steps_label.setText("\n".join(step_lines))
                self.steps_label.setVisible(True)
            else:
                self.steps_label.setVisible(False)

            try:
                rows = activity_history(self.service, limit=6)
            except Exception:
                rows = []
            self._history_rows = rows
            if rows:
                lines = []
                for idx, row in enumerate(rows):
                    expanded = (
                        f"{row.get('time','')}|{row.get('tool','')}"
                        in self._history_expanded
                    )
                    head = (
                        f"{row.get('time','')}  {row.get('label','')} "
                        f"— {row.get('status','')}"
                    ).strip()
                    if row.get("message"):
                        head += f" · {row['message']}"
                    lines.append(head + ("  (expanded)" if expanded else ""))
                    if expanded:
                        if row.get("detail"):
                            lines.append(f"    Args: {row['detail']}")
                        if row.get("code"):
                            lines.append(f"    Code: {row['code']}")
                        dur = row.get("duration", 0)
                        lines.append(f"    Took: {dur:.2f}s")
                self.history_list.setText("\n".join(lines))
                # Real Expand/Open buttons, rebuilt only when rows change.
                sig = tuple(
                    (r.get("time", ""), r.get("tool", ""), r.get("status", ""))
                    for r in rows
                )
                if getattr(self, "_history_sig", None) != sig or force:
                    self._history_sig = sig
                    layout = self.history_rows_layout
                    while layout.count():
                        item = layout.takeAt(0)
                        widget = item.widget()
                        if widget is not None:
                            widget.deleteLater()
                    for row in rows:
                        key = f"{row.get('time','')}|{row.get('tool','')}"
                        btn_row = QWidget(self.history_rows_box)
                        row_layout = QHBoxLayout(btn_row)
                        row_layout.setContentsMargins(0, 0, 0, 0)
                        row_layout.setSpacing(6)
                        expanded = key in self._history_expanded
                        expand_btn = Button(
                            "Collapse" if expanded else "Expand",
                            kind="hud_text", parent=btn_row,
                        )
                        expand_btn.setCursor(Qt.PointingHandCursor)
                        expand_btn.setToolTip(
                            "Show arguments, code and time for this step"
                        )
                        expand_btn.clicked.connect(
                            lambda _checked=False, k=key: (
                                self._history_expanded.discard(k)
                                if k in self._history_expanded
                                else self._history_expanded.add(k),
                                self._refresh_activity(force=True),
                            )
                        )
                        row_layout.addWidget(expand_btn)
                        # Open only when this row names a real path.
                        from app.ui.hud_activity import _row_has_path

                        if _row_has_path(self.service, row):
                            open_btn = Button("Open", kind="hud_text", parent=btn_row)
                            open_btn.setCursor(Qt.PointingHandCursor)
                            open_btn.setToolTip(
                                "Open the file or folder from this step"
                            )
                            open_btn.clicked.connect(
                                lambda _checked=False, r=dict(row): (
                                    self._on_history_open(r)
                                )
                            )
                            row_layout.addWidget(open_btn)
                        row_layout.addStretch(1)
                        layout.addWidget(btn_row)
                self.history_box.setVisible(True)
            else:
                self.history_box.setVisible(False)

            # Legacy one-line activity: latest tool only, truthful.
            if rows:
                latest = rows[0]
                self.activity_label.setText(
                    f"{latest['label']} — {latest['status']}"
                    + (f" · {latest['message']}" if latest.get("message") else "")
                )
            elif busy_now:
                self.activity_label.setText("Thinking…")
            else:
                self.activity_label.setText("")

        # Approval box: visible whenever waiting, even if activity off.
        self.approval_box.setVisible(approval is not None)
        if approval is not None:
            try:
                self._sync_approve_button(approval)
            except Exception:
                pass
        if approval is None:
            self._approval_key = ""

        # Cancel button: only when cancellation can really happen.
        cancellable = False
        try:
            if bool(getattr(self.service, "busy", False)):
                cancellable = True
            snap = None
            try:
                from app.ui.hud_activity import workflow_snapshot

                snap = workflow_snapshot(assistant)
            except Exception:
                snap = None
            if snap and snap["status"] in (
                "planning", "awaiting_approval",
                "awaiting_test_approval",
            ) and not snap["written"]:
                cancellable = True
        except Exception:
            cancellable = False
        self.cancel_btn.setVisible(bool(cancellable))

    def _render_messages(self, messages, live_text=""):
        # Assistant text uses the shared Markdown renderer (same as the
        # main chat) so bold, lists and code blocks read the same way.
        # While streaming, plain escaped text is used: a half-written
        # code fence re-rendered as Markdown flickers. The final reply
        # render below always uses full Markdown.
        from app.ui.qt_render import render_markdown

        def assistant_html(raw):
            family = ""
            code_family = ""
            try:
                family = self.fonts.get("family", "") if self.fonts else ""
                code_family = (
                    self.fonts.get("code_family", "") if self.fonts else ""
                )
            except Exception:
                pass
            return render_markdown(
                str(raw or ""), self.colors, family, code_family
            )

        def time_text(value):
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

        parts = []
        for message in messages or []:
            role = message.get("role")
            text = str(message.get("text", "")).strip()
            if not text:
                continue
            stamp = time_text(message.get("time"))
            if role == "user":
                name = "YOU · VOICE" if message.get("source") == "voice" else "YOU"
                if stamp:
                    name = f"{name} · {stamp}"
                parts.append(
                    f"<div><b style='color:{self.colors.get('accent', '#fff')}'>{_escape(name)}</b><br>{_escape(text)}</div>"
                )
            elif role == "assistant":
                if live_text and text == live_text.strip():
                    continue
                name = f"JARVIS · {stamp}" if stamp else "JARVIS"
                name_html = (
                    f"<b style='color:{self.colors.get('success', '#fff')}'>"
                    f"{_escape(name)}</b>"
                )
                parts.append(f"<div>{name_html}{assistant_html(text)}</div>")
            elif role == "error":
                name = f"PROBLEM · {stamp}" if stamp else "PROBLEM"
                parts.append(
                    f"<div><b style='color:{self.colors.get('error', '#fff')}'>{_escape(name)}</b><br>{_escape(text)}</div>"
                )
        if live_text and str(live_text).strip():
            parts.append(
                f"<div><b style='color:{self.colors.get('success', '#fff')}'>JARVIS  ·  WRITING</b><br>{_escape(str(live_text))}</div>"
            )
        html = "<br><br>".join(parts[-30:])
        self.messages_label.setText(html)
        self._scroll_messages_bottom()

    def _append_local(self, name, text):
        current = self.messages_label.text()
        chunk = (
            f"<div><b>{_escape(name)}</b><br>{_escape(text)}</div>"
        )
        self.messages_label.setText(
            (current + "<br><br>" + chunk) if current else chunk
        )
        self._scroll_messages_bottom()

    def _deliver_screen_text(self, text):
        """Save one screen result to the shared chat and show it.

        Screen results from the HUD must appear in the main conversation
        history too, so both views show the same final message.
        """

        text = str(text or "").strip()

        if not text:
            return

        main = getattr(self, "main", None)
        service = getattr(main, "service", None) if main is not None else None
        store = getattr(service, "store", None) if service is not None else None
        conversation = getattr(service, "current_id", None) if service is not None else None

        if store is not None and conversation:
            try:
                store.append(conversation, "assistant", text, source="screen")
                if hasattr(main, "_render_current"):
                    main._render_current()
                if hasattr(self, "sync_from_main"):
                    self.sync_from_main()
                return
            except Exception:
                pass

        self._append_local("SCREEN", text)

    def set_status(self, text):
        self.status_label.setText(str(text or "Ready"))

    def _refresh_dots(self):
        colors = self.colors
        data = self._last_status or {}
        models = data.get("models") or []
        lm_error = data.get("lm_error") or ""
        connected = not lm_error and bool(models)
        self.conn_dot.setStyleSheet(
            f"color:{colors.get('success' if connected else 'error', '#888')};"
        )
        self.conn_dot.setToolTip(
            "AI connected" if connected else "AI not connected"
        )
        voice = data.get("voice") or {}
        voice_ok = bool(voice.get("whisper")) if voice else False
        if getattr(self, "_voice_muted", False):
            self.mic_dot.setStyleSheet(
                f"color:{colors.get('muted', '#888')};"
            )
            self.mic_dot.setToolTip("Microphone muted")
            return
        recording = bool(getattr(self.voice, "recording", False)) or bool(
            getattr(self.main, "_voice_listening", False)
        )
        speaking = bool(getattr(self.voice, "speaking", False))
        handsfree = bool(getattr(self.main, "_continuous_active", False))
        lstate = getattr(self, "_listener_state", "") or str(
            getattr(self.main, "_voice_state", "") or ""
        )
        if lstate == "unavailable":
            color = colors.get("error", "#888")
            tip = "Microphone error"
        elif recording:
            color = colors.get("accent", "#888")
            tip = "Listening"
        elif speaking:
            color = colors.get("success", "#888")
            tip = "Speaking"
        elif handsfree:
            color = colors.get("accent", "#888")
            tip = "Hands-free on"
        elif voice_ok:
            color = colors.get("success", "#888")
            tip = "Voice ready"
        else:
            color = colors.get("muted", "#888")
            tip = "Voice status unknown"
        self.mic_dot.setStyleSheet(f"color:{color};")
        self.mic_dot.setToolTip(tip)

    def refresh_footer(self):
        try:
            from config.settings import Settings

            model = str(Settings.LLM_MODEL or "no model").strip() or "no model"
        except Exception:
            model = "no model"
        self.model_label.setText(model)
        mode = self.prefs.get("voice_mode", "text_voice")
        lang = self.prefs.get("language") or "auto"
        voice_text = {
            "text": "Voice off",
            "voice": "Voice replies",
            "text_voice": "Text + voice",
        }.get(str(mode), "Text + voice")
        self.voice_label.setText(f"{voice_text} · {str(lang).upper()}")
        for label in (self.model_label, self.voice_label):
            label.updateGeometry()
        self._sync_footer_height()
        self._refresh_dots()

    # ------------------------------------------------------------------
    # attachments (Phase 5). Shared helper; sends via the main window.
    # ------------------------------------------------------------------

    def attach_files_dialog(self):
        from app.ui.attachments import FILE_FILTER

        picked, _selected = QFileDialog.getOpenFileNames(
            self,
            "Attach files",
            "",
            FILE_FILTER,
        )
        self.add_attachments(picked or [])

    def add_attachments(self, paths):
        """Validate and add picked files. Returns (added, error_text).

        Text/code files are read at once. Images are analysed on a
        worker thread through the main window path, so both windows
        share one state. PDF/Office files are refused with a reason.
        """
        from app.ui.attachments import (
            MAX_ATTACHMENTS,
            AttachmentError,
            check_path,
            file_type_label,
            is_image,
            read_text_file,
        )

        error_text = ""
        added = 0
        for path in paths or []:
            main_items = getattr(self.main, "_pending_attachments", None)
            if main_items is None:
                main_items = []
                self.main._pending_attachments = main_items
            if len(main_items) >= MAX_ATTACHMENTS:
                error_text = (
                    f"I can attach at most {MAX_ATTACHMENTS} files at once. "
                    f"I did not attach {Path(str(path)).name}."
                )
                break
            try:
                resolved, ext, size = check_path(path)
            except AttachmentError as error:
                error_text = str(error)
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
                    error_text = str(error)
                    continue
                item["pending"] = False
            main_items.append(item)
            self._hud_attachments = list(main_items)
            added += 1
            if item["kind"] == "image":
                # Reuse the main window worker + event queue.
                if hasattr(self.main, "_prepare_attachment_image"):
                    self.main._prepare_attachment_image(item)
                else:
                    from app.ui.attachments import AttachmentPreparer

                    def done(it, block, error, _item=item):
                        item["pending"] = False
                        item["block"] = block
                        item["error"] = error
                        QTimer.singleShot(
                            0, self._refresh_attach_chips
                        )

                    AttachmentPreparer().prepare_image(item, done)
        self._hud_attachments = list(
            getattr(self.main, "_pending_attachments", [])
        )
        self._refresh_attach_chips()
        if error_text:
            self.error_label.setText(error_text)
            self.error_label.setVisible(True)
        self.input_edit.setFocus()
        self._sync_send_buttons()
        return added, error_text

    def _on_main_attachment_ready(self, name, block, error):
        """Main window finished one image. Refresh chips + send state."""
        self._hud_attachments = list(
            getattr(self.main, "_pending_attachments", [])
        )
        self._refresh_attach_chips()
        if error:
            self.error_label.setText(error)
            self.error_label.setVisible(True)
        self._sync_send_buttons()

    def _refresh_attach_chips(self):
        box = getattr(self, "attach_chips_box", None)
        if box is None:
            return
        layout = self.attach_chips_layout
        while layout.count():
            taken = layout.takeAt(0)
            widget = taken.widget()
            if widget is not None:
                widget.deleteLater()
        items = getattr(self.main, "_pending_attachments", [])
        self._hud_attachments = list(items)
        for idx, item in enumerate(items):
            from app.ui.attachments import attachment_label

            row = QWidget(box)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)
            label = QLabel(attachment_label(item), row)
            label.setObjectName("hudChip")
            if item.get("pending"):
                label.setText(attachment_label(item) + " · reading…")
            elif item.get("error"):
                label.setText(attachment_label(item) + " · failed")
            row_layout.addWidget(label, 1)
            remove = Button("Remove", kind="hud_text", parent=row)
            remove.setCursor(Qt.PointingHandCursor)
            remove.clicked.connect(
                lambda _checked=False, i=idx: self._remove_attachment(i)
            )
            row_layout.addWidget(remove)
            layout.addWidget(row)
        box.setVisible(bool(items))

    def _remove_attachment(self, index):
        items = getattr(self.main, "_pending_attachments", [])
        if 0 <= index < len(items):
            items.pop(index)
        self._hud_attachments = list(items)
        self._refresh_attach_chips()
        self._sync_send_buttons()
        self.input_edit.setFocus()

    def stop_generation(self):
        """Stop now through the main window (one backend, one stop)."""
        try:
            if hasattr(self.main, "stop_current"):
                self.main.stop_current()
            elif hasattr(self.main, "service"):
                self.main.service.cancel()
        except Exception:
            pass
        self.set_status("Stopping…")

    def _sync_send_buttons(self):
        busy = bool(getattr(self.main, "busy", False)) or self._hud_sending
        try:
            self.stop_btn.setVisible(bool(busy))
        except Exception:
            pass
        has_text = bool(self.input_edit.toPlainText().strip())
        ready = any(
            a.get("block")
            for a in getattr(self.main, "_pending_attachments", [])
        )
        enabled = (has_text or ready) and not busy
        self.send_btn.setEnabled(enabled)
        self.attach_btn.setEnabled(not busy)

    def send_text(self):
        text = self.input_edit.toPlainText().strip()
        block, error = "", ""
        getter = getattr(self.main, "_attachment_block", None)
        if getter is not None:
            try:
                block, error = getter()
            except Exception:
                block, error = "", ""
        if error:
            self.error_label.setText(error)
            self.error_label.setVisible(True)
            return
        if not text and not block:
            return
        # Follow-up about the held screenshot: same picture, no new
        # capture. Only when a screenshot is held and the words are
        # about the picture/screen. Normal chat falls through.
        low = text.lower()
        vision = getattr(
            getattr(self.service, "assistant", None), "vision", None
        )
        if (
            not block
            and vision is not None
            and vision.has_current
            and any(w in low for w in (
                "screenshot", "screen", "picture", "image",
                "what is wrong", "what's wrong", "visible",
            ))
        ):
            if self.screen_followup(text):
                self.input_edit.clear()
                self._append_local("YOU", text)
                return
        if bool(getattr(self.main, "busy", False)) or self._busy:
            self.set_status("Please wait for the current answer")
            return
        self.error_label.setVisible(False)
        self.input_edit.clear()
        outgoing = (block + "\n\n" + text).strip() if block else text
        # Main window send path owns busy state, queue, voice pause and
        # reply speech. It also consumes the shared attachment list.
        if hasattr(self.main, "_start_message"):
            self._hud_sending = True
            try:
                if block:
                    # _start_message sends the full text; clear shared
                    # list here because main send_text clearing is the
                    # path for typed input, not this direct call.
                    self.main._pending_attachments = []
                self.main._start_message(outgoing, "text")
            finally:
                self._hud_sending = False
            self._hud_attachments = []
            self._refresh_attach_chips()
            self._busy = True
            self.set_status("Thinking…")
            self._refresh_activity()
            self._sync_send_buttons()
            return
        # Fallback service path (no main _start_message in tests).
        self._append_local("YOU", text)
        self._busy = True
        self.set_status("Thinking…")
        self._refresh_activity()
        threading.Thread(
            target=self._send_worker,
            args=(outgoing, "text"),
            daemon=True,
        ).start()

    def _send_worker(self, text, source):
        try:
            self.main.service.send(text, source=source)
        except Exception as error:
            self.error_label.setText(
                f"I could not finish that request. {error}"
            )
            self.error_label.setVisible(True)
            self._busy = False
            self.set_status("Ready")

    # ------------------------------------------------------------------
    # Phase 7 voice states and controls (all real, shared with main)
    # ------------------------------------------------------------------

    def voice_state_text(self):
        """One truthful voice word from real flags only."""
        main = self.main
        if self._voice_muted:
            return "Mic muted"
        if getattr(self.voice, "speaking", False):
            return "Speaking"
        if getattr(main, "busy", False):
            return "Thinking"
        if getattr(self.voice, "recording", False) or getattr(
            main, "_voice_listening", False
        ):
            if time.monotonic() - self._speech_heard_at < 30 and self._speech_heard_at:
                return "Speech detected"
            return "Listening"
        listener = getattr(main, "voice_loop", None)
        lstate = self._listener_state or str(
            getattr(main, "_voice_state", "") or ""
        )
        if lstate == "unavailable" or getattr(main, "_voice_error", False):
            return "Mic error"
        if lstate == "processing":
            return "Processing speech"
        if lstate == "recovering":
            return "Recovering mic"
        if lstate == "loading":
            return "Starting mic…"
        if getattr(main, "_continuous_active", False):
            return "Hands-free on"
        if listener is not None and bool(getattr(listener, "running", False)):
            return "Waiting for wake word"
        if self._voice_error_text and "microphone" in self._voice_error_text.lower():
            return "Mic error"
        return "Mic off"

    def _sync_voice_controls(self):
        """Sync HUD voice widgets from real state. Called on poll."""
        try:
            text = self.voice_state_text()
        except Exception:
            text = "Mic off"
        try:
            self.voice_state_label.setText(text)
        except Exception:
            pass
        colors = self.colors
        if text in ("Listening", "Speech detected"):
            colour = colors.get("accent", "#888")
        elif text == "Speaking":
            colour = colors.get("success", "#888")
        elif text in ("Mic error", "Recovering mic"):
            colour = colors.get("error", "#888")
        elif text == "Thinking":
            colour = colors.get("accent", "#888")
        elif text == "Mic muted" or text == "Mic off":
            colour = colors.get("muted", "#888")
        else:
            colour = colors.get("success", "#888")
        try:
            self.voice_state_label.setStyleSheet(f"color:{colour};")
        except Exception:
            pass
        speaking = bool(getattr(self.voice, "speaking", False))
        try:
            self.stop_speaking_btn.setVisible(speaking)
        except Exception:
            pass
        try:
            self.mic_mute_btn.setText(
                "Unmute mic" if self._voice_muted else "Mute mic"
            )
        except Exception:
            pass
        # Mic button: on while recording, accent dot handled in _refresh_dots.
        recording = bool(getattr(self.voice, "recording", False)) or bool(
            getattr(self.main, "_voice_listening", False)
        )
        try:
            self.mic_btn.setChecked(False)
            self.mic_btn.setText("")
            apply_icon(self.mic_btn, "mic", self.colors, 16)
        except Exception:
            pass
        try:
            self.mic_btn.setToolTip(
                "Recording — click to stop and send"
                if recording
                else "Click to start listening. Click again to stop and send."
            )
        except Exception:
            pass
        # Hands-free switch mirrors the main window's continuous state.
        on = bool(getattr(self.main, "_continuous_active", False))
        try:
            if bool(self.handsfree_switch.isChecked()) != on:
                self.handsfree_switch.blockSignals(True)
                self.handsfree_switch.setChecked(on)
                self.handsfree_switch.blockSignals(False)
        except Exception:
            pass

    def toggle_mute(self):
        """Mute or unmute the HUD microphone button."""
        self._voice_muted = not self._voice_muted
        if self._voice_muted:
            # Stop a HUD-started recording at once; never record muted.
            try:
                if getattr(self.voice, "recording", False):
                    self.voice.stop_recording()
            except Exception:
                pass
            self.set_status("Mic muted")
        else:
            self.set_status("Ready")
        self._sync_voice_controls()
        self._refresh_dots()

    def stop_speaking(self):
        """Stop JARVIS speaking now (interrupt)."""
        try:
            if hasattr(self.voice, "stream_active") and self.voice.stream_active():
                self.voice.stream_cancel()
                return
        except Exception:
            pass
        try:
            if hasattr(self.voice, "interrupt_speech"):
                self.voice.interrupt_speech()
            else:
                self.voice.stop_speaking()
        except Exception:
            pass
        try:
            if hasattr(self.main, "_set_speaking_ui"):
                self.main._set_speaking_ui(False)
        except Exception:
            pass
        self.set_status("Ready")
        self._refresh_activity()
        self._sync_voice_controls()

    def _on_handsfree_toggled(self, on):
        """Explicit consent only: mirror the main window switch."""
        if not bool(self.prefs.get("hud_voice", True)):
            self.set_status("Voice is off in HUD settings")
            self._sync_voice_controls()
            return
        if self._voice_muted:
            self.set_status("Mic muted — unmute first")
            self._sync_voice_controls()
            return
        main = self.main
        if bool(on) == bool(getattr(main, "_continuous_active", False)):
            return
        if hasattr(main, "toggle_continuous"):
            main.toggle_continuous()
        elif hasattr(main, "_set_continuous"):
            main._set_continuous(bool(on))
        self._sync_voice_controls()

    def toggle_mic(self):
        if not bool(self.prefs.get("hud_voice", True)):
            self.set_status("Voice is off in HUD settings")
            return
        if self._voice_muted:
            self.set_status("Mic muted — press Unmute mic")
            return
        main = self.main
        # Interrupt: talking while JARVIS speaks stops the old speech
        # and takes the new input (main toggle_recording handles it).
        if getattr(self.voice, "speaking", False) and not getattr(
            main, "busy", False
        ):
            self.stop_speaking()
            self.set_status("Ready — press the mic and speak")
            return
        if bool(getattr(main, "busy", False)) and not getattr(
            self.voice, "recording", False
        ):
            self.set_status("Please wait for the current answer")
            return
        # Delegate to the main window so one mic stream exists at a time.
        # First click starts, second click stops and sends.
        if hasattr(main, "toggle_recording"):
            main.toggle_recording()
            if getattr(self.voice, "recording", False) or getattr(
                main, "_voice_listening", False
            ):
                self.set_status("Listening…")
            else:
                self.set_status("Ready")
            self._sync_voice_controls()
            self._refresh_dots()

    # ------------------------------------------------------------------
    # screen awareness (explicit action only, honest about vision)
    # ------------------------------------------------------------------

    def screen_action(self):
        """Open the screen menu (explicit action only). Preview first."""
        if not bool(self.prefs.get("hud_screen_permission", False)):
            self.error_label.setText(
                "Screen reading is off. Turn on "
                "'Allow screen reading in HUD' in Settings > HUD, "
                "then press this button again."
            )
            self.error_label.setVisible(True)
            return
        self.error_label.setVisible(False)
        self.set_status("Ready")
        self._screen_until = time.monotonic() + 120
        try:
            from app.ui.screen_menu import run_capture_flow

            def work():
                out = run_capture_flow(self.main, hud=self)
                text = ""
                if out:
                    text = str(out.get("text") or "")
                if out and not out.get("cancelled") and not out.get("failed"):
                    label = str(out.get("label") or "screenshot")
                    head = f"[{label}] "
                    if out.get("vision"):
                        head += f"(vision: {out.get('model') or 'model'})\n"
                    elif out.get("status") == "Vision model unavailable":
                        head += "(vision model unavailable, OCR text)\n"
                    if out.get("kept_path"):
                        head += f"Saved copy: {out['kept_path']}\n"
                    text = head + text
                if text:
                    self._deliver_screen_text(text)
                status = str((out or {}).get("status") or "Ready")
                self.set_status(status if status in (
                    "Ready", "Analysis complete",
                    "Vision model unavailable", "Capture failed",
                ) else "Ready")
                if out and out.get("failed"):
                    self.error_label.setText(text)
                    self.error_label.setVisible(bool(text))

            # The menu/preview must run on the GUI thread. Run it now;
            # capture itself is one quick grab, analysis may take time.
            work()
        except Exception as error:
            self.error_label.setText(
                f"I could not read the screen. {error}"
            )
            self.error_label.setVisible(True)
            self.set_status("Capture failed")

    def screen_followup(self, question):
        """
        Ask about the held screenshot (same picture, no new capture).
        Returns True when a follow-up was sent. Runs the vision model
        if loaded; else answers honestly that vision is unavailable
        and re-reads OCR text. Never captures a new picture.
        """
        vision = getattr(self.service.assistant, "vision", None)
        if vision is None or not vision.has_current:
            return False
        text_q = str(question or "").strip()
        if not text_q:
            return False
        self.set_status("Analysing image…")

        def work():
            try:
                model_id, _status = vision.resolve_model()
                if model_id:
                    answer = vision.client.analyse(
                        vision._current["path"],
                        question=text_q, model=model_id,
                    )
                    self._screen_done(answer, "Analysis complete")
                    return
                # No vision: keep the OCR text of the held picture as the
                # fallback and say clearly that vision is not available.
                note = vision.unavailable_text()
                current = getattr(vision, "_current", None) or {}
                held_path = current.get("path")
                assistant = getattr(self.service, "assistant", None)
                ocr = getattr(assistant, "ocr_engine", None) or getattr(
                    assistant, "ocr", None
                )
                ocr_text = ""
                if ocr is not None and held_path:
                    try:
                        ocr_text = str(ocr.read(held_path) or "").strip()
                    except Exception:
                        ocr_text = ""
                if ocr_text:
                    body = (
                        note
                        + "\n\nVisible screen text (OCR): "
                        + " ".join(ocr_text.split())[:2000]
                        + "\n\nNo new picture was taken."
                    )
                else:
                    body = (
                        note
                        + "\n\nAsk again after loading a vision "
                        "model in LM Studio. No new picture was taken."
                    )
                self._screen_done(body, "Vision model unavailable")
            except Exception as error:
                self._screen_done(
                    f"I could not analyse that picture again. {error}",
                    "Capture failed",
                )

        threading.Thread(target=work, daemon=True).start()
        return True

    def _screen_done(self, text, status="Ready"):
        def show():
            self._deliver_screen_text(text)
            self.set_status(str(status or "Ready"))

        QTimer.singleShot(0, show)


def make_hud(main_window):
    """Build the one HUD instance for a main window."""
    return JarvisHud(main_window)

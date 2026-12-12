"""
Floating HUD for JARVIS.

One compact always-on-top window that uses the same DesktopService,
VoiceService and conversation as the main window. It never creates a
second backend. Closing the HUD only hides it; JARVIS keeps running.

Text replies are not streamed token by token: the local backend returns
one full answer. The HUD shows real activity (thinking, tool lines from
the audit log, speaking) and then the full reply.
"""

import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter, QPainterPath, QPen, QColor
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.ui import qt_theme
from app.ui.design_system import icon as ds_icon
from app.ui.services import tool_label


def _escape(text):
    from html import escape

    return escape(str(text), quote=True)


class HudCanvas(QWidget):
    """Paints a rounded translucent panel behind the HUD controls."""

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self.colors = colors
        self.setAttribute(Qt.WA_TranslucentBackground, True)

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
        self.setMinimumSize(320, 180)

        self._drag_offset = None
        self._collapsed = bool(self.prefs.get("hud_collapsed", False))
        self._expanded_size = None
        self._tool_mark = main_window.service.audit_mark()
        self._busy = False
        self._last_status = {}
        self._screen_capture = None
        self._ocr = None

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
        header_layout.addWidget(self.conn_dot)
        self.mic_dot = QLabel("●", header)
        self.mic_dot.setFixedSize(16, 16)
        self.mic_dot.setAlignment(Qt.AlignCenter)
        header_layout.addWidget(self.mic_dot)

        self.expand_btn = QPushButton("⌃", header)
        self.expand_btn.setObjectName("hudIconButton")
        self.expand_btn.setFixedSize(28, 28)
        self.expand_btn.setToolTip("Expand or collapse")
        self.expand_btn.setCursor(Qt.PointingHandCursor)
        self.expand_btn.clicked.connect(self.toggle_collapse)
        header_layout.addWidget(self.expand_btn)

        self.screen_btn = QPushButton(header)
        self.screen_btn.setObjectName("hudIconButton")
        self.screen_btn.setFixedSize(28, 28)
        self.screen_btn.setIcon(ds_icon("eye", self.colors, 16))
        self.screen_btn.setToolTip("Look at screen (menu, preview, then analyse)")
        self.screen_btn.setCursor(Qt.PointingHandCursor)
        self.screen_btn.clicked.connect(self.screen_action)
        header_layout.addWidget(self.screen_btn)

        self.hide_btn = QPushButton("–", header)
        self.hide_btn.setObjectName("hudIconButton")
        self.hide_btn.setFixedSize(28, 28)
        self.hide_btn.setToolTip("Hide HUD (Ctrl+Shift+H shows it again)")
        self.hide_btn.setCursor(Qt.PointingHandCursor)
        self.hide_btn.clicked.connect(self.hide_hud)
        header_layout.addWidget(self.hide_btn)

        self.close_btn = QPushButton("✕", header)
        self.close_btn.setObjectName("hudIconButton")
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setToolTip("Close HUD. JARVIS keeps running.")
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_hud)
        header_layout.addWidget(self.close_btn)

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

        outer.addWidget(self.body, 1)

        # Composer.
        self.composer = QWidget(self.canvas)
        composer_layout = QHBoxLayout(self.composer)
        composer_layout.setContentsMargins(0, 0, 0, 0)
        composer_layout.setSpacing(6)

        self.input_edit = QLineEdit(self.composer)
        self.input_edit.setObjectName("hudInput")
        self.input_edit.setPlaceholderText("Ask JARVIS…")
        self.input_edit.returnPressed.connect(self.send_text)
        composer_layout.addWidget(self.input_edit, 1)

        self.mic_btn = QPushButton(self.composer)
        self.mic_btn.setObjectName("hudIconButton")
        self.mic_btn.setFixedSize(32, 32)
        self.mic_btn.setIcon(ds_icon("mic", self.colors, 16))
        self.mic_btn.setToolTip("Speak to JARVIS")
        self.mic_btn.setCursor(Qt.PointingHandCursor)
        self.mic_btn.clicked.connect(self.toggle_mic)
        composer_layout.addWidget(self.mic_btn)

        self.send_btn = QPushButton("Send", self.composer)
        self.send_btn.setObjectName("hudSendButton")
        self.send_btn.setFixedSize(62, 32)
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.clicked.connect(self.send_text)
        composer_layout.addWidget(self.send_btn)

        outer.addWidget(self.composer)

        # Footer: model, voice, open full app.
        footer = QWidget(self.canvas)
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(6)
        self.model_label = QLabel("", footer)
        self.model_label.setObjectName("hudFooter")
        footer_layout.addWidget(self.model_label, 1)
        self.voice_label = QLabel("", footer)
        self.voice_label.setObjectName("hudFooter")
        footer_layout.addWidget(self.voice_label)
        self.open_btn = QPushButton("Open JARVIS", footer)
        self.open_btn.setObjectName("hudOpenButton")
        self.open_btn.setCursor(Qt.PointingHandCursor)
        self.open_btn.clicked.connect(self.open_full)
        footer_layout.addWidget(self.open_btn)
        outer.addWidget(footer)

        self.setLayout(QVBoxLayout(self))
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.layout().setSpacing(0)
        self.layout().addWidget(self.canvas)

        self._apply_collapse()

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
        self.activity_label.setVisible(
            bool(self.prefs.get("hud_show_activity", True))
        )
        self.mic_btn.setEnabled(bool(self.prefs.get("hud_voice", True)))
        self._apply_collapse()
        self.refresh_footer()
        if self.isVisible():
            self._raise()

    def _screen_geometry(self):
        """Available screen area, or a sane fallback. Never huge."""
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            if geo.width() > 0 and geo.height() > 0:
                return geo
        return type("Geo", (), {"left": lambda s: 0, "top": lambda s: 0,
                                "right": lambda s: 1280,
                                "bottom": lambda s: 720,
                                "width": lambda s: 1280,
                                "height": lambda s: 720})()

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
        self.show()
        self._keep_on_screen()
        self._raise()
        self.input_edit.setFocus()

    def hide_hud(self):
        self._save_geometry()
        self.hide()

    def close_hud(self):
        """Hide only. The main window and backend keep running."""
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
        win = self.main
        win.show()
        win.raise_()
        win.activateWindow()
        if hasattr(win, "input"):
            try:
                win.input.setFocus()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # expand / collapse and drag
    # ------------------------------------------------------------------

    def _apply_collapse(self):
        collapsed = bool(self._collapsed)
        self.body.setVisible(not collapsed)
        self.expand_btn.setText("⌄" if collapsed else "⌃")
        self.expand_btn.setToolTip(
            "Expand HUD" if collapsed else "Collapse HUD"
        )
        if collapsed:
            if self.height() > 200:
                self._expanded_size = self.size()
            self.setFixedHeight(118)
        else:
            # Clear the fixed collapsed height before restoring size.
            self.setMinimumHeight(180)
            self.setMaximumHeight(max(180, self._screen_geometry().height() - 8))
            if self._expanded_size is not None and self._expanded_size.height() > 200:
                w, h = self._clamp_size(
                    self._expanded_size.width(),
                    self._expanded_size.height(),
                )
                self.resize(w, h)
            elif self.height() < 250:
                w, h = self._clamp_size(380, 460)
                self.resize(w, h)

    def _apply_collapse_restored(self):
        """Apply collapsed state without losing restored geometry."""
        self.body.setVisible(not self._collapsed)
        self.expand_btn.setText("⌄" if self._collapsed else "⌃")
        if self._collapsed:
            self._expanded_size = self.size()
            self.setFixedHeight(118)
        else:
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

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        self._keep_on_screen()
        self._save_geometry()
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._collapsed:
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
        self.refresh_footer()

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
        if kind == "reply":
            self.sync_from_main()
            self._busy = False
            # Speaking may follow; _poll_tick() corrects status each tick.
            self.set_status("Ready")
        elif kind == "stopped":
            self.sync_from_main()
            self._busy = False
            self.set_status("Stopped")
        elif kind == "speech":
            text = " ".join(str(event.get("text", "")).split())
            if text:
                self._append_local("YOU", text)
        elif kind == "activity":
            self.set_status(str(event.get("text", "Ready")))
        elif kind == "status":
            self._last_status = event.get("data", {}) or {}
            self.refresh_footer()
            self._refresh_dots()
        elif kind == "recording":
            self.set_status("Listening…" if event.get("on") else "Ready")
            self._refresh_dots()
        elif kind == "speaking":
            self.set_status("Speaking…" if event.get("on") else "Ready")
            self._refresh_dots()
        elif kind == "voice_state":
            state = str(event.get("state", ""))
            if state == "waiting":
                self.set_status("Voice ready")
            elif state == "wake":
                self.set_status("Listening…")
            elif state == "unavailable":
                self.set_status("Voice unavailable")
            self._refresh_dots()
        self._refresh_activity()

    def _poll_tick(self):
        """Called by main _poll each tick: keep status truthful."""
        self._busy = bool(getattr(self.main, "busy", False))
        if self._busy:
            self.set_status("Thinking…")
        elif getattr(self.voice, "speaking", False):
            self.set_status("Speaking…")
        elif getattr(self.voice, "recording", False) or getattr(self.main, "_voice_listening", False):
            self.set_status("Listening…")
        elif self.status_label.text() in ("Thinking…", "Speaking…"):
            self.set_status("Ready")
        self._refresh_activity()

    def _render_messages(self, messages):
        parts = []
        for message in messages or []:
            role = message.get("role")
            text = str(message.get("text", "")).strip()
            if not text:
                continue
            if role == "user":
                name = "YOU · VOICE" if message.get("source") == "voice" else "YOU"
                parts.append(
                    f"<div><b style='color:{self.colors.get('accent', '#fff')}'>{_escape(name)}</b><br>{_escape(text)}</div>"
                )
            elif role == "assistant":
                parts.append(
                    f"<div><b style='color:{self.colors.get('success', '#fff')}'>JARVIS</b><br>{_escape(text)}</div>"
                )
            elif role == "error":
                parts.append(
                    f"<div><b style='color:{self.colors.get('error', '#fff')}'>PROBLEM</b><br>{_escape(text)}</div>"
                )
        html = "<br><br>".join(parts[-30:])
        self.messages_label.setText(html)
        self._scroll_messages_bottom()

    def _scroll_messages_bottom(self):
        bar = self.messages_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        # Layout may not be final yet; repeat once after paint.
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    def _append_local(self, name, text):
        current = self.messages_label.text()
        chunk = (
            f"<div><b>{_escape(name)}</b><br>{_escape(text)}</div>"
        )
        self.messages_label.setText(
            (current + "<br><br>" + chunk) if current else chunk
        )
        self._scroll_messages_bottom()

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
        recording = bool(getattr(self.voice, "recording", False))
        speaking = bool(getattr(self.voice, "speaking", False))
        if recording or speaking:
            color = colors.get("accent", "#888")
        elif voice_ok:
            color = colors.get("success", "#888")
        else:
            color = colors.get("muted", "#888")
        self.mic_dot.setStyleSheet(f"color:{color};")
        self.mic_dot.setToolTip(
            "Listening" if recording
            else "Speaking" if speaking
            else "Voice ready" if voice_ok
            else "Voice status unknown"
        )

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
        self._refresh_dots()

    def _refresh_activity(self):
        if not bool(self.prefs.get("hud_show_activity", True)):
            self.activity_label.setVisible(False)
            return
        self.activity_label.setVisible(True)
        parts = []
        if self._busy or bool(getattr(self.main, "busy", False)):
            parts.append("Thinking…")
        records = []
        try:
            records = self.service.audit_since(self._tool_mark)
        except Exception:
            records = []
        for record in records[-3:]:
            msg = " ".join(str(record.message or "").split())
            if len(msg) > 90:
                msg = msg[:87].rstrip() + "…"
            line = f"{tool_label(record.tool)} — {record.status}"
            if msg:
                line += f" · {msg}"
            parts.append(line)
        activity = str(getattr(self.service, "activity", "") or "").strip()
        if activity and activity not in ("Ready", "Thinking"):
            parts.append(activity)
        if getattr(self.voice, "recording", False):
            parts.append("Listening…")
        if getattr(self.voice, "speaking", False):
            parts.append("Speaking…")
        self.activity_label.setText("\n".join(parts))

    # ------------------------------------------------------------------
    # send and voice (same paths as the main window)
    # ------------------------------------------------------------------

    def send_text(self):
        text = self.input_edit.text().strip()
        if not text:
            return
        # Follow-up about the held screenshot: same picture, no new
        # capture. Only when a screenshot is held and the words are
        # about the picture/screen. Normal chat falls through.
        low = text.lower()
        vision = getattr(
            getattr(self.service, "assistant", None), "vision", None
        )
        if (
            vision is not None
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
        # Use the main window path so busy state, queue, voice pause and
        # reply speech stay exactly the same as main-window sending.
        # _start_message shows the user bubble and begins busy; the
        # reply event then syncs the HUD from the shared store.
        if hasattr(self.main, "_start_message"):
            self.main._start_message(text, "text")
            self._busy = True
            self.set_status("Thinking…")
            self._refresh_activity()
            return
        self._append_local("YOU", text)
        self._busy = True
        self.set_status("Thinking…")
        self._refresh_activity()
        threading.Thread(
            target=self._send_worker,
            args=(text, "text"),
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

    def toggle_mic(self):
        if not bool(self.prefs.get("hud_voice", True)):
            self.set_status("Voice is off in HUD settings")
            return
        main = self.main
        if bool(getattr(main, "busy", False)):
            self.set_status("Please wait for the current answer")
            return
        # Delegate to the main window so one mic stream exists at a time.
        if hasattr(main, "toggle_recording"):
            main.toggle_recording()
            self.set_status(
                "Listening…" if getattr(main, "_voice_listening", False)
                or getattr(self.voice, "recording", False) else "Ready"
            )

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
                    self._append_local("SCREEN", text)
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
                # No vision: honest text, keep OCR as the fallback.
                note = vision.unavailable_text()
                self._screen_done(
                    note + "\n\nAsk again after loading a vision "
                    "model in LM Studio. No new picture was taken.",
                    "Vision model unavailable",
                )
            except Exception as error:
                self._screen_done(
                    f"I could not analyse that picture again. {error}",
                    "Capture failed",
                )

        threading.Thread(target=work, daemon=True).start()
        return True

    def _screen_done(self, text, status="Ready"):
        def show():
            self._append_local("SCREEN", text)
            self.set_status(str(status or "Ready"))

        QTimer.singleShot(0, show)


def make_hud(main_window):
    """Build the one HUD instance for a main window."""
    return JarvisHud(main_window)

"""
Screen capture menu + preview for JARVIS (Phase 3).

Flow (explicit user action only):
1. User opens the menu and picks: entire screen, one window,
   or a screen area (drag a box).
2. JARVIS captures one picture to the temp folder.
3. JARVIS shows a preview dialog: the picture, its size, and the
   vision state (ready / no vision model / capturing...). Buttons:
   "Analyse picture", "Cancel", and "Save picture" (opt-in only).
4. Cancel deletes the temp file at once. Nothing is sent anywhere.
5. Analyse hands the picture to the vision service (vision model if
   loaded, else OCR with an honest note). The temp file stays held
   in memory for follow-up questions, then is deleted on the next
   capture, on reset, or on close. Save also keeps a Pictures copy.

The preview dialog is modal only for this choice; capture never runs
in the background and never repeats on its own.
"""

from pathlib import Path

from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.ui import qt_theme


def _escape(text):
    from html import escape

    return escape(str(text), quote=True)


class RegionPicker(QWidget):
    """Transparent overlay: drag a box, Esc cancels. Returns rect or None."""

    def __init__(self, screen_geometry):
        super().__init__(None)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setGeometry(screen_geometry)
        self._start = None
        self._rect = None
        self._done = None

    def pick(self, done):
        self._done = done
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        app = QApplication.instance()
        if app is not None:
            app.processEvents()

    def _finish(self, rect):
        self.hide()
        self.close()
        if self._done is not None:
            self._done(rect)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._finish(None)
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._start = event.globalPosition().toPoint()
            self._rect = None
            event.accept()

    def mouseMoveEvent(self, event):
        if self._start is not None and event.buttons() & Qt.LeftButton:
            pos = event.globalPosition().toPoint()
            self._rect = QRect(self._start, pos).normalized()
            self.update()
            event.accept()

    def mouseReleaseEvent(self, event):
        rect = self._rect
        self._rect = None
        self._start = None
        if rect is None or rect.width() < 8 or rect.height() < 8:
            self._finish(None)
            return
        self._finish(rect)
        event.accept()

    def paintEvent(self, event):
        super().paintEvent(event)
        from PySide6.QtGui import QPainter, QPen, QColor

        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor(0, 0, 0, 90))
            if self._rect is not None and not self._rect.isNull():
                painter.setPen(QPen(QColor("#ffffff"), 2))
                painter.drawRect(self._rect)
            painter.setPen(QPen(QColor("#ffffff")))
            painter.drawText(
                16, 28,
                "Drag a box over the area. Press Esc to cancel.",
            )
        finally:
            painter.end()


class ScreenshotPreviewDialog(QDialog):
    """Preview before anything is analysed or sent. Cancel deletes."""

    def __init__(self, capture, label, vision_state, parent=None,
                 colors=None, keep_path=None):
        super().__init__(parent)
        self.setModal(True)
        self.setWindowTitle("Screenshot preview")
        self.resize(720, 520)
        self._capture = capture
        self._keep_path = keep_path

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        title = QLabel("Screenshot preview", self)
        title.setObjectName("hudTitle")
        layout.addWidget(title)

        info = QLabel(
            f"{_escape(label)} · {capture.width} by {capture.height} "
            f"pixels<br>{_escape(vision_state)}<br>"
            "Nothing has been sent anywhere yet. Cancel deletes this "
            "picture at once.",
            self,
        )
        info.setWordWrap(True)
        info.setObjectName("hudStatus")
        layout.addWidget(info)

        self.preview_label = QLabel("", self)
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setMinimumHeight(260)
        pixmap = QPixmap(str(capture.path))
        if not pixmap.isNull():
            scaled = pixmap.scaled(
                660, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            self.preview_label.setPixmap(scaled)
        else:
            self.preview_label.setText("(picture preview not available)")
        layout.addWidget(self.preview_label, 1)

        self.save_check = None
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        self.cancel_btn = QPushButton("Cancel (delete picture)", self)
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.clicked.connect(self._on_cancel)
        row.addWidget(self.cancel_btn)

        self.save_btn = QPushButton("Save picture, then analyse", self)
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.setToolTip(
            "Keeps a copy in your Pictures folder. Off by default."
        )
        self.save_btn.clicked.connect(self._on_save_analyse)
        row.addWidget(self.save_btn)

        self.analyse_btn = QPushButton("Analyse picture", self)
        self.analyse_btn.setCursor(Qt.PointingHandCursor)
        self.analyse_btn.clicked.connect(self._on_analyse)
        row.addWidget(self.analyse_btn, 1)
        layout.addLayout(row)
        self.result = None  # "analyse" | "cancel" | "save_analyse"

    def _on_cancel(self):
        self.result = "cancel"
        self.reject()

    def _on_analyse(self):
        self.result = "analyse"
        self.accept()

    def _on_save_analyse(self):
        self.result = "save_analyse"
        self.accept()


def vision_state_text(vision_service):
    """Short honest state line for the preview and HUD."""
    if vision_service is None:
        return "Vision model unavailable. OCR text reading only."
    try:
        model_id, status = vision_service.resolve_model()
    except Exception:
        return "Vision model unavailable. OCR text reading only."
    if model_id:
        return f"Vision model ready: {model_id}."
    return (
        "Vision model unavailable: no vision model is loaded in "
        "LM Studio. The active model "
        f"'{status.get('error') or 'text only'}' cannot look at "
        "pictures, so JARVIS will read visible text with OCR instead."
    )


def run_capture_flow(main_window, hud=None):
    """
    Menu -> capture -> preview -> analyse. Called from HUD/main button.

    Returns dict {status, text, vision, model, label, kept_path} or
    None when cancelled/failed. Status is one of the HUD states:
    Ready / Capturing screen / Analysing image / Analysis complete /
    Vision model unavailable / Capture failed.
    All file work stays in the temp folder unless Save was chosen.
    """
    from PySide6.QtWidgets import QMessageBox

    prefs = main_window.prefs
    if not bool(prefs.get("hud_screen_permission", False)):
        QMessageBox.information(
            main_window, "Screen reading is off",
            "Turn on 'Allow screen reading in HUD' in Settings > HUD, "
            "then press the screen button again.",
        )
        return None

    service = getattr(main_window, "service", None)
    assistant = getattr(service, "assistant", None) if service else None
    screen = getattr(assistant, "screen_capture", None)
    ocr = getattr(assistant, "ocr_engine", None)
    vision = getattr(assistant, "vision", None)
    if vision is None:
        try:
            from app.vision import ScreenVisionService

            vision = ScreenVisionService(screen=screen, ocr=ocr)
        except Exception:
            vision = None
    if screen is None:
        from computer_control.screen import ScreenCapture

        screen = ScreenCapture()

    # --- menu -----------------------------------------------------
    menu = QMenu(main_window)
    act_full = menu.addAction("Capture entire screen")
    windows = []
    try:
        windows = screen.list_windows() or []
    except Exception:
        windows = []
    act_window = menu.addAction("Capture a specific window…")
    act_window.setEnabled(bool(windows))
    if not windows:
        act_window.setToolTip("No titled windows found")
    act_region = menu.addAction("Capture a screen area…")
    menu.addSeparator()
    act_cancel = menu.addAction("Cancel capture")

    button_hint = hud.screen_btn if hud is not None and hasattr(hud, "screen_btn") else main_window
    chosen = menu.exec(button_hint.mapToGlobal(button_hint.rect().bottomLeft()))
    if chosen is None or chosen == act_cancel:
        return {"status": "Ready", "text": "", "cancelled": True}

    # --- capture (one picture, explicit action) --------------------
    if hud is not None:
        hud.set_status("Capturing screen…")
    capture = None
    label = "screenshot"
    try:
        if chosen == act_full:
            label = "entire screen"
            capture = screen.capture()
        elif chosen == act_region:
            label = "screen area"
            screen_geo = QApplication.primaryScreen().availableGeometry()
            picker = RegionPicker(screen_geo)
            holder = {}

            def _done(rect):
                holder["rect"] = rect

            picker.pick(_done)
            # RegionPicker is async via mouse events; run a local loop
            # until the user drags or presses Esc.
            from PySide6.QtCore import QEventLoop, QTimer as _T

            loop = QEventLoop()
            _T.singleShot(50, loop.quit)
            # Poll-free approach: spin processEvents until done/hidden.
            import time as _time

            end = _time.time() + 120
            while "rect" not in holder and _time.time() < end:
                QApplication.processEvents()
                if not picker.isVisible():
                    break
                _time.sleep(0.02)
            rect = holder.get("rect")
            try:
                picker.hide()
            except Exception:
                pass
            if rect is None:
                return {"status": "Ready", "text": "", "cancelled": True}
            capture = screen.capture_region(
                rect.left(), rect.top(), rect.width(), rect.height()
            )
        elif chosen == act_window:
            titles = [str(w.get("title") or "") for w in windows]
            pick, ok = QInputDialog.getItem(
                main_window, "Capture a window",
                "Choose a window:", titles, 0, False,
            )
            if not ok or not pick:
                return {"status": "Ready", "text": "", "cancelled": True}
            row = next(w for w in windows if str(w.get("title")) == pick)
            label = f"window: {pick}"
            capture = screen.capture_window_rect(
                row["left"], row["top"], row["width"], row["height"]
            )
    except Exception as error:
        if hud is not None:
            hud.set_status("Capture failed")
        return {
            "status": "Capture failed",
            "text": f"I could not capture the screen. {error}",
            "cancelled": False,
            "failed": True,
        }

    if capture is None:
        return {"status": "Ready", "text": "", "cancelled": True}

    # --- preview ---------------------------------------------------
    state_line = vision_state_text(vision)
    dialog = ScreenshotPreviewDialog(
        capture, label, state_line, parent=main_window,
        colors=getattr(main_window, "colors", None),
    )
    dialog.setStyleSheet(qt_theme.stylesheet(main_window.colors))
    dialog.exec()
    choice = dialog.result

    def _discard():
        try:
            screen.discard(capture)
        except Exception:
            pass
        if vision is not None:
            try:
                vision.discard_current(keep_file=False)
            except Exception:
                pass

    if choice == "cancel" or choice is None:
        _discard()
        if hud is not None:
            hud.set_status("Ready")
        return {"status": "Ready", "text": "", "cancelled": True}

    kept_path = ""
    if choice == "save_analyse":
        try:
            import shutil
            import datetime

            pictures = Path.home() / "Pictures"
            pictures.mkdir(parents=True, exist_ok=True)
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            dest = pictures / f"jarvis-screenshot-{stamp}.png"
            shutil.copy2(str(capture.path), str(dest))
            kept_path = str(dest)
        except Exception:
            kept_path = ""

    # --- analyse ---------------------------------------------------
    if hud is not None:
        hud.set_status("Analysing image…")
    question = ""
    # Optional question via input dialog is handled by HUD composer
    # for follow-ups; the first analysis always describes the picture.
    try:
        if vision is not None:
            vision.set_current(capture, label)
            model_id, _status = vision.resolve_model()
            if model_id:
                answer = vision.client.analyse(
                    capture.path, question=question or None, model=model_id
                )
                out = {
                    "status": "Analysis complete",
                    "text": answer,
                    "vision": True,
                    "model": model_id,
                    "label": label,
                    "kept_path": kept_path,
                }
            else:
                out = vision.describe_or_ocr(capture, label)
                out["status"] = (
                    "Vision model unavailable"
                    if not out.get("vision") else "Analysis complete"
                )
                out["kept_path"] = kept_path
        else:
            result = ocr.read_detailed(capture) if ocr else {"text": ""}
            text = " ".join(str(result.get("text") or "").split())[:2000]
            out = {
                "status": "Vision model unavailable",
                "text": (
                    "No vision model is loaded, so I read the visible "
                    "text with OCR only.\n\n" + text
                ) if text else
                "I captured the screen but found no readable text.",
                "vision": False,
                "model": "",
                "label": label,
                "kept_path": kept_path,
            }
    except Exception as error:
        _discard()
        if hud is not None:
            hud.set_status("Capture failed")
        return {
            "status": "Capture failed",
            "text": f"I could not analyse the picture. {error}",
            "cancelled": False,
            "failed": True,
            "kept_path": kept_path,
        }
    finally:
        # Keep the temp picture held in memory (vision service) so the
        # user can ask follow-up questions about the same screenshot.
        # It is deleted when: a new capture replaces it, the preview is
        # cancelled, the conversation resets, or JARVIS closes. The
        # file lives only in the system temp folder while held.
        pass

    if hud is not None:
        hud.set_status(str(out.get("status") or "Ready"))
    return out

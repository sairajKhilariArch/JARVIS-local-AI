"""
A vertical dotted line beside the left bar.

One small colored block is one real message in the open conversation.
A dotted colored link joins each block to the next block, top to
bottom, with a small arm that points to the chat. The colors follow
the role: you, JARVIS, a tool, or an error. Lots of color is used on
purpose, like the map markers in other AI apps. Hover a block to read
the message. Click a block to jump the chat to that place. The strip
does not make up activity: an empty conversation has no blocks.

Blocks keep one fixed size and one fixed gap. When the conversation is
longer than the strip, the strip clips to its content area and scrolls
with the chat scroll bar. The slim rail on the right edge is the drag
control for that same scroll position.
"""

import json

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget


class ConversationSpine(QWidget):
    """Vertical dotted line joining one block per message.

    The right edge also holds a slim scroll rail for the chat. The rail uses
    the chat's own QScrollBar, so dragging, clicking, the wheel and normal
    scrolling all move exactly the same scroll position. Blocks stay at a
    fixed size and a fixed pitch; when they do not fit, the column scrolls
    through the visible content area instead of compressing.
    """

    WIDTH = 26
    TRACK_INSET = 12.0
    MIN_THUMB_HEIGHT = 28.0
    THUMB_WIDTH = 7.0
    THUMB_MARGIN = 2.5
    BAR_ZONE = 10.0
    ICON_SIZE = 9.0
    ICON_PITCH = 24.0
    ICON_X = 8.0
    BASE_TIP = (
        "Conversation line. One colored block per message, joined "
        "top to bottom. Hover to read. Click to jump to that message. "
        "Drag the right edge to scroll, or use the mouse wheel."
    )
    SCROLL_TIP = "Drag to scroll the conversation. Click the track to jump."

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self.colors = dict(colors or {})
        self._messages = []
        self._hits = []
        self._hover = -1
        self._on_point_clicked = None
        self._active = -1
        self._bar = None
        self._scroll_value = 0
        self._scroll_maximum = 0
        self._scroll_page = 0
        self._thumb = QRectF()
        self._thumb_hover = False
        self._dragging = False
        self._drag_offset = 0.0
        self.setObjectName("conversationSpine")
        self.setFixedWidth(self.WIDTH)
        # Fill the available height of the parent row, but never force a
        # minimum height that would overflow a short parent.
        self.setMinimumHeight(0)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setToolTip(self.BASE_TIP)

    # ------------------------------------------------------------------

    def set_on_point_clicked(self, callback):
        """Set the action for a click on a block (message index)."""
        self._on_point_clicked = callback

    # -- scroll rail ---------------------------------------------------
    def set_scroll_bar(self, bar):
        """Use an existing QScrollBar as the rail's single source of truth."""

        if self._bar is bar:
            self._sync_scroll_state()
            return
        if self._bar is not None:
            for signal, slot in (
                (self._bar.valueChanged, self._sync_scroll_state),
                (self._bar.rangeChanged, self._sync_scroll_state),
            ):
                try:
                    signal.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
        self._bar = bar
        if bar is not None:
            bar.valueChanged.connect(self._sync_scroll_state)
            bar.rangeChanged.connect(self._sync_scroll_state)
        self._dragging = False
        self._thumb_hover = False
        self._sync_scroll_state()

    def scroll_bar(self):
        return self._bar

    def thumb_rect(self):
        return QRectF(self._thumb)

    def _sync_scroll_state(self, *_args):
        bar = self._bar
        if bar is None:
            self._scroll_value = 0
            self._scroll_maximum = 0
            self._scroll_page = 0
        else:
            try:
                self._scroll_value = int(bar.value())
                self._scroll_maximum = max(0, int(bar.maximum()))
                self._scroll_page = max(0, int(bar.pageStep()))
            except (RuntimeError, TypeError, ValueError):
                self._scroll_value = 0
                self._scroll_maximum = 0
                self._scroll_page = 0
        self._thumb = self._thumb_geometry()
        # The scroll value also moves the visible icon window, so repaint
        # even when the thumb rectangle stays the same.
        self.update()

    def _track_bounds(self, height=None):
        height = self.height() if height is None else height
        top = self.TRACK_INSET
        bottom = float(height) - self.TRACK_INSET
        if bottom <= top:
            return 0.0, 0.0
        return top, bottom - top

    def _thumb_geometry(self):
        if self._scroll_maximum <= 0:
            return QRectF()
        track_top, track_height = self._track_bounds()
        if track_height <= 0:
            return QRectF()
        total = self._scroll_maximum + self._scroll_page
        if self._scroll_page <= 0 or total <= 0:
            return QRectF()
        length = track_height * (self._scroll_page / float(total))
        length = max(self.MIN_THUMB_HEIGHT, length)
        # Never let the thumb become taller than its track (short window).
        length = min(track_height, length)
        travel = track_height - length
        ratio = 0.0 if travel <= 0 else self._scroll_value / float(
            self._scroll_maximum
        )
        ratio = max(0.0, min(1.0, ratio))
        x = float(self.width()) - self.THUMB_MARGIN - self.THUMB_WIDTH
        return QRectF(x, track_top + ratio * travel, self.THUMB_WIDTH, length)

    def _set_value(self, value):
        bar = self._bar
        if bar is None:
            return False
        try:
            bar.setValue(int(round(value)))
        except (RuntimeError, TypeError, ValueError):
            return False
        return True

    def _scroll_ratio(self):
        if self._scroll_maximum <= 0:
            return 0.0
        return max(
            0.0,
            min(1.0, self._scroll_value / float(self._scroll_maximum)),
        )

    def _content_height(self, count=None):
        count = len(self._messages) if count is None else count
        if count <= 0:
            return 0.0
        return count * self.ICON_PITCH

    def _bar_zone(self, pos):
        return (
            self._scroll_maximum > 0
            and not self._thumb.isEmpty()
            and pos.x() >= self.width() - self.BAR_ZONE
        )

    def _on_thumb(self, pos):
        if not self._bar_zone(pos):
            return False
        return self._thumb.adjusted(-2.0, -2.0, 2.0, 2.0).contains(pos)

    def _value_for_thumb_top(self, top):
        track_top, track_height = self._track_bounds()
        travel = track_height - self._thumb.height()
        if travel <= 0 or self._scroll_maximum <= 0:
            return 0
        ratio = (float(top) - track_top) / travel
        ratio = max(0.0, min(1.0, ratio))
        return ratio * self._scroll_maximum

    def _track_click(self, pos):
        if not self._bar_zone(pos):
            return False
        length = self._thumb.height()
        self._drag_offset = length / 2.0
        track_top, track_height = self._track_bounds()
        top = pos.y() - self._drag_offset
        top = max(track_top, min(track_top + track_height - length, top))
        self._set_value(self._value_for_thumb_top(top))
        return True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_scroll_state()

    def set_active(self, index):
        """Mark the block for the message now at the top of the chat."""
        try:
            index = int(index)
        except Exception:
            index = -1
        if index != self._active:
            self._active = index
            self.update()

    def active_index(self):
        return self._active

    # ------------------------------------------------------------------

    def set_colors(self, colors):
        self.colors = dict(colors or {})
        self.update()

    def set_messages(self, messages):
        self._messages = [
            message for message in (messages or []) if isinstance(message, dict)
        ]
        self._hover = -1
        self.update()

    def messages(self):
        return list(self._messages)

    def message_count(self):
        return len(self._messages)

    def dot_colors(self):
        return [self._color_for(message).name() for message in self._messages]

    def segment_colors(self):
        """One blended color per link between two blocks."""
        colors = [self._color_for(message) for message in self._messages]
        return [
            self._blend(colors[i], colors[i + 1]).name()
            for i in range(len(colors) - 1)
        ]

    @staticmethod
    def _blend(first, second):
        return QColor(
            (first.red() + second.red()) // 2,
            (first.green() + second.green()) // 2,
            (first.blue() + second.blue()) // 2,
        )

    def _centers(self, count=None, height=None):
        """Fixed-pitch y centers for every message, in virtual content space.

        Icons do not stretch or shrink. When all icons fit, the column is
        centered in the content area. When they do not fit, the column is
        clipped and moved by the chat scroll ratio, so the top and bottom of
        the content are both reachable.
        """

        count = len(self._messages) if count is None else count
        height = self.height() if height is None else height
        if count <= 0 or height <= 0:
            return []
        top, viewport_height = self._track_bounds(height)
        if viewport_height <= 0:
            return []
        content_height = self._content_height(count)
        if content_height <= viewport_height:
            start = top + (viewport_height - content_height) / 2.0
        else:
            overflow = content_height - viewport_height
            start = top - self._scroll_ratio() * overflow
        return [
            start + (index + 0.5) * self.ICON_PITCH
            for index in range(count)
        ]

    def connection_points(self):
        """(index, x, y, color) for each block, top to bottom."""
        return [
            (index, self.ICON_X, center_y, self._color_for(message).name())
            for index, (center_y, message) in enumerate(
                zip(self._centers(), self._messages)
            )
        ]

    def sizeHint(self):
        return QSize(self.WIDTH, 240)

    # ------------------------------------------------------------------

    def _color_for(self, message):
        role = str(message.get("role", ""))
        text = str(message.get("text", ""))

        if role == "tool":
            status = ""
            try:
                data = json.loads(text)
            except (TypeError, ValueError):
                data = None
            if isinstance(data, dict):
                status = str(data.get("status", "")).lower()
            if status in ("error", "failed", "denied", "blocked"):
                return QColor(self.colors.get("error", "#EF4444"))
            if status in ("pending", "waiting", "approval", "ask"):
                return QColor(self.colors.get("warning", "#F59E0B"))
            if status in ("ok", "done", "success", "completed"):
                return QColor(self.colors.get("success", "#22C55E"))
            return QColor(self.colors.get("info", "#3B82F6"))

        if role == "user":
            return QColor(self.colors.get("accent", "#EAB308"))
        if role == "assistant":
            return QColor(self.colors.get("ai", "#A78BFA"))
        if role in ("error", "danger"):
            return QColor(self.colors.get("error", "#EF4444"))
        return QColor(self.colors.get("muted", "#94A3B8"))

    def _preview(self, message):
        role = str(message.get("role", ""))
        source = str(message.get("source", "text") or "text")
        text = str(message.get("text", ""))

        if role == "tool":
            try:
                data = json.loads(text)
            except (TypeError, ValueError):
                data = None
            if isinstance(data, dict):
                text = "{}: {}".format(
                    data.get("tool", "tool"), data.get("message", "")
                )

        names = {
            "user": "You",
            "assistant": "JARVIS",
            "tool": "Tool",
            "error": "Error",
            "system": "System",
        }
        name = names.get(role, role.title() or "Message")
        if role == "user" and source not in ("text", ""):
            name += " · " + source
        text = " ".join(text.split())
        if len(text) > 84:
            text = text[:81] + "…"
        return name + ("\n" + text if text else "")

    # ------------------------------------------------------------------

    def paintEvent(self, _event):
        width = self.width()
        height = self.height()
        if width <= 0 or height <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)

        # Scroll rail: a slim track and thumb on the right edge. It is drawn
        # first so it stays readable beside the icon column.
        if not self._thumb.isEmpty():
            track_top, track_height = self._track_bounds()
            rail = QRectF(
                self._thumb.x(), track_top, self._thumb.width(), track_height
            )
            rail_color = QColor(self.colors.get("border", "#334155"))
            rail_color.setAlpha(70 if self._thumb_hover or self._dragging else 38)
            painter.setBrush(rail_color)
            painter.drawRoundedRect(rail, 3.5, 3.5)

            thumb_color = QColor(
                self.colors.get(
                    "accent_dim" if self._thumb_hover or self._dragging else "border",
                    self.colors.get("accent", "#EAB308"),
                )
            )
            thumb_color.setAlpha(
                235 if self._dragging else 205 if self._thumb_hover else 150
            )
            painter.setBrush(thumb_color)
            outline = QColor(self.colors.get("text", "#F8FAFC"))
            outline.setAlpha(120 if self._dragging else 0)
            painter.setPen(QPen(outline, 1.0) if self._dragging else Qt.NoPen)
            painter.drawRoundedRect(self._thumb, 3.5, 3.5)
            painter.setPen(Qt.NoPen)

        viewport_top, viewport_height = self._track_bounds()
        self._hits = []
        if viewport_height <= 0:
            painter.end()
            return
        viewport_bottom = viewport_top + viewport_height

        middle = self.ICON_X
        count = len(self._messages)
        colors = [self._color_for(message) for message in self._messages]

        # Keep every painted mark inside the available vertical content
        # area. Nothing can spill over the header, input or parent edge.
        painter.save()
        painter.setClipRect(
            QRectF(0.0, viewport_top, float(width), viewport_height)
        )

        # Faint dotted guide when the conversation is empty.
        if not count:
            guide = QColor(self.colors.get("muted", "#94A3B8"))
            guide.setAlpha(65)
            painter.setBrush(guide)
            y = viewport_top + 0.8
            while y <= viewport_bottom - 0.8:
                painter.drawEllipse(QRectF(middle - 0.8, y, 1.6, 1.6))
                y += 6.0
            painter.restore()
            painter.end()
            return

        centers = self._centers(count, height)

        # Lots of color: a soft halo behind the full line colour.
        if count > 1:
            halo = QColor(self.colors.get("info", "#3B82F6"))
            halo.setAlpha(38)
            painter.setBrush(halo)
            halo_top = max(viewport_top, centers[0] - 4.5)
            halo_bottom = min(viewport_bottom, centers[-1] + 4.5)
            if halo_bottom > halo_top:
                painter.drawRoundedRect(
                    QRectF(middle - 4.5, halo_top, 9.0, halo_bottom - halo_top),
                    4.5,
                    4.5,
                )

        # Join each block to the next block with a dotted colored link.
        # The link color blends the two blocks it joins. The dot pitch and
        # thickness are fixed, so every link looks the same at any height.
        painter.setPen(Qt.NoPen)
        for index in range(count - 1):
            next_center = centers[index + 1]
            if next_center < viewport_top - 8.0:
                continue
            if centers[index] > viewport_bottom + 8.0:
                break
            link = self._blend(colors[index], colors[index + 1])
            link.setAlpha(245)
            painter.setBrush(link)
            y = centers[index] + self.ICON_SIZE / 2.0 + 2.0
            stop = next_center - self.ICON_SIZE / 2.0 - 2.0
            while y <= stop + 0.01:
                painter.drawRoundedRect(
                    QRectF(middle - 1.1, y, 2.2, 2.8), 1.1, 1.1
                )
                y += 4.4

        size = self.ICON_SIZE
        half = size / 2.0
        rail_left = float(width) - self.THUMB_MARGIN - self.THUMB_WIDTH
        arm_right = max(middle + half, rail_left - 1.0)

        for index, message in enumerate(self._messages):
            center_y = centers[index]
            if center_y < viewport_top - 10.0:
                continue
            if center_y > viewport_bottom + 10.0:
                break
            # Draw only whole icons. A partially visible icon is left out
            # instead of showing a clipped block at the content edge.
            visible = (
                center_y - half - 4.0 >= viewport_top - 0.01
                and center_y + half + 4.0 <= viewport_bottom + 0.01
            )
            if not visible:
                continue
            row = QRectF(middle - half, center_y - half, size, size)
            color = colors[index]

            # Small arm that points from the block toward the chat.
            arm = QColor(color)
            arm.setAlpha(200 if index in (self._hover, self._active) else 130)
            painter.setBrush(arm)
            painter.setPen(Qt.NoPen)
            arm_start = middle + half - 1.0
            arm_line_end = max(arm_start, arm_right - 2.6)
            painter.drawRoundedRect(
                QRectF(arm_start, center_y - 1.0, arm_line_end - arm_start, 2.0),
                1.0,
                1.0,
            )
            painter.drawPolygon(
                [
                    QPointF(arm_right - 3.0, center_y - 2.1),
                    QPointF(arm_right, center_y),
                    QPointF(arm_right - 3.0, center_y + 2.1),
                ]
            )

            # Halo: fixed size, always inside its own slot.
            halo = QColor(color)
            halo.setAlpha(70)
            painter.setBrush(halo)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(row.adjusted(-2.0, -2.0, 2.0, 2.0), 2.8, 2.8)

            if index == self._hover:
                ring = QColor(self.colors.get("text", "#F8FAFC"))
                ring.setAlpha(230)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(ring, 1.2))
                painter.drawRoundedRect(row.adjusted(-2.0, -2.0, 2.0, 2.0), 3.0, 3.0)
                painter.setPen(Qt.NoPen)

            if index == self._active:
                # White ring: the message now shown at the top of the chat.
                ring = QColor(self.colors.get("text", "#F8FAFC"))
                ring.setAlpha(255)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(ring, 1.6))
                painter.drawRoundedRect(row.adjusted(-2.5, -2.5, 2.5, 2.5), 3.6, 3.6)
                painter.setPen(Qt.NoPen)

            painter.setBrush(color)
            painter.drawRoundedRect(row, 2.6, 2.6)

            if index == count - 1:
                newest = QColor(self.colors.get("text", "#F8FAFC"))
                newest.setAlpha(170)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(newest, 1.2))
                painter.drawRoundedRect(row.adjusted(-2.0, -2.0, 2.0, 2.0), 3.0, 3.0)
                painter.setPen(Qt.NoPen)

            self._hits.append((center_y, size, index, message))

        painter.restore()
        painter.end()

    # ------------------------------------------------------------------

    def _nearest(self, y):
        best = None
        for center_y, size, index, _message in self._hits:
            distance = abs(y - center_y)
            if distance <= max(5.0, size / 2.0 + 3.0):
                if best is None or distance < best[0]:
                    best = (distance, index)
        return best[1] if best is not None else -1

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position()
            if self._on_thumb(pos):
                self._dragging = True
                self._drag_offset = pos.y() - self._thumb.top()
                self.setCursor(Qt.ClosedHandCursor)
                self.setToolTip(self.SCROLL_TIP)
                self.update()
                event.accept()
                return
            if self._bar_zone(pos):
                self._track_click(pos)
                self._dragging = True
                self.setCursor(Qt.ClosedHandCursor)
                self.setToolTip(self.SCROLL_TIP)
                self.update()
                event.accept()
                return
            index = self._nearest(pos.y())
            if index >= 0 and self._on_point_clicked is not None:
                self._on_point_clicked(index)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._dragging:
            track_top, track_height = self._track_bounds()
            top = pos.y() - self._drag_offset
            top = max(
                track_top,
                min(track_top + track_height - self._thumb.height(), top),
            )
            self._set_value(self._value_for_thumb_top(top))
            event.accept()
            return

        if self._bar_zone(pos):
            over = self._on_thumb(pos)
            if self._hover != -1 or over != self._thumb_hover:
                self._hover = -1
                self._thumb_hover = over
                self.setToolTip(self.SCROLL_TIP if over else self.BASE_TIP)
                self.setCursor(Qt.OpenHandCursor if over else Qt.ArrowCursor)
                self.update()
            event.accept()
            return

        if self._thumb_hover:
            self._thumb_hover = False
            self.setCursor(Qt.ArrowCursor)
            self.update()
        index = self._nearest(pos.y())
        if index != self._hover:
            self._hover = index
            if index >= 0:
                self.setToolTip(self._preview(self._messages[index]))
            else:
                self.setToolTip(self.BASE_TIP)
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._thumb_hover = self._on_thumb(event.position())
            self.setCursor(
                Qt.OpenHandCursor if self._thumb_hover else Qt.ArrowCursor
            )
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        bar = self._bar
        if bar is None or self._scroll_maximum <= 0:
            # Never let a wheel over the strip scroll an unrelated panel.
            event.accept()
            return
        pixel = event.pixelDelta().y()
        if pixel:
            amount = pixel
        else:
            steps = event.angleDelta().y() / 120.0
            if not steps:
                steps = event.angleDelta().x() / 120.0
            if not steps:
                event.accept()
                return
            amount = steps * max(1, bar.singleStep()) * 3
        self._set_value(bar.value() - amount)
        event.accept()

    def leaveEvent(self, event):
        changed = False
        if self._hover != -1:
            self._hover = -1
            changed = True
        if self._thumb_hover and not self._dragging:
            self._thumb_hover = False
            changed = True
        if changed:
            if not self._dragging:
                self.setCursor(Qt.ArrowCursor)
            self.setToolTip(self.BASE_TIP)
            self.update()
        super().leaveEvent(event)

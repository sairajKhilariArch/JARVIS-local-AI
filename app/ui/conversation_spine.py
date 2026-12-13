"""
A vertical dotted line beside the left bar.

One small colored block is one real message in the open conversation.
A dotted colored link joins each block to the next block, top to
bottom, with a small arm that points to the chat. The colors follow
the role: you, JARVIS, a tool, or an error. Lots of color is used on
purpose, like the map markers in other AI apps. Hover a block to read
the message. Click a block to jump the chat to that place. The strip
does not make up activity: an empty conversation has no blocks.
"""

import json

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtGui import QPen
from PySide6.QtWidgets import QWidget


class ConversationSpine(QWidget):
    """Vertical dotted line joining one block per message."""

    WIDTH = 26
    BASE_TIP = (
        "Conversation line. One colored block per message, joined "
        "top to bottom. Hover to read. Click to jump to that message."
    )

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self.colors = dict(colors or {})
        self._messages = []
        self._hits = []
        self._hover = -1
        self._on_point_clicked = None
        self._active = -1
        self.setObjectName("conversationSpine")
        self.setFixedWidth(self.WIDTH)
        self.setMinimumHeight(80)
        self.setMouseTracking(True)
        self.setToolTip(self.BASE_TIP)

    # ------------------------------------------------------------------

    def set_on_point_clicked(self, callback):
        """Set the action for a click on a block (message index)."""
        self._on_point_clicked = callback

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
        count = len(self._messages) if count is None else count
        height = self.height() if height is None else height
        if count <= 0 or height <= 0:
            return []
        top = 12.0
        bottom = max(top, height - 12.0)
        if count == 1:
            return [(top + bottom) / 2.0]
        step = (bottom - top) / (count - 1)
        return [top + step * index for index in range(count)]

    def connection_points(self):
        """(index, x, y, color) for each block, top to bottom."""
        middle = self.width() / 2.0
        return [
            (index, middle, center_y, self._color_for(message).name())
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

        middle = width / 2.0
        right = float(width) - 1.0
        count = len(self._messages)
        centers = self._centers(count, height)
        colors = [self._color_for(message) for message in self._messages]
        self._hits = []

        top = centers[0] if centers else 12.0
        bottom = centers[-1] if centers else max(top, height - 12.0)

        # Faint dotted guide when the conversation is empty.
        if not count:
            guide = QColor(self.colors.get("muted", "#94A3B8"))
            guide.setAlpha(65)
            painter.setBrush(guide)
            y = top
            while y <= bottom:
                painter.drawEllipse(QRectF(middle - 0.8, y, 1.6, 1.6))
                y += 6.0
            painter.end()
            return

        # Lots of color: a soft halo of the full line colour.
        if count > 1:
            halo = QColor(self.colors.get("info", "#3B82F6"))
            halo.setAlpha(38)
            painter.setBrush(halo)
            painter.drawRoundedRect(
                QRectF(middle - 4.5, top - 4.5, 9, bottom - top + 9), 4.5, 4.5
            )

        # Join each block to the next block with a dotted colored link.
        # The link color blends the two blocks it joins.
        painter.setPen(Qt.NoPen)
        for index in range(count - 1):
            link = self._blend(colors[index], colors[index + 1])
            link.setAlpha(245)
            painter.setBrush(link)
            start = centers[index]
            end = centers[index + 1]
            # Clear dots, with a gap between them. These dots are the
            # "......" line the user asked for.
            y = start + 6.0
            while y < end - 5.0:
                dot = 2.6
                painter.drawRoundedRect(
                    QRectF(middle - dot / 2, y, dot, dot + 2.0), 1.3, 1.3
                )
                y += 6.4

        if count == 1:
            step = 0.0
        else:
            step = centers[1] - centers[0]
        # Blocks stay easy to see, even in a long conversation.
        size = 9.0 if count == 1 else max(4.0, min(9.0, step * 0.62))
        size = min(size, width - 8.0)

        for index, message in enumerate(self._messages):
            center_y = centers[index]
            half = size / 2.0
            row = QRectF(middle - half, center_y - half, size, size)
            color = colors[index]

            # Small arm that points from the block to the chat. This
            # arm is the "..>>>>>>" link to the message itself.
            arm = QColor(color)
            arm.setAlpha(200 if index in (self._hover, self._active) else 130)
            painter.setBrush(arm)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(
                QRectF(middle + half - 1.0, center_y - 1.1, right - middle - half + 1.0, 2.2),
                1.1,
                1.1,
            )
            # Arrow head at the chat side, so the link reads as >>>>.
            painter.setBrush(arm)
            painter.drawPolygon(
                [
                    QPointF(right - 4.0, center_y - 2.6),
                    QPointF(right, center_y),
                    QPointF(right - 4.0, center_y + 2.6),
                ]
            )

            if index == self._hover:
                ring = QColor(self.colors.get("text", "#F8FAFC"))
                ring.setAlpha(230)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(ring, 1.4))
                painter.drawRoundedRect(row.adjusted(-2.5, -2.5, 2.5, 2.5), 3, 3)
                painter.setPen(Qt.NoPen)

            if index == self._active:
                # White ring: the message now shown at the top of the chat.
                ring = QColor(self.colors.get("text", "#F8FAFC"))
                ring.setAlpha(255)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(ring, 1.8))
                painter.drawRoundedRect(row.adjusted(-3.5, -3.5, 3.5, 3.5), 4, 4)
                painter.setPen(Qt.NoPen)
            if size >= 4.0:
                halo = QColor(color)
                halo.setAlpha(85)
                painter.setBrush(halo)
                painter.drawRoundedRect(row.adjusted(-2.5, -2.5, 2.5, 2.5), 3, 3)

            painter.setBrush(color)
            painter.drawRoundedRect(row, max(1.0, size / 3.0), max(1.0, size / 3.0))

            if index == count - 1:
                newest = QColor(self.colors.get("text", "#F8FAFC"))
                newest.setAlpha(170)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(newest, 1.2))
                painter.drawRoundedRect(row.adjusted(-3, -3, 3, 3), 3.5, 3.5)
                painter.setPen(Qt.NoPen)

            self._hits.append((center_y, size, index, message))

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
        index = self._nearest(event.position().y())
        if index >= 0 and self._on_point_clicked is not None:
            self._on_point_clicked(index)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        index = self._nearest(event.position().y())
        if index != self._hover:
            self._hover = index
            if index >= 0:
                self.setToolTip(self._preview(self._messages[index]))
            else:
                self.setToolTip(self.BASE_TIP)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover != -1:
            self._hover = -1
            self.setToolTip(self.BASE_TIP)
            self.update()
        super().leaveEvent(event)

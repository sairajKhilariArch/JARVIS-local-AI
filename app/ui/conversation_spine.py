"""
A thin conversation map that sits next to the left bar.

Each small colored block is one real message in the open conversation.
The colors follow the role: you, JARVIS, a tool, or an error. The strip
does not make up activity: an empty conversation has no blocks.
"""

import json

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget


class ConversationSpine(QWidget):
    """Vertical dotted display of the open conversation."""

    WIDTH = 22
    BASE_TIP = "Conversation trace. One colored block per message."

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self.colors = dict(colors or {})
        self._messages = []
        self._hits = []
        self._hover = -1
        self.setObjectName("conversationSpine")
        self.setFixedWidth(self.WIDTH)
        self.setMinimumHeight(80)
        self.setMouseTracking(True)
        self.setToolTip(self.BASE_TIP)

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
        top = 10.0
        bottom = max(top, height - 10.0)

        guide = QColor(self.colors.get("muted", "#94A3B8"))
        guide.setAlpha(65)
        painter.setBrush(guide)
        y = top
        while y <= bottom:
            painter.drawEllipse(QRectF(middle - 0.8, y, 1.6, 1.6))
            y += 6.0

        count = len(self._messages)
        self._hits = []

        if not count:
            painter.end()
            return

        step = (bottom - top) / (count - 1) if count > 1 else 0.0
        size = 7.0 if count == 1 else max(1.6, min(7.0, step * 0.72))
        size = min(size, width - 6.0)

        for index, message in enumerate(self._messages):
            center_y = top + step * index
            half = size / 2.0
            row = QRectF(middle - half, center_y - half, size, size)
            color = self._color_for(message)

            if index == self._hover:
                ring = QColor(self.colors.get("text", "#F8FAFC"))
                ring.setAlpha(210)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(ring)
                painter.drawRoundedRect(row.adjusted(-2, -2, 2, 2), 3, 3)
                painter.setPen(Qt.NoPen)

            if size >= 3.0:
                halo = QColor(color)
                halo.setAlpha(55)
                painter.setBrush(halo)
                painter.drawRoundedRect(row.adjusted(-2, -2, 2, 2), 3, 3)

            painter.setBrush(color)
            painter.drawRoundedRect(row, max(1.0, size / 3.0), max(1.0, size / 3.0))

            if index == count - 1:
                newest = QColor(self.colors.get("text", "#F8FAFC"))
                newest.setAlpha(150)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(newest)
                painter.drawRoundedRect(row.adjusted(-2.5, -2.5, 2.5, 2.5), 3, 3)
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

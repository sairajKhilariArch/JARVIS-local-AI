"""
JARVIS text mode: a small PySide6 window for typed conversation.

Run it with:

    python -m app.text_ui

The window uses the same `TextChat` assistant as the voice pipeline. It only
adds a view: typed messages, shown replies, a loading line and a new
conversation button. No assistant logic lives here.
"""

import queue
import threading

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.bounded_queue import DropOldQueue
from app.crash_log import heartbeat, install as install_crash_log
from app.text_chat import ASSISTANT, ERROR, TextChat


TITLE = "JARVIS - Text Mode"
GREETING = (
    "Text mode is ready. Type a message and press Enter.\n"
    "English, Hindi and Marathi are supported.\n"
    "Voice mode stays separate: python -m app.voice_assistant"
)


class TextUI(QMainWindow):
    """The text window. All answers come from one TextChat."""

    def __init__(self, chat=None):
        super().__init__()

        self.chat = chat if chat is not None else TextChat()
        self.results = DropOldQueue(maxsize=20)
        self.busy = False

        self.setWindowTitle(TITLE)
        self.resize(760, 580)
        self.setMinimumSize(480, 360)
        self._build()
        self._show_system(GREETING)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(100)
        self._poll_timer.timeout.connect(self._poll)
        self._poll_timer.start()

    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header = QFrame()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel("JARVIS")
        title.setFont(QFont("Segoe UI", 18, QFont.Weight.Bold))
        header_layout.addWidget(title, 1)
        self.new_button = QPushButton("New conversation")
        self.new_button.clicked.connect(self.new_conversation)
        header_layout.addWidget(self.new_button)
        layout.addWidget(header)

        self.chat_box = QTextEdit()
        self.chat_box.setReadOnly(True)
        self.chat_box.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.chat_box.setFont(QFont("Segoe UI", 10))
        layout.addWidget(self.chat_box, 1)

        footer = QFrame()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(8)

        self.entry = QPlainTextEdit()
        self.entry.setPlaceholderText("Type a message…")
        self.entry.setMinimumHeight(46)
        self.entry.setFont(QFont("Segoe UI", 10))
        self.entry.installEventFilter(self)
        footer_layout.addWidget(self.entry, 1)

        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.send)
        footer_layout.addWidget(self.send_button)
        layout.addWidget(footer)

        self.status = QLabel("Ready.")
        self.status.setStyleSheet("color: #5f6b7a;")
        layout.addWidget(self.status)

        self.entry.setFocus()

    def eventFilter(self, _obj, event):
        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Return
            and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        ):
            self.send()
            return True
        return super().eventFilter(_obj, event)

    def _append_plain(self, text):
        self.chat_box.moveCursor(QTextCursor.MoveOperation.End)
        self.chat_box.insertPlainText(str(text).rstrip() + "\n\n")
        self.chat_box.ensureCursorVisible()

    def _write(self, name, text, role=None):
        if self.chat_box.toPlainText():
            self._append_plain("")
        self._append_plain(f"{name}\n{text}")

    def _show_system(self, text):
        self._append_plain(str(text))

    def send(self, event=None):
        if self.busy:
            return

        text = self.entry.toPlainText().strip()
        if not text:
            return

        self.entry.clear()
        self._write("You", text, "user")
        self._set_busy(True)

        threading.Thread(
            target=self._ask, args=(text,), daemon=True
        ).start()

    def _ask(self, text):
        try:
            self.chat.send(text)
            message = self.chat.messages[-1]
            self.results.put((message.role, message.text))
        except Exception as error:
            self.results.put(("error", f"I could not answer that. {error}"))

    def _poll(self):
        heartbeat()
        try:
            role, text = self.results.get_nowait()
        except queue.Empty:
            return

        if role == ERROR:
            self._write("JARVIS (error)", text, "error")
        else:
            self._write("JARVIS", text, "assistant")

        self._set_busy(False)

    def _set_busy(self, busy):
        self.busy = busy
        enabled = not busy

        self.entry.setEnabled(enabled)
        self.send_button.setEnabled(enabled)
        self.new_button.setEnabled(enabled)
        self.status.setText(
            "JARVIS is thinking..." if busy else "Ready."
        )

        if not busy:
            self.entry.setFocus()

    def new_conversation(self, event=None):
        if self.busy:
            return

        self.chat.reset()
        self.chat_box.clear()
        self._show_system("New conversation started.\n")
        self.status.setText("Ready.")
        self.entry.setFocus()


def main():
    install_crash_log()
    application = QApplication.instance() or QApplication([])
    application.setApplicationName("JARVIS Text Mode")
    window = TextUI()
    try:
        return application.exec()
    finally:
        window.close()


if __name__ == "__main__":
    raise SystemExit(main())

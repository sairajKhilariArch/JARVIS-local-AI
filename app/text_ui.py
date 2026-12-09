"""
JARVIS text mode: a small window for typed conversation.

Run it with:

    python -m app.text_ui

The window uses the same `JARVIS` assistant as the voice pipeline. It only
adds a view: typed messages, shown replies, a loading line and a new
conversation button. No assistant logic lives here.
"""

import queue
import threading
import tkinter as tk
from tkinter import font as tkfont

from app.text_chat import ASSISTANT, ERROR, TextChat
from config.settings import Settings


TITLE = "JARVIS - Text Mode"

GREETING = (
    "Text mode is ready. Type a message and press Enter.\n"
    "English, Hindi and Marathi are supported.\n"
    "Voice mode stays separate: python -m app.voice_assistant"
)

BACKGROUND = "#f5f6f8"
CHAT_BACKGROUND = "#ffffff"
USER_COLOUR = "#0b5394"
ASSISTANT_COLOUR = "#1f2d3d"
ERROR_COLOUR = "#a4001b"
SYSTEM_COLOUR = "#5f6b7a"


class TextUI:
    """The text window. All answers come from one TextChat."""

    def __init__(self, root, chat=None):

        self.root = root
        self.chat = chat if chat is not None else TextChat()
        self.results = queue.Queue()
        self.busy = False

        self._build()
        self._show_system(GREETING)
        self.root.after(100, self._poll)

    # ------------------------------------------------------------------
    # layout
    # ------------------------------------------------------------------

    def _build(self):

        self.root.title(TITLE)
        self.root.geometry("720x560")
        self.root.minsize(420, 340)
        self.root.configure(background=BACKGROUND)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        base = tkfont.nametofont("TkDefaultFont")
        self.body_font = base.copy()
        self.body_font.configure(size=max(10, base.cget("size")))
        self.name_font = base.copy()
        self.name_font.configure(size=max(10, base.cget("size")), weight="bold")
        self.title_font = base.copy()
        self.title_font.configure(size=max(14, base.cget("size") + 6), weight="bold")

        header = tk.Frame(self.root, background=BACKGROUND, padx=14, pady=10)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)

        tk.Label(
            header,
            text="JARVIS",
            font=self.title_font,
            background=BACKGROUND,
            foreground=ASSISTANT_COLOUR,
        ).grid(row=0, column=0, sticky="w")

        self.new_button = tk.Button(
            header,
            text="New conversation",
            command=self.new_conversation,
            padx=10,
        )
        self.new_button.grid(row=0, column=1, sticky="e")

        chat_frame = tk.Frame(self.root, background=BACKGROUND, padx=14)
        chat_frame.grid(row=1, column=0, sticky="nsew")
        chat_frame.columnconfigure(0, weight=1)
        chat_frame.rowconfigure(0, weight=1)

        self.chat_box = tk.Text(
            chat_frame,
            wrap="word",
            font=self.body_font,
            background=CHAT_BACKGROUND,
            foreground=ASSISTANT_COLOUR,
            relief="solid",
            borderwidth=1,
            padx=12,
            pady=10,
            state="disabled",
            cursor="arrow",
        )
        self.chat_box.grid(row=0, column=0, sticky="nsew")

        scrollbar = tk.Scrollbar(
            chat_frame, command=self.chat_box.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.chat_box.configure(yscrollcommand=scrollbar.set)

        self.chat_box.tag_configure(
            "user_name", font=self.name_font, foreground=USER_COLOUR
        )
        self.chat_box.tag_configure(
            "user_text", font=self.body_font, foreground=USER_COLOUR,
            lmargin1=4, lmargin2=4,
        )
        self.chat_box.tag_configure(
            "assistant_name", font=self.name_font, foreground=ASSISTANT_COLOUR
        )
        self.chat_box.tag_configure(
            "assistant_text", font=self.body_font,
            foreground=ASSISTANT_COLOUR,
        )
        self.chat_box.tag_configure(
            "error_name", font=self.name_font, foreground=ERROR_COLOUR
        )
        self.chat_box.tag_configure(
            "error_text", font=self.body_font, foreground=ERROR_COLOUR
        )
        self.chat_box.tag_configure(
            "system_text", font=self.body_font, foreground=SYSTEM_COLOUR
        )

        footer = tk.Frame(self.root, background=BACKGROUND, padx=14, pady=10)
        footer.grid(row=2, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)

        self.entry = tk.Entry(
            footer,
            font=self.body_font,
            relief="solid",
            borderwidth=1,
        )
        self.entry.grid(row=0, column=0, sticky="ew", ipady=6)
        self.entry.bind("<Return>", self.send)
        self.entry.focus_set()

        self.send_button = tk.Button(
            footer,
            text="Send",
            command=self.send,
            padx=16,
        )
        self.send_button.grid(row=0, column=1, padx=(8, 0))

        self.status = tk.Label(
            footer,
            text="Ready.",
            anchor="w",
            background=BACKGROUND,
            foreground=SYSTEM_COLOUR,
            font=self.body_font,
        )
        self.status.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))

        self.root.bind("<Control-n>", self.new_conversation)
        self.root.bind("<Control-l>", self.new_conversation)

    # ------------------------------------------------------------------
    # messages
    # ------------------------------------------------------------------

    def _write(self, name, text, role):
        """Add one message block and scroll to it."""

        self.chat_box.configure(state="normal")

        if self.chat_box.index("end-1c") != "1.0":
            self.chat_box.insert("end", "\n")

        self.chat_box.insert("end", name + "\n", role + "_name")
        self.chat_box.insert("end", text.rstrip() + "\n", role + "_text")

        self.chat_box.configure(state="disabled")
        self.chat_box.see("end")

    def _show_system(self, text):
        self.chat_box.configure(state="normal")
        self.chat_box.insert("end", text.rstrip() + "\n", "system_text")
        self.chat_box.configure(state="disabled")
        self.chat_box.see("end")

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------

    def send(self, event=None):
        """Send the typed text. Enter in the field calls this too."""

        if self.busy:
            return "break"

        text = self.entry.get().strip()

        if not text:
            return "break"

        self.entry.delete(0, "end")
        self._write("You", text, "user")
        self._set_busy(True)

        worker = threading.Thread(
            target=self._ask, args=(text,), daemon=True
        )
        worker.start()

        return "break"

    def _ask(self, text):
        """Runs on a worker thread, because a model answer can be slow."""

        try:
            self.chat.send(text)
        except Exception as error:
            self.results.put(
                ("error", f"I could not answer that. {error}")
            )
            return

        message = self.chat.messages[-1]
        self.results.put((message.role, message.text))

    def _poll(self):
        """Read worker results on the window thread."""

        try:
            role, text = self.results.get_nowait()
        except queue.Empty:
            self.root.after(100, self._poll)
            return

        self._write(
            "JARVIS" if role == ASSISTANT else "JARVIS (error)",
            text,
            role if role in (ASSISTANT, ERROR) else ASSISTANT,
        )
        self._set_busy(False)
        self.root.after(100, self._poll)

    def _set_busy(self, busy):

        self.busy = busy
        state = "disabled" if busy else "normal"

        self.entry.configure(state=state)
        self.send_button.configure(state=state)
        self.new_button.configure(state=state)
        self.status.configure(
            text="JARVIS is thinking..." if busy else "Ready."
        )

        if not busy:
            self.entry.focus_set()

    def new_conversation(self, event=None):
        """Clear the screen and start a fresh conversation."""

        if self.busy:
            return "break"

        self.chat.reset()
        self.chat_box.configure(state="normal")
        self.chat_box.delete("1.0", "end")
        self.chat_box.configure(state="disabled")
        self._show_system("New conversation started.\n")
        self.status.configure(text="Ready.")
        self.entry.focus_set()

        return "break"


def main():
    try:
        root = tk.Tk()
    except tk.TclError as error:
        print(f"I cannot open the text window: {error}")
        print("Use the voice assistant instead: python -m app.voice_assistant")
        return 1

    TextUI(root)

    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

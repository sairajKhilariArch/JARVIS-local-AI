"""
The JARVIS desktop window.

One assistant, one conversation, one voice pipeline. Text messages and
microphone messages both go through DesktopService.send, so the same JARVIS
brain and the same history are used. Tool cards are written only from the
real executor audit records.
"""

import json
import queue
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from app.ui import theme
from app.ui.prefs import Preferences
from app.ui.render import MarkdownRenderer
from app.ui.services import (
    DesktopService,
    VoiceService,
    WakeWordListener,
    microphone_name,
    probe_lmstudio,
    tool_label,
)
from config.settings import Settings


APP_TITLE = "JARVIS"
PLACEHOLDER = "Message JARVIS..."


class JarvisWindow:

    def __init__(
        self,
        root,
        service=None,
        voice=None,
        wake=None,
        prefs=None,
    ):

        self.root = root
        self.prefs = prefs if prefs is not None else Preferences()
        self.colors = theme.palette(self.prefs.get("theme"))
        self.fonts = theme.fonts(root)

        self.events = queue.Queue()
        self.service = (
            service if service is not None
            else DesktopService(events=self.events)
        )
        self.voice = (
            voice if voice is not None
            else VoiceService(events=self.events)
        )
        self.wake = (
            wake if wake is not None
            else WakeWordListener(
                events=self.events, can_listen=self._can_listen
            )
        )

        self.busy = False
        self.tool_mark = 0
        self.status_busy = False
        self.activity = "Ready"
        self._closed = False
        self._mic_pulse = False
        self._think_step = 0
        self._status = {}

        self._buttons = []

        self.root.title(APP_TITLE)
        self.root.geometry("1380x860")
        self.root.minsize(1000, 700)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self._build()
        self._render_conversation()
        self._refresh_history()

        if self.prefs.get("wake_word"):
            self._start_wake()

        self.root.after(80, self._poll)
        self.root.after(400, self._refresh_status)

    # ------------------------------------------------------------------
    # layout
    # ------------------------------------------------------------------

    def _build(self):
        colors = self.colors
        fonts = self.fonts

        theme.apply_ttk_style(self.root, colors)

        self.root.configure(background=colors["background"])
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)

        self.sidebar = tk.Frame(
            self.root, background=colors["sidebar"], width=232
        )
        self.sidebar.grid(row=0, column=0, sticky="ns")
        self.sidebar.grid_propagate(False)

        self.center = tk.Frame(self.root, background=colors["background"])
        self.center.grid(row=0, column=1, sticky="nsew")
        self.center.columnconfigure(0, weight=1)
        self.center.rowconfigure(1, weight=1)

        self.right = tk.Frame(
            self.root, background=colors["panel"], width=252
        )
        self.right.grid(row=0, column=2, sticky="ns")
        self.right.grid_propagate(False)

        self._build_sidebar()
        self._build_center()
        self._build_right()

        if not self.prefs.get("sidebar", True):
            self.sidebar.grid_remove()

        if not self.prefs.get("right_panel", True):
            self.right.grid_remove()

    # ------------------------------------------------------------------
    # left sidebar
    # ------------------------------------------------------------------

    def _build_sidebar(self):
        colors = self.colors
        fonts = self.fonts
        sidebar = self.sidebar

        brand = tk.Frame(sidebar, background=colors["sidebar"], padx=16, pady=16)
        brand.pack(fill="x")

        tk.Label(
            brand,
            text="J.A.R.V.I.S.",
            background=colors["sidebar"],
            foreground=colors["accent"],
            font=fonts["brand"],
        ).pack(anchor="w")

        tk.Label(
            brand,
            text="LOCAL AI OPERATING SYSTEM",
            background=colors["sidebar"],
            foreground=colors["muted"],
            font=fonts["small"],
        ).pack(anchor="w")

        tk.Frame(sidebar, background=colors["border"], height=1).pack(
            fill="x", padx=12
        )

        new_button = tk.Button(
            sidebar,
            text="+  New conversation",
            command=self.new_conversation,
            background=colors["accent_dim"],
            foreground=colors["text"],
            activebackground=colors["accent"],
            activeforeground=colors["background"],
            relief="flat",
            font=fonts["bold"],
            padx=12,
            pady=8,
            cursor="hand2",
            anchor="w",
        )
        new_button.pack(fill="x", padx=12, pady=(14, 8))
        self._buttons.append((new_button, "accent"))

        search_frame = tk.Frame(sidebar, background=colors["panel_alt"])
        search_frame.pack(fill="x", padx=12, pady=(0, 8))

        self.search_var = tk.StringVar()
        self.search = ttk.Entry(
            search_frame,
            textvariable=self.search_var,
            style="JARVIS.TEntry",
            font=fonts["small"],
        )
        self.search.pack(fill="x", padx=6, pady=4)
        self.search.bind("<KeyRelease>", lambda _event: self._refresh_history())

        tk.Label(
            sidebar,
            text="CONVERSATIONS",
            background=colors["sidebar"],
            foreground=colors["muted"],
            font=fonts["small"],
        ).pack(anchor="w", padx=16)

        list_frame = tk.Frame(sidebar, background=colors["sidebar"])
        list_frame.pack(fill="both", expand=True, padx=8, pady=6)

        self.history = tk.Listbox(
            list_frame,
            background=colors["sidebar"],
            foreground=colors["text"],
            selectbackground=colors["accent_dim"],
            selectforeground=colors["text"],
            highlightthickness=0,
            borderwidth=0,
            font=fonts["body"],
            activestyle="none",
            exportselection=False,
        )
        self.history.pack(side="left", fill="both", expand=True)
        self.history.bind("<<ListboxSelect>>", self._history_selected)
        self.history.bind(
            "<Double-Button-1>", lambda _event: self.rename_conversation()
        )

        scrollbar = tk.Scrollbar(
            list_frame, command=self.history.yview,
            background=colors["sidebar"],
        )
        scrollbar.pack(side="right", fill="y")
        self.history.configure(yscrollcommand=scrollbar.set)

        actions = tk.Frame(sidebar, background=colors["sidebar"])
        actions.pack(fill="x", padx=12, pady=(0, 8))

        for text, command in (
            ("Rename", self.rename_conversation),
            ("Delete", self.delete_conversation),
        ):
            button = tk.Button(
                actions,
                text=text,
                command=command,
                background=colors["panel_alt"],
                foreground=colors["muted"],
                activebackground=colors["card"],
                activeforeground=colors["text"],
                relief="flat",
                font=fonts["small"],
                cursor="hand2",
            )
            button.pack(side="left", fill="x", expand=True, padx=(0, 4))
            self._buttons.append((button, "plain"))

        footer = tk.Frame(sidebar, background=colors["sidebar"], pady=8)
        footer.pack(fill="x", side="bottom")

        for text, command in (
            ("⚙  Settings", self.open_settings),
            ("◉  System status", self.toggle_right_panel),
        ):
            button = tk.Button(
                footer,
                text=text,
                command=command,
                background=colors["sidebar"],
                foreground=colors["muted"],
                activebackground=colors["panel_alt"],
                activeforeground=colors["accent"],
                relief="flat",
                font=fonts["body"],
                anchor="w",
                padx=16,
                pady=6,
                cursor="hand2",
            )
            button.pack(fill="x")
            self._buttons.append((button, "plain"))

    # ------------------------------------------------------------------
    # center
    # ------------------------------------------------------------------

    def _build_center(self):
        colors = self.colors
        fonts = self.fonts

        header = tk.Frame(self.center, background=colors["background"], pady=10)
        header.grid(row=0, column=0, sticky="ew", padx=16)
        header.columnconfigure(1, weight=1)

        self.sidebar_toggle = tk.Button(
            header,
            text="☰",
            command=self.toggle_sidebar,
            background=colors["background"],
            foreground=colors["muted"],
            activebackground=colors["panel_alt"],
            activeforeground=colors["accent"],
            relief="flat",
            font=fonts["bold"],
            cursor="hand2",
        )
        self.sidebar_toggle.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self._buttons.append((self.sidebar_toggle, "plain"))

        self.title_var = tk.StringVar(value="New conversation")
        tk.Label(
            header,
            textvariable=self.title_var,
            background=colors["background"],
            foreground=colors["text"],
            font=fonts["bold"],
            anchor="w",
        ).grid(row=0, column=1, sticky="w")

        self.header_status = tk.StringVar(value="Ready")
        tk.Label(
            header,
            textvariable=self.header_status,
            background=colors["background"],
            foreground=colors["muted"],
            font=fonts["small"],
        ).grid(row=0, column=2, sticky="e", padx=8)

        self.right_toggle = tk.Button(
            header,
            text="◧",
            command=self.toggle_right_panel,
            background=colors["background"],
            foreground=colors["muted"],
            activebackground=colors["panel_alt"],
            activeforeground=colors["accent"],
            relief="flat",
            font=fonts["bold"],
            cursor="hand2",
        )
        self.right_toggle.grid(row=0, column=3, sticky="e")
        self._buttons.append((self.right_toggle, "plain"))

        chat_frame = tk.Frame(self.center, background=colors["background"])
        chat_frame.grid(row=1, column=0, sticky="nsew", padx=16)
        chat_frame.columnconfigure(0, weight=1)
        chat_frame.rowconfigure(0, weight=1)

        self.chat = tk.Text(
            chat_frame,
            wrap="word",
            background=colors["background"],
            foreground=colors["text"],
            insertbackground=colors["accent"],
            selectbackground=colors["accent_dim"],
            relief="flat",
            borderwidth=0,
            padx=6,
            pady=6,
            state="disabled",
            cursor="arrow",
            font=fonts["body"],
        )
        self.chat.grid(row=0, column=0, sticky="nsew")
        theme.chat_tags(self.chat, colors, fonts)

        scrollbar = tk.Scrollbar(
            chat_frame, command=self.chat.yview,
            background=colors["panel_alt"],
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.chat.configure(yscrollcommand=scrollbar.set)

        self.renderer = MarkdownRenderer(self.chat, colors, fonts)

        self.thinking = tk.Label(
            self.center,
            text="",
            background=colors["background"],
            foreground=colors["accent"],
            font=fonts["small"],
            anchor="w",
        )
        self.thinking.grid(row=2, column=0, sticky="w", padx=22)

        input_shell = tk.Frame(
            self.center,
            background=colors["card"],
            highlightbackground=colors["border"],
            highlightthickness=1,
        )
        input_shell.grid(row=3, column=0, sticky="ew", padx=16, pady=(4, 14))
        input_shell.columnconfigure(0, weight=1)

        self.input = tk.Text(
            input_shell,
            height=3,
            wrap="word",
            background=colors["card"],
            foreground=colors["text"],
            insertbackground=colors["accent"],
            relief="flat",
            borderwidth=0,
            padx=12,
            pady=10,
            font=fonts["body"],
        )
        self.input.grid(row=0, column=0, sticky="ew")
        self.input.bind("<Return>", self._on_return)
        self.input.bind("<Shift-Return>", lambda _event: None)
        self.input.bind("<FocusIn>", self._clear_placeholder)
        self.input.bind("<FocusOut>", self._restore_placeholder)
        self._show_placeholder()

        row = tk.Frame(input_shell, background=colors["card"])
        row.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 8))

        self.mic_button = tk.Button(
            row,
            text="🎙  Speak",
            command=self.toggle_recording,
            background=colors["panel_alt"],
            foreground=colors["text"],
            activebackground=colors["accent_dim"],
            activeforeground=colors["text"],
            relief="flat",
            font=fonts["bold"],
            padx=12,
            pady=6,
            cursor="hand2",
        )
        self.mic_button.pack(side="left")
        self._buttons.append((self.mic_button, "plain"))

        self.stop_button = tk.Button(
            row,
            text="■  Stop",
            command=self.stop_current,
            background=colors["panel_alt"],
            foreground=colors["muted"],
            activebackground=colors["error"],
            activeforeground=colors["background"],
            relief="flat",
            font=fonts["small"],
            padx=10,
            pady=6,
            cursor="hand2",
        )
        self.stop_button.pack(side="left", padx=6)
        self._buttons.append((self.stop_button, "plain"))

        self.voice_toggle = tk.Button(
            row,
            text="🔊  Voice on",
            command=self.toggle_voice_output,
            background=colors["panel_alt"],
            foreground=colors["text"],
            activebackground=colors["accent_dim"],
            activeforeground=colors["text"],
            relief="flat",
            font=fonts["small"],
            padx=10,
            pady=6,
            cursor="hand2",
        )
        self.voice_toggle.pack(side="right", padx=6)
        self._buttons.append((self.voice_toggle, "plain"))

        self.send_button = tk.Button(
            row,
            text="Send  ➤",
            command=self.send_text,
            background=colors["accent_dim"],
            foreground=colors["text"],
            activebackground=colors["accent"],
            activeforeground=colors["background"],
            relief="flat",
            font=fonts["bold"],
            padx=16,
            pady=6,
            cursor="hand2",
        )
        self.send_button.pack(side="right")
        self._buttons.append((self.send_button, "accent"))

        self.recording_label = tk.Label(
            self.center,
            text="",
            background=colors["background"],
            foreground=colors["error"],
            font=fonts["small"],
            anchor="w",
        )
        self.recording_label.grid(row=4, column=0, sticky="w", padx=22)

        self.root.bind("<Control-n>", lambda _event: self.new_conversation())
        self.root.bind("<Control-k>", lambda _event: self.search.focus_set())

        self._update_voice_toggle()

    # ------------------------------------------------------------------
    # right panel
    # ------------------------------------------------------------------

    def _build_right(self):
        colors = self.colors
        fonts = self.fonts

        header = tk.Frame(self.right, background=colors["panel"], pady=16)
        header.pack(fill="x", padx=16)

        tk.Label(
            header,
            text="SYSTEM STATUS",
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
        ).pack(anchor="w")

        body = tk.Frame(self.right, background=colors["panel"])
        body.pack(fill="both", expand=True, padx=16)

        self.status_labels = {}

        for key, label in (
            ("assistant", "Assistant"),
            ("provider", "LLM provider"),
            ("model", "Model"),
            ("lmstudio", "LM Studio"),
            ("microphone", "Microphone"),
            ("whisper", "Whisper"),
            ("piper", "Piper voice"),
            ("tools", "Tool system"),
        ):
            block = tk.Frame(body, background=colors["panel"], pady=4)
            block.pack(fill="x")

            tk.Label(
                block,
                text=label,
                background=colors["panel"],
                foreground=colors["muted"],
                font=fonts["small"],
            ).pack(anchor="w")

            value = tk.StringVar(value="…")
            tk.Label(
                block,
                textvariable=value,
                background=colors["panel"],
                foreground=colors["text"],
                font=fonts["body"],
                wraplength=210,
                justify="left",
            ).pack(anchor="w")

            self.status_labels[key] = value

        activity = tk.Frame(body, background=colors["panel"])
        activity.pack(fill="x", pady=(14, 4))

        tk.Label(
            activity,
            text="CURRENT ACTIVITY",
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
        ).pack(anchor="w")

        self.activity_var = tk.StringVar(value="Ready")
        tk.Label(
            activity,
            textvariable=self.activity_var,
            background=colors["panel"],
            foreground=colors["accent"],
            font=fonts["bold"],
            wraplength=210,
            justify="left",
        ).pack(anchor="w")

        self.speaking_button = tk.Button(
            body,
            text="Stop voice",
            command=self.stop_speaking,
            background=colors["panel_alt"],
            foreground=colors["text"],
            activebackground=colors["error"],
            activeforeground=colors["background"],
            relief="flat",
            font=fonts["small"],
            pady=5,
            cursor="hand2",
        )
        self.speaking_button.pack(fill="x", pady=(14, 4))
        self._buttons.append((self.speaking_button, "plain"))

        tk.Label(
            body,
            text=(
                "Local only. Voice audio is made on this computer by Piper. "
                "Screen pictures are deleted after OCR."
            ),
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
            wraplength=210,
            justify="left",
        ).pack(anchor="w", pady=(16, 0))

    # ------------------------------------------------------------------
    # theme
    # ------------------------------------------------------------------

    def set_theme(self, name):
        if name not in theme.PALETTES:
            return

        self.prefs.set("theme", name)
        self.colors = theme.palette(name)
        self._rebuild()

    def _rebuild(self):
        for child in list(self.root.winfo_children()):
            child.destroy()

        self._buttons = []
        self._build()
        self._render_conversation()
        self._refresh_history()
        self._update_voice_toggle()

    # ------------------------------------------------------------------
    # conversation rendering
    # ------------------------------------------------------------------

    def _write(self, text, tags=("assistant_text",)):
        self.chat.configure(state="normal")
        self.chat.insert("end", text, tags)
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def _clear_chat(self):
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")

    def _render_conversation(self):
        row = self.service.current()
        self._clear_chat()

        if row is None:
            return

        self.title_var.set(row.get("title", "Conversation"))

        for message in row.get("messages", []):
            self._render_stored(message)

        self.chat.see("end")

    def _render_stored(self, message):
        role = message.get("role")
        text = str(message.get("text", ""))
        source = message.get("source", "text")

        if role == "user":
            name = "You · voice" if source == "voice" else "You"
            self._write("\n" + name + "\n", ("user_name",))
            self._write(text + "\n", ("user_text",))
        elif role == "assistant":
            self._write("\nJARVIS\n", ("assistant_name",))
            self.chat.configure(state="normal")
            self.renderer.write(text, "assistant_text")
            self.chat.configure(state="disabled")
            self.chat.see("end")
        elif role == "error":
            self._write("\nJARVIS · problem\n", ("error_text",))
            self._write(text + "\n", ("error_text",))
        elif role == "tool":
            self._render_tool_json(text)
        else:
            self._write("\n" + text + "\n", ("system_text",))

    def _render_tool_json(self, text):
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return

        if not isinstance(data, dict):
            return

        self._show_tool_card(
            data.get("tool", "tool"),
            data.get("status", ""),
            data.get("message", ""),
            data.get("duration", 0.0),
        )

    def _display_user(self, text, source="text"):
        name = "You · voice" if source == "voice" else "You"
        self._write("\n" + name + "\n", ("user_name",))
        self._write(text + "\n", ("user_text",))

    def _show_tool_card(self, tool, status, message, duration=0.0):
        colors = self.colors
        fonts = self.fonts

        label = tool_label(tool)
        friendly = {
            "ok": "Success",
            "error": "Failed",
            "confirmation_required": "Needs confirmation",
        }.get(status, str(status).replace("_", " ").title())

        colour = {
            "ok": colors["success"],
            "error": colors["error"],
            "confirmation_required": colors["warning"],
        }.get(status, colors["muted"])

        card = tk.Frame(
            self.chat,
            background=colors["card"],
            highlightbackground=colors["border"],
            highlightthickness=1,
            padx=10,
            pady=6,
        )

        top = tk.Frame(card, background=colors["card"])
        top.pack(fill="x")

        tk.Label(
            top,
            text="⚙ " + label,
            background=colors["card"],
            foreground=colors["text"],
            font=fonts["bold"],
        ).pack(side="left")

        tk.Label(
            top,
            text=friendly,
            background=colors["card"],
            foreground=colour,
            font=fonts["small"],
        ).pack(side="right")

        if message:
            tk.Label(
                card,
                text=str(message),
                background=colors["card"],
                foreground=colors["muted"],
                font=fonts["small"],
                wraplength=640,
                justify="left",
                anchor="w",
            ).pack(fill="x", pady=(4, 0))

        if duration:
            tk.Label(
                card,
                text=f"{float(duration):.2f} s",
                background=colors["card"],
                foreground=colors["muted"],
                font=fonts["small"],
                anchor="e",
            ).pack(fill="x", pady=(2, 0))

        self.chat.configure(state="normal")
        self.chat.insert("end", "\n")
        self.chat.window_create("end", window=card, padx=2)
        self.chat.insert("end", "\n")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    # ------------------------------------------------------------------
    # history list
    # ------------------------------------------------------------------

    def _refresh_history(self):
        query = self.search_var.get() if hasattr(self, "search_var") else ""

        rows = self.service.store.search(query)

        self.history.delete(0, "end")

        for row in rows:
            self.history.insert("end", "  " + str(row.get("title", "Conversation")))

        current = self.service.current_id
        row = self.service.current()

        if row is not None:
            self.title_var.set(row.get("title", "Conversation"))

            try:
                position = [r["id"] for r in rows].index(current)
                self.history.selection_set(position)
                self.history.see(position)
            except ValueError:
                pass

    def _selected_history_id(self):
        selection = self.history.curselection()

        if not selection:
            return None

        rows = self.service.store.search(self.search_var.get())
        index = selection[0]

        if 0 <= index < len(rows):
            return rows[index]["id"]

        return None

    def _history_selected(self, _event=None):
        if self.busy:
            self._note("Please wait for the current answer.")
            self._refresh_history()
            return

        conversation_id = self._selected_history_id()

        if conversation_id is None or conversation_id == self.service.current_id:
            return

        self.service.switch(conversation_id)
        self._render_conversation()
        self._note("Conversation loaded.")

    def new_conversation(self, _event=None):
        if self.busy:
            self._note("Please wait for the current answer.")
            return

        self.service.new_conversation()
        self._render_conversation()
        self._refresh_history()
        self._set_activity("Ready")

    def rename_conversation(self):
        row = self.service.current()

        if row is None:
            return

        title = simpledialog.askstring(
            "Rename conversation",
            "New name:",
            initialvalue=row.get("title", ""),
            parent=self.root,
        )

        if not title:
            return

        self.service.rename(row["id"], title)
        self._refresh_history()

    def delete_conversation(self):
        conversation_id = self._selected_history_id() or self.service.current_id

        if conversation_id is None:
            return

        row = self.service.store.get(conversation_id)

        if row is None:
            return

        confirmed = messagebox.askyesno(
            "Delete conversation",
            f"Delete '{row.get('title')}'? This cannot be undone.",
            parent=self.root,
        )

        if not confirmed:
            return

        if self.busy:
            self.service.cancel()

        self.service.delete(conversation_id)
        self._render_conversation()
        self._refresh_history()

    # ------------------------------------------------------------------
    # sending text
    # ------------------------------------------------------------------

    def _show_placeholder(self):
        if not self.input.get("1.0", "end-1c").strip():
            self.input.insert("1.0", PLACEHOLDER)
            self.input.configure(foreground=self.colors["muted"])

    def _clear_placeholder(self, _event=None):
        if self.input.get("1.0", "end-1c").strip() == PLACEHOLDER:
            self.input.delete("1.0", "end")
            self.input.configure(foreground=self.colors["text"])

    def _restore_placeholder(self, _event=None):
        self._show_placeholder()

    def _on_return(self, event):
        if event.state & 0x0001:  # Shift
            return None

        self.send_text()
        return "break"

    def _input_text(self):
        text = self.input.get("1.0", "end-1c").strip()

        return "" if text == PLACEHOLDER else text

    def send_text(self):
        if self.busy:
            return

        text = self._input_text()

        if not text:
            return

        self.input.delete("1.0", "end")
        self._restore_placeholder()
        self._display_user(text, "text")
        self._begin_busy("Thinking")
        self.tool_mark = self.service.audit_mark()

        threading.Thread(
            target=self._send_worker, args=(text, "text"), daemon=True
        ).start()

    def _send_worker(self, text, source):
        try:
            self.service.send(text, source=source)
        except Exception as error:
            self.events.put({
                "type": "voice_error",
                "message": f"I could not finish that request. {error}",
            })
            self.events.put({"type": "reply", "role": "error",
                             "text": str(error), "source": source})
        finally:
            if source == "voice":
                self.events.put({"type": "activity", "text": "Ready"})

    def _begin_busy(self, activity):
        self.busy = True
        self.activity = activity
        self._set_activity(activity)
        self.header_status.set("Thinking…")
        self.send_button.configure(state="disabled")
        self.mic_button.configure(state="disabled")
        self.thinking.configure(text="● Thinking")
        self._think_step = 0

    def _end_busy(self):
        self.busy = False
        self.header_status.set("Ready")
        self.send_button.configure(state="normal")
        self.mic_button.configure(state="normal")
        self.thinking.configure(text="")
        self._set_activity("Ready")
        self.input.focus_set()

    # ------------------------------------------------------------------
    # microphone and speech
    # ------------------------------------------------------------------

    def toggle_recording(self):
        if self.busy:
            self._note("Please wait for the current answer.")
            return

        if self.voice.recording:
            self.voice.stop_recording()
            return

        if not self.voice.start_recording():
            return

        self.recording_label.configure(text="● Recording — speak now")
        self.mic_button.configure(text="■  Stop mic")

    def stop_current(self):
        if self.voice.recording:
            self.voice.stop_recording()
            return

        if self.voice.speaking:
            self.voice.stop_speaking()
            self._note("Voice stopped.")
            return

        if self.busy:
            self.service.cancel()
            self._note("Stopping. The answer will be discarded.")
            self._end_busy()

    def stop_speaking(self):
        if self.voice.stop_speaking():
            self._note("Voice stopped.")

    def toggle_voice_output(self):
        if self.prefs.allows_voice_output():
            self.prefs.set("voice_mode", "text")
        else:
            self.prefs.set("voice_mode", "text_voice")

        self._update_voice_toggle()

    def _update_voice_toggle(self):
        if self.prefs.allows_voice_output():
            self.voice_toggle.configure(text="🔊  Voice on")
        else:
            self.voice_toggle.configure(text="🔇  Voice off")

    def _can_listen(self):
        return not (self.busy or self.voice.recording or self.voice.speaking)

    def _start_wake(self):
        if self.wake.start():
            self._note("Wake word listening is on. Say 'Hey Jarvis'.")

    def _stop_wake(self):
        if self.wake.stop():
            self._note("Wake word listening is off.")

    # ------------------------------------------------------------------
    # events and animation
    # ------------------------------------------------------------------

    def _note(self, text):
        self._write("\n" + text + "\n", ("system_text",))

    def _set_activity(self, text):
        self.activity = text
        self.activity_var.set(text)

    def _poll(self):
        if self._closed:
            return

        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break

            self._handle_event(event)

        if self.busy:
            self.tool_mark = self._collect_tools(self.tool_mark)

            self._think_step = (self._think_step + 1) % 4
            self.thinking.configure(text="● Thinking" + "." * self._think_step)

        if self.voice.recording and self.prefs.get("animations", True):
            self._mic_pulse = not self._mic_pulse
            self.mic_button.configure(
                background=self.colors["error"] if self._mic_pulse
                else self.colors["panel_alt"]
            )

        self.root.after(80, self._poll)

    def _handle_event(self, event):
        kind = event.get("type")

        if kind == "reply":
            self._on_reply(event)
        elif kind == "stopped":
            self._note("Generation stopped before an answer.")
            self._end_busy()
        elif kind == "speech":
            self._on_speech(event)
        elif kind == "voice_error":
            self._note(event.get("message", "Voice failed."))
            self._end_busy()
            self._recording_off()
        elif kind == "recording":
            if event.get("on"):
                self.activity_var.set("Listening")
            else:
                self._recording_off()
        elif kind == "recording_cancelled":
            self._note("Recording cancelled.")
            self._recording_off()
        elif kind == "speaking":
            self.activity_var.set(
                "Speaking" if event.get("on") else self.activity
            )
        elif kind == "activity":
            self.activity_var.set(event.get("text", "Ready"))
        elif kind == "wake":
            self._note("Wake word heard.")
            if self._can_listen():
                self.toggle_recording()
        elif kind == "wake_status":
            pass
        elif kind == "wake_error":
            self._note(event.get("message", "Wake word failed."))
            self.prefs.set("wake_word", False)
        elif kind == "status":
            self._apply_status(event.get("data", {}))

    def _on_reply(self, event):
        source = event.get("source", "text")
        role = event.get("role", "assistant")
        text = str(event.get("text", ""))

        if role == "error":
            self._write("\nJARVIS · problem\n", ("error_text",))
            self._write(text + "\n", ("error_text",))
        else:
            self._write("\nJARVIS\n", ("assistant_name",))
            self.chat.configure(state="normal")
            self.renderer.write(text, "assistant_text")
            self.chat.configure(state="disabled")
            self.chat.see("end")

        self._end_busy()
        self._refresh_history()

        language = self.service.language()

        if role == "assistant" and self.prefs.speaks(source):
            self.voice.speak(text, language=language)

    def _on_speech(self, event):
        text = " ".join(str(event.get("text", "")).split())

        if not text:
            return

        if self.busy:
            self._note("I heard you, but I am still answering the last message.")
            return

        self._display_user(text, "voice")
        self._begin_busy("Thinking")
        self.tool_mark = self.service.audit_mark()

        threading.Thread(
            target=self._send_worker, args=(text, "voice"), daemon=True
        ).start()

    def _recording_off(self):
        self.recording_label.configure(text="")
        self.mic_button.configure(
            text="🎙  Speak", background=self.colors["panel_alt"]
        )

    def _collect_tools(self, mark):
        records = self.service.audit_since(mark)

        for record in records:
            self._show_tool_card(
                record.tool, record.status, record.message, record.duration
            )

        return self.service.audit_mark()

    # ------------------------------------------------------------------
    # status
    # ------------------------------------------------------------------

    def _refresh_status(self):
        if self._closed:
            return

        if not self.status_busy:
            self.status_busy = True
            self.tool_mark = self._collect_tools(self.tool_mark)

            threading.Thread(
                target=self._status_worker, daemon=True
            ).start()

        self.root.after(8000, self._refresh_status)

    def _status_worker(self):
        data = {}

        try:
            models, error = probe_lmstudio()
            data["models"] = models
            data["lm_error"] = error
        except Exception as error:
            data["models"] = []
            data["lm_error"] = str(error)

        try:
            name, mic_error = microphone_name()
            data["microphone"] = name
            data["microphone_error"] = mic_error
        except Exception as error:
            data["microphone"] = ""
            data["microphone_error"] = str(error)

        try:
            data["voice"] = self.voice.status()
        except Exception:
            data["voice"] = {}

        system = getattr(self.service.assistant, "tool_system", None)
        registry = getattr(system, "registry", None)
        data["tools"] = len(registry) if registry is not None else 0

        self.events.put({"type": "status", "data": data})

        self.status_busy = False

    def _apply_status(self, data):
        self._status = data
        models = data.get("models") or []
        lm_error = data.get("lm_error") or ""

        self.status_labels["assistant"].set("JARVIS · online")
        self.status_labels["provider"].set("LM Studio")
        self.status_labels["model"].set(Settings.LLM_MODEL)

        if lm_error:
            self.status_labels["lmstudio"].set("Disconnected")
        elif models:
            self.status_labels["lmstudio"].set("Connected")
        else:
            self.status_labels["lmstudio"].set("Connected · no model")

        microphone = data.get("microphone") or ""
        mic_error = data.get("microphone_error") or ""
        self.status_labels["microphone"].set(
            microphone if microphone else (mic_error or "Unavailable")
        )

        voice = data.get("voice") or {}
        self.status_labels["whisper"].set(
            voice.get("whisper_name") if voice.get("whisper") else "Missing"
        )
        self.status_labels["piper"].set(
            voice.get("piper_name") if voice.get("piper") else "Missing"
        )

        tools = data.get("tools", 0)
        self.status_labels["tools"].set(
            f"{tools} tools registered" if tools else "No tools"
        )

    # ------------------------------------------------------------------
    # panels and settings
    # ------------------------------------------------------------------

    def toggle_sidebar(self):
        visible = self.prefs.get("sidebar", True)

        if visible:
            self.sidebar.grid_remove()
        else:
            self.sidebar.grid()

        self.prefs.set("sidebar", not visible)

    def toggle_right_panel(self):
        visible = self.prefs.get("right_panel", True)

        if visible:
            self.right.grid_remove()
        else:
            self.right.grid()

        self.prefs.set("right_panel", not visible)

    def open_settings(self):
        from app.ui.settings_dialog import SettingsDialog

        SettingsDialog(self)

    # ------------------------------------------------------------------
    # shutdown
    # ------------------------------------------------------------------

    def close(self):
        if self._closed:
            return

        self._closed = True

        for action in (self.wake.stop, self.voice.stop_all, self.service.close):
            try:
                action()
            except Exception:
                pass

        self.root.destroy()

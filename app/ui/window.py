"""
The JARVIS desktop window.

One assistant, one conversation, one voice pipeline. Text messages and
microphone messages both go through DesktopService.send, so the same JARVIS
brain and the same history are used. Tool status lines come only from the
real executor audit records.
"""

import json
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from app.bounded_queue import DropOldQueue
from app.saarthi.event_log import EventDeduplicator
from app.ui import theme
from app.ui.prefs import VOICE_MODES, Preferences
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
from app.ui._version import APP_VERSION  # noqa: E402,F401
PLACEHOLDER = "Ask JARVIS anything\u2026"
HINT = "Enter to send  \u00b7  Shift + Enter for a new line"

SUGGESTIONS = (
    ("Open Visual Studio Code", "Open Visual Studio Code"),
    ("Read my screen", "Read my screen"),
    ("What's the weather today?", "What's the weather today?"),
    ("List my Downloads folder", "List the files in my Downloads folder"),
)

STATUS_OK = "ok"
STATUS_BAD = "bad"


def greeting():
    hour = time.localtime().tm_hour

    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"

    return "Good evening"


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

        # A saved safety choice is applied before the assistant is built.
        self._apply_startup_settings()

        self.colors = theme.palette(self.prefs.get("theme"))
        self.fonts = theme.fonts(root)

        self.events = DropOldQueue(maxsize=500)
        self.service = (
            service if service is not None
            else DesktopService(events=self.events)
        )
        if getattr(self.service, "critical_events", None) is not None:
            self.critical_events = self.service.critical_events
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
        self._history_ids = []
        self._history_rows = []

        self.root.title("JARVIS \u2014 Personal Assistant")
        self.root.geometry("1320x840")
        self.root.minsize(980, 660)
        self.root.configure(background=self.colors["background"])
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self._build()
        self._render_conversation()
        self._refresh_history()
        self._update_voice_toggle()

        if self.prefs.get("wake_word"):
            self.wake.start()

        self.root.after(80, self._poll)
        self.root.after(500, self._refresh_status)
        self.input.focus_set()

    # ------------------------------------------------------------------
    # startup preferences
    # ------------------------------------------------------------------

    def _apply_startup_settings(self):
        """Apply saved choices that change the backend at construction."""

        for key, attribute in (
            ("computer_control", "COMPUTER_CONTROL_ENABLED"),
            ("screen_capture", "SCREEN_CAPTURE_ENABLED"),
            ("confirm_destructive", "TOOL_CONFIRM_DESTRUCTIVE"),
        ):
            value = self.prefs.get(key)

            if isinstance(value, bool):
                setattr(Settings, attribute, value)

        microphone = self.prefs.get("microphone")

        if isinstance(microphone, int) and microphone >= 0:
            Settings.VOICE_INPUT_DEVICE = microphone

        language = self.prefs.get("language")

        if language in ("en", "hi", "mr"):
            Settings.LANGUAGE_AUTO_DETECT = False
            Settings.DEFAULT_REPLY_LANGUAGE = language
        elif language == "auto":
            Settings.LANGUAGE_AUTO_DETECT = True

    # ------------------------------------------------------------------
    # small helpers
    # ------------------------------------------------------------------

    def _button(
        self,
        parent,
        text,
        command,
        background=None,
        foreground=None,
        hover=None,
        font=None,
        padx=12,
        pady=7,
        anchor="center",
        width=0,
        justify="center",
    ):
        colors = self.colors
        background = background or colors["panel_alt"]
        foreground = foreground or colors["text"]
        hover = hover or colors["card_hover"]

        button = tk.Button(
            parent,
            text=text,
            command=command,
            background=background,
            foreground=foreground,
            activebackground=hover,
            activeforeground=colors["text"],
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=font or self.fonts["body"],
            padx=padx,
            pady=pady,
            anchor=anchor,
            width=width,
            justify=justify,
            cursor="hand2",
        )

        button.bind(
            "<Enter>", lambda _event: button.configure(background=hover)
        )
        button.bind(
            "<Leave>", lambda _event: button.configure(background=background)
        )

        return button

    def _logo(self, parent, size=40, background=None):
        colors = self.colors
        canvas = tk.Canvas(
            parent,
            width=size,
            height=size,
            background=background or colors["sidebar"],
            highlightthickness=0,
        )
        margin = max(3, size // 12)
        canvas.create_oval(
            margin, margin, size - margin, size - margin,
            outline=colors["accent"], width=1,
        )
        canvas.create_oval(
            size * 0.28, size * 0.28, size * 0.72, size * 0.72,
            outline=colors["accent_dim"], width=1,
        )
        canvas.create_text(
            size / 2, size / 2, text="J",
            fill=colors["accent"], font=self.fonts["bold"],
        )

        return canvas

    def _dot(self, parent, color, background):
        return tk.Label(
            parent,
            text="\u25cf",
            background=background,
            foreground=color,
            font=self.fonts["small"],
        )

    def _status_pill(self, parent):
        colors = self.colors
        pill = tk.Frame(
            parent,
            background=colors["panel_alt"],
            padx=10,
            pady=4,
            highlightbackground=colors["border_soft"],
            highlightthickness=1,
        )
        dot = self._dot(pill, colors["success"], colors["panel_alt"])
        dot.pack(side="left", padx=(0, 5))

        text = tk.StringVar(value="Ready")
        tk.Label(
            pill,
            textvariable=text,
            background=colors["panel_alt"],
            foreground=colors["muted"],
            font=self.fonts["small"],
        ).pack(side="left")

        return pill, dot, text

    # ------------------------------------------------------------------
    # layout
    # ------------------------------------------------------------------

    def _build(self):
        theme.apply_ttk_style(self.root, self.colors)

        self.root.configure(background=self.colors["background"])
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)

        self.sidebar = tk.Frame(
            self.root, background=self.colors["sidebar"], width=256
        )
        self.sidebar.grid(row=0, column=0, sticky="ns")
        self.sidebar.grid_propagate(False)

        self.center = tk.Frame(self.root, background=self.colors["background"])
        self.center.grid(row=0, column=1, sticky="nsew")
        self.center.columnconfigure(0, weight=1)
        self.center.rowconfigure(1, weight=1)

        self.activity_panel = tk.Frame(
            self.root, background=self.colors["panel"], width=268
        )
        self.activity_panel.grid(row=0, column=2, sticky="ns")
        self.activity_panel.grid_propagate(False)

        self._build_sidebar()
        self._build_center()
        self._build_activity()

        if not self.prefs.get("sidebar", True):
            self.sidebar.grid_remove()

        if not self.prefs.get("right_panel", True):
            self.activity_panel.grid_remove()

    # ------------------------------------------------------------------
    # sidebar
    # ------------------------------------------------------------------

    def _build_sidebar(self):
        colors = self.colors
        fonts = self.fonts
        sidebar = self.sidebar

        header = tk.Frame(
            sidebar, background=colors["sidebar"], padx=18, pady=18
        )
        header.pack(fill="x")

        logo = self._logo(header, 42)
        logo.pack(side="left", padx=(0, 10))

        names = tk.Frame(header, background=colors["sidebar"])
        names.pack(side="left", fill="x", expand=True)

        tk.Label(
            names,
            text="JARVIS",
            background=colors["sidebar"],
            foreground=colors["text"],
            font=fonts["brand"],
            anchor="w",
        ).pack(anchor="w")

        tk.Label(
            names,
            text="Personal assistant",
            background=colors["sidebar"],
            foreground=colors["muted"],
            font=fonts["tiny"],
            anchor="w",
        ).pack(anchor="w")

        collapse = self._button(
            header,
            text="\u2039",
            command=self.toggle_sidebar,
            background=colors["sidebar"],
            foreground=colors["muted"],
            hover=colors["panel_alt"],
            font=fonts["bold"],
            padx=6,
            pady=2,
        )
        collapse.pack(side="right")

        new_button = self._button(
            sidebar,
            text="\uff0b   New conversation",
            command=self.new_conversation,
            background=colors["accent_dim"],
            foreground=colors.get("primary_text", colors["text"]),
            hover=colors["accent"],
            font=fonts["bold"],
            padx=14,
            pady=10,
            anchor="w",
        )
        new_button.pack(fill="x", padx=14, pady=(2, 12))

        search_shell = tk.Frame(
            sidebar,
            background=colors["panel_alt"],
            highlightbackground=colors["border_soft"],
            highlightthickness=1,
        )
        search_shell.pack(fill="x", padx=14, pady=(0, 14))

        tk.Label(
            search_shell,
            text="\u2315",
            background=colors["panel_alt"],
            foreground=colors["muted"],
            font=fonts["body"],
        ).pack(side="left", padx=(8, 2))

        self.search_var = tk.StringVar()
        self.search = ttk.Entry(
            search_shell,
            textvariable=self.search_var,
            style="JARVIS.TEntry",
            font=fonts["small"],
        )
        self.search.pack(side="left", fill="x", expand=True, padx=(0, 6), pady=3)
        self.search.bind("<KeyRelease>", lambda _event: self._refresh_history())

        tk.Label(
            sidebar,
            text="RECENT",
            background=colors["sidebar"],
            foreground=colors["subtle"],
            font=fonts["tiny"],
        ).pack(anchor="w", padx=20, pady=(0, 4))

        self.history_area = tk.Frame(
            sidebar, background=colors["sidebar"]
        )
        self.history_area.pack(fill="both", expand=True, padx=8)

        self.history = tk.Listbox(
            self.history_area,
            background=colors["sidebar"],
            foreground=colors["muted"],
            selectbackground=colors["selection"],
            selectforeground=colors["text"],
            highlightthickness=0,
            borderwidth=0,
            font=fonts["body"],
            activestyle="none",
            exportselection=False,
        )
        self.history.pack(side="left", fill="both", expand=True)
        self.history.bind("<<ListboxSelect>>", self._history_selected)
        self.history.bind("<Button-3>", self._open_history_menu)
        self.history.bind("<F2>", lambda _event: self.rename_conversation())
        self.history.bind("<Delete>", lambda _event: self.delete_conversation())

        scrollbar = tk.Scrollbar(
            self.history_area,
            command=self.history.yview,
            background=colors["sidebar"],
            troughcolor=colors["sidebar"],
            activebackground=colors["panel_alt"],
            borderwidth=0,
            highlightthickness=0,
        )
        scrollbar.pack(side="right", fill="y")
        self.history.configure(yscrollcommand=scrollbar.set)

        self.no_history = tk.Label(
            self.history_area,
            text="No conversations yet.\nStart one above.",
            background=colors["sidebar"],
            foreground=colors["subtle"],
            font=fonts["small"],
            justify="center",
        )

        self.history_menu = tk.Menu(
            self.root,
            tearoff=0,
            background=colors["panel_alt"],
            foreground=colors["text"],
            activebackground=colors["accent_dim"],
            activeforeground=colors.get("primary_text", colors["text"]),
            borderwidth=0,
        )
        self.history_menu.add_command(
            label="Rename", command=self.rename_conversation
        )
        self.history_menu.add_command(
            label="Delete", command=self.delete_conversation
        )

        tk.Label(
            sidebar,
            text="Right-click a chat to rename or delete",
            background=colors["sidebar"],
            foreground=colors["subtle"],
            font=fonts["tiny"],
        ).pack(anchor="w", padx=20, pady=(4, 0))

        footer = tk.Frame(sidebar, background=colors["sidebar"], pady=8)
        footer.pack(fill="x", side="bottom")

        settings = self._button(
            footer,
            text="\u2699   Settings",
            command=self.open_settings,
            background=colors["sidebar"],
            foreground=colors["muted"],
            hover=colors["panel_alt"],
            padx=20,
            pady=9,
            anchor="w",
        )
        settings.pack(fill="x")

    # ------------------------------------------------------------------
    # center
    # ------------------------------------------------------------------

    def _build_center(self):
        colors = self.colors
        fonts = self.fonts
        center = self.center

        header = tk.Frame(
            center, background=colors["background"], padx=18, pady=12
        )
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)

        self.menu_button = self._button(
            header,
            text="\u2630",
            command=self.toggle_sidebar,
            background=colors["background"],
            foreground=colors["muted"],
            hover=colors["panel_alt"],
            font=fonts["bold"],
            padx=8,
            pady=4,
        )
        self.menu_button.grid(row=0, column=0, sticky="w", padx=(0, 10))

        titles = tk.Frame(header, background=colors["background"])
        titles.grid(row=0, column=1, sticky="w")

        self.title_var = tk.StringVar(value="New conversation")
        tk.Label(
            titles,
            textvariable=self.title_var,
            background=colors["background"],
            foreground=colors["text"],
            font=fonts["bold"],
            anchor="w",
        ).pack(anchor="w")

        tk.Label(
            titles,
            text="JARVIS runs on this computer",
            background=colors["background"],
            foreground=colors["subtle"],
            font=fonts["tiny"],
            anchor="w",
        ).pack(anchor="w")

        self.status_pill, self.status_dot, self.header_status = (
            self._status_pill(header)
        )
        self.status_pill.grid(row=0, column=2, padx=(8, 6))

        self.activity_toggle = self._button(
            header,
            text="\u25e7   Activity",
            command=self.toggle_right_panel,
            background=colors["background"],
            foreground=colors["muted"],
            hover=colors["panel_alt"],
            font=fonts["small"],
            padx=10,
            pady=5,
        )
        self.activity_toggle.grid(row=0, column=3, padx=(0, 4))

        self.settings_button = self._button(
            header,
            text="\u2699",
            command=self.open_settings,
            background=colors["background"],
            foreground=colors["muted"],
            hover=colors["panel_alt"],
            font=fonts["bold"],
            padx=8,
            pady=4,
        )
        self.settings_button.grid(row=0, column=4)

        tk.Frame(
            center, background=colors["border_soft"], height=1
        ).grid(row=0, column=0, sticky="sew")

        self.content = tk.Frame(center, background=colors["background"])
        self.content.grid(row=1, column=0, sticky="nsew")
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(0, weight=1)

        self._build_chat()
        self._build_welcome()

        self.thinking_frame = tk.Frame(
            center, background=colors["background"]
        )
        self.thinking_frame.grid(row=2, column=0, sticky="ew", padx=28)
        self.thinking_frame.grid_remove()

        self.thinking = tk.Label(
            self.thinking_frame,
            text="\u25cf Thinking",
            background=colors["background"],
            foreground=colors["accent"],
            font=fonts["small"],
        )
        self.thinking.pack(side="left")

        self._build_input()

        tk.Label(
            center,
            text=HINT,
            background=colors["background"],
            foreground=colors["subtle"],
            font=fonts["tiny"],
        ).grid(row=4, column=0, pady=(0, 10))

        self.root.bind("<Control-n>", lambda _event: self.new_conversation())
        self.root.bind("<Control-k>", lambda _event: self.search.focus_set())
        self.root.bind("<Control-comma>", lambda _event: self.open_settings())
        self.root.bind("<Escape>", lambda _event: self._escape())

    def _build_chat(self):
        colors = self.colors
        fonts = self.fonts

        self.chat_frame = tk.Frame(
            self.content, background=colors["background"]
        )
        self.chat_frame.grid(row=0, column=0, sticky="nsew")
        self.chat_frame.columnconfigure(0, weight=1)
        self.chat_frame.rowconfigure(0, weight=1)

        self.chat = tk.Text(
            self.chat_frame,
            wrap="word",
            background=colors["background"],
            foreground=colors["text"],
            insertbackground=colors["accent"],
            selectbackground=colors["selection"],
            relief="flat",
            borderwidth=0,
            padx=30,
            pady=12,
            state="disabled",
            cursor="arrow",
            font=fonts["body"],
            spacing1=2,
            spacing2=3,
        )
        self.chat.grid(row=0, column=0, sticky="nsew")
        theme.chat_tags(self.chat, colors, fonts)

        scrollbar = tk.Scrollbar(
            self.chat_frame,
            command=self.chat.yview,
            background=colors["background"],
            troughcolor=colors["background"],
            activebackground=colors["panel_alt"],
            borderwidth=0,
            highlightthickness=0,
        )
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 6))
        self.chat.configure(yscrollcommand=scrollbar.set)

        self.renderer = MarkdownRenderer(self.chat, colors, fonts)

    def _build_welcome(self):
        colors = self.colors
        fonts = self.fonts

        self.welcome = tk.Frame(self.content, background=colors["background"])

        self.welcome_logo = tk.Canvas(
            self.welcome,
            width=104,
            height=104,
            background=colors["background"],
            highlightthickness=0,
        )
        self.welcome_logo.pack(pady=(0, 16))

        self._ring_outer = self.welcome_logo.create_oval(
            10, 10, 94, 94, outline=colors["accent_soft"], width=1
        )
        self.welcome_logo.create_oval(
            24, 24, 80, 80, outline=colors["accent_dim"], width=1
        )
        self.welcome_logo.create_oval(
            44, 44, 60, 60, fill=colors["accent"], outline=""
        )

        self.greeting_var = tk.StringVar(value=greeting())
        self.hero_var = tk.StringVar(value=greeting() + ".")
        self.question_var = tk.StringVar(value="How can I help you today?")

        tk.Label(
            self.welcome,
            textvariable=self.hero_var,
            background=colors["background"],
            foreground=colors["text"],
            font=fonts["hero"],
        ).pack()

        tk.Label(
            self.welcome,
            textvariable=self.question_var,
            background=colors["background"],
            foreground=colors["muted"],
            font=fonts["heading"],
        ).pack(pady=(4, 6))

        tk.Label(
            self.welcome,
            text="Type a message below, or press Speak.",
            background=colors["background"],
            foreground=colors["subtle"],
            font=fonts["small"],
        ).pack(pady=(0, 20))

        grid = tk.Frame(self.welcome, background=colors["background"])
        grid.pack()

        for index, (label, prompt) in enumerate(SUGGESTIONS):
            button = self._button(
                grid,
                text=label + "   \u203a",
                command=lambda value=prompt: self._use_suggestion(value),
                background=colors["panel"],
                foreground=colors["muted"],
                hover=colors["card_hover"],
                font=fonts["body"],
                padx=16,
                pady=12,
                anchor="w",
                width=24,
                justify="left",
            )
            button.grid(
                row=index // 2,
                column=index % 2,
                padx=5,
                pady=5,
                sticky="ew",
            )

        self.welcome.place(relx=0.5, rely=0.46, anchor="center")

    def _build_input(self):
        colors = self.colors
        fonts = self.fonts

        shell = tk.Frame(
            self.center,
            background=colors["card"],
            highlightbackground=colors["border"],
            highlightthickness=1,
        )
        shell.grid(row=3, column=0, sticky="ew", padx=22, pady=(6, 8))
        shell.columnconfigure(0, weight=1)

        self.recording_bar = tk.Frame(
            shell, background=colors["panel_alt"]
        )
        self.recording_bar.grid(row=0, column=0, sticky="ew", padx=1, pady=(1, 0))
        self.recording_bar.grid_remove()

        self.recording_dot = tk.Label(
            self.recording_bar,
            text="\u25cf",
            background=colors["panel_alt"],
            foreground=colors["error"],
            font=fonts["small"],
        )
        self.recording_dot.pack(side="left", padx=(12, 6), pady=7)

        tk.Label(
            self.recording_bar,
            text="Listening\u2026 speak now",
            background=colors["panel_alt"],
            foreground=colors["text"],
            font=fonts["small"],
        ).pack(side="left", pady=7)

        self.recording_stop = self._button(
            self.recording_bar,
            text="Stop",
            command=self.toggle_recording,
            background=colors["error"],
            foreground=colors.get("on_accent", colors["text"]),
            hover=colors["warning"],
            font=fonts["small"],
            padx=10,
            pady=2,
        )
        self.recording_stop.pack(side="right", padx=(0, 8), pady=5)

        self.input = tk.Text(
            shell,
            height=2,
            wrap="word",
            background=colors["card"],
            foreground=colors["text"],
            insertbackground=colors["accent"],
            selectbackground=colors["selection"],
            relief="flat",
            borderwidth=0,
            padx=16,
            pady=12,
            font=fonts["body"],
        )
        self.input.grid(row=1, column=0, sticky="ew")
        self.input.bind("<Return>", self._on_return)
        self.input.bind("<Shift-Return>", self._shift_return)
        self.input.bind("<FocusIn>", self._clear_placeholder)
        self.input.bind("<FocusOut>", self._restore_placeholder)
        self.input.bind("<KeyRelease>", lambda _event: self._sync_send_state())
        self._show_placeholder()

        row = tk.Frame(shell, background=colors["card"])
        row.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 9))

        self.mic_button = self._button(
            row,
            text="\U0001f399  Speak",
            command=self.toggle_recording,
            background=colors["panel_alt"],
            foreground=colors["text"],
            hover=colors["accent_soft"],
            font=fonts["small"],
            padx=12,
            pady=6,
        )
        self.mic_button.pack(side="left")

        self.stop_voice_button = self._button(
            row,
            text="\u25a0  Stop voice",
            command=self.stop_speaking,
            background=colors["panel_alt"],
            foreground=colors["muted"],
            hover=colors["card_hover"],
            font=fonts["small"],
            padx=10,
            pady=6,
        )

        self.voice_toggle = self._button(
            row,
            text="\U0001f50a  Voice on",
            command=self.toggle_voice_output,
            background=colors["card"],
            foreground=colors["muted"],
            hover=colors["panel_alt"],
            font=fonts["small"],
            padx=8,
            pady=6,
        )
        self.voice_toggle.pack(side="right", padx=(6, 4))

        self.stop_button = self._button(
            row,
            text="\u25a0  Stop",
            command=self.stop_current,
            background=colors["error"],
            foreground=colors.get("on_accent", colors["text"]),
            hover=colors["warning"],
            font=fonts["bold"],
            padx=16,
            pady=6,
        )

        self.send_button = self._button(
            row,
            text="Send  \u27a4",
            command=self.send_text,
            background=colors["accent_dim"],
            foreground=colors.get("primary_text", colors["text"]),
            hover=colors["accent"],
            font=fonts["bold"],
            padx=16,
            pady=6,
        )
        self.send_button.pack(side="right")

        self.input_shell = shell

    # ------------------------------------------------------------------
    # activity panel
    # ------------------------------------------------------------------

    def _build_activity(self):
        colors = self.colors
        fonts = self.fonts
        panel = self.activity_panel

        header = tk.Frame(panel, background=colors["panel"], padx=18, pady=18)
        header.pack(fill="x")

        tk.Label(
            header,
            text="Activity",
            background=colors["panel"],
            foreground=colors["text"],
            font=fonts["bold"],
        ).pack(side="left")

        close = self._button(
            header,
            text="\u00d7",
            command=self.toggle_right_panel,
            background=colors["panel"],
            foreground=colors["muted"],
            hover=colors["panel_alt"],
            font=fonts["bold"],
            padx=6,
            pady=1,
        )
        close.pack(side="right")

        tk.Label(
            panel,
            text="Everything runs on this computer.",
            background=colors["panel"],
            foreground=colors["subtle"],
            font=fonts["tiny"],
            wraplength=220,
            justify="left",
        ).pack(anchor="w", padx=18)

        tk.Frame(panel, background=colors["border_soft"], height=1).pack(
            fill="x", padx=18, pady=14
        )

        body = tk.Frame(panel, background=colors["panel"])
        body.pack(fill="x", padx=18)

        self.status_labels = {}
        self.status_dots = {}

        for key, label in (
            ("assistant", "Assistant"),
            ("ai", "AI connection"),
            ("voice", "Voice"),
            ("microphone", "Microphone"),
            ("computer", "Computer control"),
        ):
            row = tk.Frame(body, background=colors["panel"], pady=7)
            row.pack(fill="x")
            row.columnconfigure(1, weight=1)

            dot = self._dot(row, colors["muted"], colors["panel"])
            dot.grid(row=0, column=0, sticky="w", padx=(0, 8))

            tk.Label(
                row,
                text=label,
                background=colors["panel"],
                foreground=colors["muted"],
                font=fonts["small"],
            ).grid(row=0, column=1, sticky="w")

            value = tk.StringVar(value="\u2026")
            tk.Label(
                row,
                textvariable=value,
                background=colors["panel"],
                foreground=colors["text"],
                font=fonts["small"],
            ).grid(row=0, column=2, sticky="e")

            self.status_labels[key] = value
            self.status_dots[key] = dot

        now = tk.Frame(
            panel,
            background=colors["panel_alt"],
            padx=14,
            pady=12,
            highlightbackground=colors["border_soft"],
            highlightthickness=1,
        )
        now.pack(fill="x", padx=18, pady=(22, 10))

        tk.Label(
            now,
            text="NOW",
            background=colors["panel_alt"],
            foreground=colors["subtle"],
            font=fonts["tiny"],
        ).pack(anchor="w")

        self.activity_var = tk.StringVar(value="Ready")
        tk.Label(
            now,
            textvariable=self.activity_var,
            background=colors["panel_alt"],
            foreground=colors["accent"],
            font=fonts["bold"],
            wraplength=200,
            justify="left",
        ).pack(anchor="w", pady=(3, 0))

        self.speaking_button = self._button(
            panel,
            text="Stop voice",
            command=self.stop_speaking,
            background=colors["panel_alt"],
            foreground=colors["text"],
            hover=colors["error"],
            font=fonts["small"],
            pady=6,
        )

        tk.Label(
            panel,
            text=(
                "JARVIS can read your screen only when you ask. "
                "Pictures are deleted after the text is read."
            ),
            background=colors["panel"],
            foreground=colors["subtle"],
            font=fonts["tiny"],
            wraplength=220,
            justify="left",
        ).pack(side="bottom", anchor="w", padx=18, pady=18)

    # ------------------------------------------------------------------
    # theme
    # ------------------------------------------------------------------

    def set_theme(self, name):
        if name not in theme.PALETTES and name not in getattr(
            theme, "PALETTE_ALIASES", {}
        ):
            return

        self.prefs.set("theme", name)
        self.colors = theme.palette(name)
        self._rebuild()

    def _rebuild(self):
        for child in list(self.root.winfo_children()):
            child.destroy()

        self.welcome = None
        self._build()
        self._render_conversation()
        self._refresh_history()
        self._update_voice_toggle()

        if self._status:
            self._apply_status(self._status)

        if self.busy:
            self._begin_busy(self.activity)

        self.input.focus_set()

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

    def _sync_empty_state(self):
        messages = []

        try:
            messages = self.service.messages()
        except Exception:
            messages = []

        if messages:
            self.welcome.place_forget()
            self.chat_frame.grid()
        else:
            self.chat_frame.grid_remove()
            self.hero_var.set(greeting() + ".")
            self.welcome.place(relx=0.5, rely=0.46, anchor="center")

    def _render_conversation(self):
        row = self.service.current()
        self._clear_chat()

        if row is not None:
            self.title_var.set(row.get("title", "New conversation"))

            for message in row.get("messages", []):
                self._render_stored(message)

        self._sync_empty_state()
        self.chat.see("end")

    def _render_stored(self, message):
        role = message.get("role")
        text = str(message.get("text", ""))
        source = message.get("source", "text")

        if role == "user":
            self._show_user(text, source)
        elif role == "assistant":
            self._show_assistant(text)
        elif role == "error":
            self._show_error(text)
        elif role == "tool":
            self._render_tool_json(text)
        elif text.strip():
            self._write("\n" + text + "\n", ("system_text",))

    def _render_tool_json(self, text):
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return

        if not isinstance(data, dict):
            return

        self._show_tool_line(
            data.get("tool", "tool"),
            data.get("status", ""),
            data.get("message", ""),
        )

    def _show_user(self, text, source="text"):
        self._sync_empty_state()
        name = "YOU  \u00b7  VOICE" if source == "voice" else "YOU"
        self._write("\n" + name + "\n", ("user_name",))
        self._write(text + "\n", ("user_text",))

    def _show_assistant(self, text):
        self._sync_empty_state()
        self._write("\nJARVIS\n", ("assistant_name",))
        self.chat.configure(state="normal")
        self.renderer.write(text, "assistant_text")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def _show_error(self, text):
        self._sync_empty_state()
        self._write("\nJARVIS \u00b7 problem\n", ("error_name",))
        self._write(str(text).strip() + "\n", ("error_text",))

    def _show_tool_line(self, tool, status, message):
        icon = {
            "ok": "\u2713",
            "error": "\u2715",
            "confirmation_required": "!",
        }.get(status, "\u2022")
        tag = {
            "ok": "tool_ok",
            "error": "tool_error",
            "confirmation_required": "tool_wait",
        }.get(status, "system_text")

        label = tool_label(tool)
        text = str(message or "").strip()
        line = f"{icon}  {label}"

        if text:
            line += f"  \u00b7  {text}" if status == "ok" else f"  \u00b7  {text}"

        self._write("\n" + line + "\n", (tag,))

    # ------------------------------------------------------------------
    # history
    # ------------------------------------------------------------------

    def _refresh_history(self):
        query = self.search_var.get() if hasattr(self, "search_var") else ""
        rows = self.service.store.search(query)

        self._history_rows = rows
        self._history_ids = [row["id"] for row in rows]
        self.history.delete(0, "end")

        for row in rows:
            self.history.insert("end", "   " + str(row.get("title", "Conversation")))

        if rows:
            self.no_history.place_forget()
        else:
            self.no_history.place(relx=0.5, rely=0.35, anchor="center")

        row = self.service.current()

        if row is not None:
            self.title_var.set(row.get("title", "New conversation"))

            try:
                position = self._history_ids.index(self.service.current_id)
                self.history.selection_set(position)
                self.history.see(position)
            except ValueError:
                pass

    def _selected_history_id(self):
        selection = self.history.curselection()

        if not selection:
            return None

        index = selection[0]

        if 0 <= index < len(self._history_ids):
            return self._history_ids[index]

        return None

    def _open_history_menu(self, event):
        index = self.history.nearest(event.y)

        if 0 <= index < len(self._history_ids):
            self.history.selection_clear(0, "end")
            self.history.selection_set(index)
            self.history.activate(index)

        try:
            self.history_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.history_menu.grab_release()

    def _history_selected(self, _event=None):
        if self.busy:
            self._set_activity("Please wait for the current answer")
            self._refresh_history()
            return

        conversation_id = self._selected_history_id()

        if conversation_id is None or conversation_id == self.service.current_id:
            return

        self.service.switch(conversation_id)
        self._render_conversation()
        self._refresh_history()
        self._set_activity("Conversation loaded")

    def new_conversation(self, _event=None):
        if self.busy:
            self._set_activity("Please wait for the current answer")
            return

        self.service.new_conversation()
        self._render_conversation()
        self._refresh_history()
        self._set_activity("Ready")
        self.input.focus_set()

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
            f"Delete \u201c{row.get('title')}\u201d?\nThis cannot be undone.",
            parent=self.root,
        )

        if not confirmed:
            return

        if self.busy:
            self.service.cancel()
            self._end_busy()

        self.service.delete(conversation_id)
        self._render_conversation()
        self._refresh_history()

    # ------------------------------------------------------------------
    # input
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
        if event.state & 0x0001:
            return None

        self.send_text()

        return "break"

    def _shift_return(self, _event=None):
        self.input.insert("insert", "\n")

        return "break"

    def _input_text(self):
        text = self.input.get("1.0", "end-1c").strip()

        return "" if text == PLACEHOLDER else text

    def _sync_send_state(self):
        if self.busy:
            return

        has_text = bool(self._input_text())
        self.send_button.configure(
            state="normal" if has_text else "normal",
            background=self.colors["accent_dim"] if has_text
            else self.colors["panel_alt"],
            foreground=self.colors["text"] if has_text
            else self.colors["muted"],
        )

    def _use_suggestion(self, prompt):
        if self.busy:
            return

        self.input.delete("1.0", "end")
        self.input.configure(foreground=self.colors["text"])
        self._start_message(prompt, "text")

    def send_text(self):
        if self.busy:
            return

        text = self._input_text()

        if not text:
            return

        self.input.delete("1.0", "end")
        self._show_placeholder()
        self._start_message(text, "text")

    def _start_message(self, text, source):
        self._show_user(text, source)
        self._begin_busy("Thinking")
        self.tool_mark = self.service.audit_mark()

        threading.Thread(
            target=self._send_worker, args=(str(text), source), daemon=True
        ).start()

    def _send_worker(self, text, source):
        try:
            self.service.send(text, source=source)
        except Exception as error:
            self.events.put({
                "type": "reply",
                "role": "error",
                "text": f"I could not finish that request. {error}",
                "source": source,
            })

    def _begin_busy(self, activity):
        self.busy = True
        self.activity = activity
        self._set_activity(activity)
        self._set_header("Working\u2026", STATUS_OK)
        self._set_dots("assistant", colors=self.colors["accent"])
        self.send_button.pack_forget()
        self.stop_button.pack(side="right")
        self.mic_button.configure(state="disabled")
        self.thinking_frame.grid()
        self._think_step = 0

    def _end_busy(self):
        self.busy = False
        self._set_header("Ready", STATUS_OK)
        self.stop_button.pack_forget()
        self.send_button.pack(side="right")
        self.mic_button.configure(state="normal")
        self.thinking_frame.grid_remove()
        self._set_activity("Ready")
        self._set_dots("assistant", colors=self.colors["success"])
        self.input.focus_set()

    # ------------------------------------------------------------------
    # voice
    # ------------------------------------------------------------------

    def toggle_recording(self):
        if self.busy:
            self._set_activity("Please wait for the current answer")
            return

        if self.voice.recording:
            self.voice.stop_recording()
            return

        if self.voice.speaking:
            self.voice.stop_speaking()

        if not self.voice.start_recording():
            return

        self._set_recording_ui(True)

    def _set_recording_ui(self, on):
        colors = self.colors

        if on:
            self.recording_bar.grid()
            self.mic_button.configure(
                text="\u25a0  Stop",
                background=colors["error"],
                foreground=colors.get("on_accent", colors["text"]),
            )
            self._set_activity("Listening")
            self._set_header("Listening\u2026", STATUS_OK)
            self._set_dots("microphone", colors=colors["accent"])
        else:
            self.recording_bar.grid_remove()
            self.mic_button.configure(
                text="\U0001f399  Speak",
                background=colors["panel_alt"],
                foreground=colors["text"],
            )
            self.recording_dot.configure(foreground=colors["error"])
            self._set_activity("Ready" if not self.busy else "Working")
            self._set_header("Ready" if not self.busy else "Working\u2026", STATUS_OK)
            self._set_dots(
                "microphone",
                colors=colors["success"] if self._mic_ready() else colors["muted"],
            )

    def _mic_ready(self):
        mic = self._status.get("microphone") or ""
        return bool(mic)

    def stop_current(self):
        if self.voice.recording:
            self.voice.stop_recording()
            return

        if self.voice.speaking:
            self.voice.stop_speaking()
            self._set_activity("Voice stopped")
            return

        if self.busy:
            self.service.cancel()
            self._set_activity("Stopping")
            self._end_busy()

    def stop_speaking(self):
        if self.voice.stop_speaking():
            self._set_activity("Voice stopped")

    def toggle_voice_output(self):
        if self.prefs.allows_voice_output():
            self.prefs.set("voice_mode", "text")
        else:
            self.prefs.set("voice_mode", "text_voice")

        self._update_voice_toggle()

    def _update_voice_toggle(self):
        if self.prefs.allows_voice_output():
            self.voice_toggle.configure(text="\U0001f50a  Voice on")
        else:
            self.voice_toggle.configure(text="\U0001f507  Voice off")

    def _can_listen(self):
        return not (self.busy or self.voice.recording or self.voice.speaking)

    def _start_wake(self):
        if self.wake.start():
            self._set_activity("Wake word listening on")

    def _stop_wake(self):
        if self.wake.stop():
            self._set_activity("Wake word listening off")

    # ------------------------------------------------------------------
    # events and animation
    # ------------------------------------------------------------------

    def _escape(self):
        if self.voice.recording:
            self.voice.stop_recording()
        elif self.voice.speaking:
            self.voice.stop_speaking()
        elif self.busy:
            self.stop_current()

    def _set_activity(self, text):
        self.activity = text
        self.activity_var.set(text)

    def _set_header(self, text, status=STATUS_OK):
        self.header_status.set(text)
        color = self.colors["success"] if status == STATUS_OK else self.colors["error"]
        self.status_dot.configure(foreground=color)

    def _set_dots(self, key, colors=None):
        dot = self.status_dots.get(key)

        if dot is not None:
            dot.configure(foreground=colors or self.colors["muted"])

    def _poll(self):
        if self._closed:
            return

        if hasattr(self, "critical_events"):
            while True:
                try:
                    event = self.critical_events.get_nowait()
                except queue.Empty:
                    break
                self._handle_event(event)
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break

            self._handle_event(event)

        if self.busy and self.prefs.get("animations", True):
            self.tool_mark = self._collect_tools(self.tool_mark)
            self._think_step = (self._think_step + 1) % 4
            self.thinking.configure(
                text="\u25cf Thinking" + "." * self._think_step
            )

        if self.voice.recording and self.prefs.get("animations", True):
            self._mic_pulse = not self._mic_pulse
            self.recording_dot.configure(
                foreground=self.colors.get("on_accent", self.colors["text"]) if self._mic_pulse
                else self.colors["error"]
            )

        self.root.after(80, self._poll)

    def _is_duplicate_event(self, event):
        """True when this event id was already handled in this session."""

        event_id = event.get("event_id") if isinstance(event, dict) else None
        if not isinstance(event_id, str) or not event_id:
            return False
        seen = getattr(self, "_seen_event_ids", None)
        if seen is None:
            seen = self._seen_event_ids = EventDeduplicator()
        if seen.is_duplicate(event_id):
            return True
        saarthi = getattr(getattr(self, "service", None), "saarthi", None)
        if saarthi is not None:
            try:
                saarthi.acknowledge_event(event_id)
            except Exception:
                pass
        return False

    def _handle_event(self, event):
        if self._is_duplicate_event(event):
            return
        kind = event.get("type")

        if kind == "reply":
            self._on_reply(event)
        elif kind == "stopped":
            self._set_activity("Stopped")
            self._end_busy()
        elif kind == "speech":
            self._on_speech(event)
        elif kind == "voice_error":
            self._show_error(event.get("message", "Voice failed."))
            self._end_busy()
            self._set_recording_ui(False)
        elif kind == "recording":
            self._set_recording_ui(bool(event.get("on")))
        elif kind == "recording_cancelled":
            self._set_activity("Recording cancelled")
            self._set_recording_ui(False)
        elif kind == "speaking":
            self._set_speaking_ui(bool(event.get("on")))
        elif kind == "activity":
            self.activity_var.set(event.get("text", "Ready"))
        elif kind == "wake":
            if self._can_listen():
                self._set_activity("Wake word heard")
                self.toggle_recording()
        elif kind == "wake_error":
            self.prefs.set("wake_word", False)
            self._set_activity("Wake word unavailable")
            self._show_error(event.get("message", "Wake word failed."))
        elif kind == "status":
            self._apply_status(event.get("data", {}))

    def _set_speaking_ui(self, on):
        if on:
            self.stop_voice_button.pack(side="left", padx=(6, 0))
            self._set_activity("Speaking")
            self._set_header("Speaking\u2026", STATUS_OK)
            self.speaking_button.pack(fill="x", pady=(0, 2))
            self._set_dots("voice", colors=self.colors["accent"])
        else:
            self.stop_voice_button.pack_forget()
            self.speaking_button.pack_forget()
            self._set_activity("Ready" if not self.busy else "Working")
            self._set_header("Ready" if not self.busy else "Working\u2026", STATUS_OK)
            self._set_dots(
                "voice",
                colors=self.colors["success"] if self._voice_ready()
                else self.colors["muted"],
            )

    def _on_reply(self, event):
        source = event.get("source", "text")
        role = event.get("role", "assistant")
        text = str(event.get("text", ""))

        self.tool_mark = self._collect_tools(self.tool_mark)

        if role == "error":
            self._show_error(text)
        else:
            self._show_assistant(text)

        self._end_busy()
        self._refresh_history()

        if role == "assistant" and self.prefs.speaks(source):
            self.voice.speak(text, language=self.service.language())

    def _on_speech(self, event):
        text = " ".join(str(event.get("text", "")).split())

        if not text:
            return

        if self.busy:
            self._set_activity("Still working \u2014 please wait")
            return

        self._set_recording_ui(False)
        self._start_message(text, "voice")

    def _collect_tools(self, mark):
        records = self.service.audit_since(mark)

        for record in records:
            self._show_tool_line(
                record.tool, record.status, record.message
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

        data["computer"] = bool(Settings.COMPUTER_CONTROL_ENABLED)

        self.events.put({"type": "status", "data": data})
        self.status_busy = False

    def _voice_ready(self):
        voice = self._status.get("voice") or {}

        return bool(voice.get("whisper"))

    def _apply_status(self, data):
        self._status = data
        colors = self.colors
        models = data.get("models") or []
        lm_error = data.get("lm_error") or ""

        self.status_labels["assistant"].set(
            "Working" if self.busy else "Ready"
        )
        self._set_dots(
            "assistant",
            colors=colors["accent"] if self.busy else colors["success"],
        )

        connected = not lm_error and bool(models)

        self.status_labels["ai"].set("Connected" if connected else "Disconnected")
        self._set_dots(
            "ai", colors=colors["success"] if connected else colors["error"]
        )

        self.status_labels["voice"].set(
            "Ready" if self._voice_ready() else "Unavailable"
        )
        self._set_dots(
            "voice",
            colors=colors["success"] if self._voice_ready()
            else colors["muted"],
        )

        microphone = data.get("microphone") or ""
        self.status_labels["microphone"].set(
            "Ready" if microphone else "Unavailable"
        )
        self._set_dots(
            "microphone",
            colors=colors["success"] if microphone else colors["muted"],
        )

        computer = bool(data.get("computer"))
        self.status_labels["computer"].set(
            "Available" if computer else "Unavailable"
        )
        self._set_dots(
            "computer",
            colors=colors["success"] if computer else colors["muted"],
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
            self.activity_panel.grid_remove()
            self.activity_toggle.configure(text="\u25e7   Activity")
        else:
            self.activity_panel.grid()
            self.activity_toggle.configure(text="\u2715   Activity")

        self.prefs.set("right_panel", not visible)

    def open_settings(self):
        from app.ui.settings_dialog import SettingsDialog

        SettingsDialog(
            self,
            access_store=getattr(self.service, "folder_access", None),
        )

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

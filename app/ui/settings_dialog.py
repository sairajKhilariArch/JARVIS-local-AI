"""
Settings for the JARVIS desktop application.

Five simple sections. Every control changes a real setting, and technical
file paths stay out of the window. No key or secret is shown.
"""

import threading
import tkinter as tk
from tkinter import ttk

from app.ui import theme
from app.ui.prefs import VOICE_MODES
from app.ui.services import probe_lmstudio
from config.settings import Settings


LANGUAGES = {
    "auto": "Automatic (match my message)",
    "en": "English",
    "hi": "Hindi",
    "mr": "Marathi",
}

PAGES = (
    ("general", "General", "\u2699"),
    ("ai", "AI", "\u2726"),
    ("voice", "Voice", "\u25cf"),
    ("computer", "Computer", "\u2318"),
    ("about", "About", "\u24d8"),
)


class SettingsDialog(tk.Toplevel):

    def __init__(self, app):

        super().__init__(app.root)
        self.app = app
        self.colors = app.colors
        self.fonts = app.fonts

        self.title("JARVIS settings")
        self.geometry("820x650")
        self.minsize(720, 580)
        self.configure(background=self.colors["background"])
        self.transient(app.root)
        self.grab_set()

        self._page = "general"
        self._nav_buttons = {}
        self._pages = {}

        self._build()
        self._show_page("general")

        self.bind("<Escape>", lambda _event: self.destroy())

    # ------------------------------------------------------------------
    # layout
    # ------------------------------------------------------------------

    def _build(self):
        colors = self.colors
        fonts = self.fonts

        header = tk.Frame(
            self, background=self.colors["background"], padx=24, pady=18
        )
        header.pack(fill="x")

        tk.Label(
            header,
            text="Settings",
            background=colors["background"],
            foreground=colors["text"],
            font=fonts["title"],
        ).pack(side="left")

        close = tk.Button(
            header,
            text="\u00d7",
            command=self.destroy,
            background=colors["panel_alt"],
            foreground=colors["muted"],
            activebackground=colors["card_hover"],
            activeforeground=colors["text"],
            relief="flat",
            borderwidth=0,
            font=fonts["bold"],
            padx=10,
            pady=2,
            cursor="hand2",
        )
        close.pack(side="right")

        body = tk.Frame(self, background=colors["background"])
        body.pack(fill="both", expand=True, padx=24, pady=(0, 22))

        nav = tk.Frame(body, background=colors["sidebar"], width=180)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)

        for key, label, icon in PAGES:
            button = tk.Button(
                nav,
                text=f"  {icon}   {label}",
                command=lambda value=key: self._show_page(value),
                background=colors["sidebar"],
                foreground=colors["muted"],
                activebackground=colors["panel_alt"],
                activeforeground=colors["text"],
                relief="flat",
                borderwidth=0,
                anchor="w",
                font=fonts["body"],
                padx=12,
                pady=10,
                cursor="hand2",
            )
            button.pack(fill="x", padx=8, pady=2)
            self._nav_buttons[key] = button

        content = tk.Frame(body, background=colors["background"])
        content.pack(side="left", fill="both", expand=True, padx=(18, 0))

        for key, label, _icon in PAGES:
            frame = self._scrollable(content)
            self._pages[key] = frame

        self._build_general(self._inner("general"))
        self._build_ai(self._inner("ai"))
        self._build_voice(self._inner("voice"))
        self._build_computer(self._inner("computer"))
        self._build_about(self._inner("about"))

    def _scrollable(self, parent):
        colors = self.colors
        outer = tk.Frame(parent, background=colors["background"])
        canvas = tk.Canvas(
            outer, background=colors["background"], highlightthickness=0
        )
        scrollbar = tk.Scrollbar(
            outer,
            command=canvas.yview,
            background=colors["background"],
            troughcolor=colors["background"],
            borderwidth=0,
            highlightthickness=0,
        )
        inner = tk.Frame(canvas, background=colors["background"])

        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        inner.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(window, width=event.width),
        )
        inner.bind(
            "<MouseWheel>",
            lambda event: canvas.yview_scroll(-1 * (event.delta // 120), "units"),
        )

        return outer

    def _inner(self, key):
        outer = self._pages[key]

        for child in outer.winfo_children():
            if isinstance(child, tk.Canvas):
                return child.winfo_children()[0]

        return outer

    def _show_page(self, key):
        colors = self.colors

        for name, frame in self._pages.items():
            if name == key:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()

        for name, button in self._nav_buttons.items():
            if name == key:
                button.configure(
                    background=colors["panel_alt"],
                    foreground=colors["accent"],
                )
            else:
                button.configure(
                    background=colors["sidebar"],
                    foreground=colors["muted"],
                )

        self._page = key

    # ------------------------------------------------------------------
    # section helpers
    # ------------------------------------------------------------------

    def _section(self, parent, title, description=""):
        colors = self.colors
        fonts = self.fonts

        frame = tk.Frame(
            parent,
            background=colors["panel"],
            padx=18,
            pady=14,
            highlightbackground=colors["border_soft"],
            highlightthickness=1,
        )
        frame.pack(fill="x", pady=(0, 12))

        tk.Label(
            frame,
            text=title,
            background=colors["panel"],
            foreground=colors["text"],
            font=fonts["bold"],
            anchor="w",
        ).pack(anchor="w")

        if description:
            tk.Label(
                frame,
                text=description,
                background=colors["panel"],
                foreground=colors["muted"],
                font=fonts["small"],
                wraplength=500,
                justify="left",
                anchor="w",
            ).pack(anchor="w", pady=(3, 8))

        return frame

    def _row(self, parent, label, description=""):
        colors = self.colors
        fonts = self.fonts

        row = tk.Frame(parent, background=colors["panel"])
        row.pack(fill="x", pady=5)

        text = tk.Frame(row, background=colors["panel"])
        text.pack(side="left", fill="x", expand=True)

        tk.Label(
            text,
            text=label,
            background=colors["panel"],
            foreground=colors["text"],
            font=fonts["body"],
            anchor="w",
        ).pack(anchor="w")

        if description:
            tk.Label(
                text,
                text=description,
                background=colors["panel"],
                foreground=colors["muted"],
                font=fonts["tiny"],
                wraplength=380,
                justify="left",
                anchor="w",
            ).pack(anchor="w")

        return row

    def _check(self, parent, label, description, variable, command):
        colors = self.colors

        row = tk.Frame(parent, background=colors["panel"])
        row.pack(fill="x", pady=5)

        ttk.Checkbutton(
            row,
            text=label,
            variable=variable,
            command=command,
            style="JARVIS.TCheckbutton",
        ).pack(anchor="w")

        if description:
            tk.Label(
                row,
                text=description,
                background=colors["panel"],
                foreground=colors["muted"],
                font=self.fonts["tiny"],
                wraplength=500,
                justify="left",
                anchor="w",
            ).pack(anchor="w", padx=24)

    def _combo(self, parent, values, current, command, width=28):
        box = ttk.Combobox(
            parent,
            values=values,
            state="readonly",
            style="JARVIS.TCombobox",
            width=width,
        )
        box.set(current)
        box.bind("<<ComboboxSelected>>", command)
        box.pack(in_=parent, side="right")
        return box

    # ------------------------------------------------------------------
    # General
    # ------------------------------------------------------------------

    def _build_general(self, page):
        colors = self.colors
        fonts = self.fonts

        section = self._section(
            page,
            "Appearance",
            "Make JARVIS look the way you like.",
        )

        row = self._row(section, "Theme", "The window colours.")
        names = list(theme.THEMES)
        self.theme_box = ttk.Combobox(
            row,
            values=[theme.PALETTES[name]["name"] for name in names],
            state="readonly",
            style="JARVIS.TCombobox",
            width=22,
        )
        current = self.app.prefs.get("theme", "cyan")
        self.theme_box.current(names.index(current) if current in names else 0)
        self.theme_box.bind("<<ComboboxSelected>>", self._theme_changed)
        self.theme_box.pack(side="right")

        self.animation_var = tk.BooleanVar(
            value=bool(self.app.prefs.get("animations", True))
        )
        self._check(
            section,
            "Smooth animations",
            "Show small motion while thinking or recording.",
            self.animation_var,
            self._animation_changed,
        )

        section = self._section(
            page,
            "Language",
            "JARVIS can answer in English, Hindi or Marathi.",
        )

        row = self._row(
            section,
            "Reply language",
            "Automatic uses the language of your latest message.",
        )

        stored = self.app.prefs.get("language")
        if stored is None:
            label = (
                LANGUAGES["auto"]
                if Settings.LANGUAGE_AUTO_DETECT
                else LANGUAGES.get(Settings.DEFAULT_REPLY_LANGUAGE, LANGUAGES["auto"])
            )
        else:
            label = LANGUAGES.get(stored, LANGUAGES["auto"])

        self.language_box = ttk.Combobox(
            row,
            values=list(LANGUAGES.values()),
            state="readonly",
            style="JARVIS.TCombobox",
            width=28,
        )
        self.language_box.set(label)
        self.language_box.bind("<<ComboboxSelected>>", self._language_changed)
        self.language_box.pack(side="right")

        section = self._section(
            page,
            "Startup",
            "Choose how the window opens. Saved for the next start.",
        )

        self.sidebar_var = tk.BooleanVar(
            value=bool(self.app.prefs.get("sidebar", True))
        )
        self._check(
            section,
            "Show the conversation sidebar",
            "Hide it for a wider chat area.",
            self.sidebar_var,
            self._sidebar_changed,
        )

        self.panel_var = tk.BooleanVar(
            value=bool(self.app.prefs.get("right_panel", True))
        )
        self._check(
            section,
            "Show the activity panel",
            "See the connection and voice status at a glance.",
            self.panel_var,
            self._panel_changed,
        )

        tk.Label(
            page,
            text="JARVIS keeps all conversations on this computer.",
            background=colors["background"],
            foreground=colors["subtle"],
            font=fonts["tiny"],
        ).pack(anchor="w", pady=(2, 0))

    # ------------------------------------------------------------------
    # AI
    # ------------------------------------------------------------------

    def _build_ai(self, page):
        colors = self.colors
        fonts = self.fonts

        section = self._section(
            page,
            "Local AI model",
            "JARVIS talks to LM Studio on this computer. Nothing is sent to "
            "an online service.",
        )

        self._row(section, "Current model", "Used for new answers.")

        self.model_box = ttk.Combobox(
            section,
            values=[str(Settings.LLM_MODEL)],
            state="readonly",
            style="JARVIS.TCombobox",
            width=32,
        )
        self.model_box.set(str(Settings.LLM_MODEL))
        self.model_box.bind("<<ComboboxSelected>>", self._model_changed)
        self.model_box.pack(anchor="w", pady=(4, 6))

        self.ai_status = tk.StringVar(value="Checking the connection\u2026")
        tk.Label(
            section,
            textvariable=self.ai_status,
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
            wraplength=500,
            justify="left",
        ).pack(anchor="w", pady=(2, 8))

        buttons = tk.Frame(section, background=colors["panel"])
        buttons.pack(anchor="w")

        self.refresh_button = tk.Button(
            buttons,
            text="Refresh models",
            command=self.refresh_models,
            background=colors["accent_dim"],
            foreground=colors["text"],
            activebackground=colors["accent"],
            activeforeground=colors["background"],
            relief="flat",
            borderwidth=0,
            padx=14,
            pady=5,
            cursor="hand2",
            font=fonts["small"],
        )
        self.refresh_button.pack(side="left", padx=(0, 8))

        tk.Button(
            buttons,
            text="Test connection",
            command=self.refresh_models,
            background=colors["panel_alt"],
            foreground=colors["text"],
            activebackground=colors["card_hover"],
            activeforeground=colors["text"],
            relief="flat",
            borderwidth=0,
            padx=14,
            pady=5,
            cursor="hand2",
            font=fonts["small"],
        ).pack(side="left")

        section = self._section(
            page,
            "Connection",
            "LM Studio must be running with a model loaded.",
        )

        self._row(section, "Address", str(Settings.LM_STUDIO_BASE_URL))
        self._row(
            section,
            "How to change it",
            "Edit LM_STUDIO_BASE_URL in config/settings.py, then restart.",
        )

        self.refresh_models()

    # ------------------------------------------------------------------
    # Voice
    # ------------------------------------------------------------------

    def _build_voice(self, page):
        colors = self.colors
        fonts = self.fonts

        section = self._section(
            page,
            "Voice",
            "Speak to JARVIS and hear its answers. Speech runs on this computer.",
        )

        try:
            status = self.app.voice.status()
        except Exception:
            status = {}

        recognition = "Ready" if status.get("whisper") else "Unavailable"
        output = "Ready" if status.get("piper") else "Unavailable"

        self._row(section, "Speech recognition", recognition)
        self._row(section, "Spoken answers", output)

        row = self._row(
            section,
            "Microphone",
            "Choose the microphone JARVIS should listen to.",
        )

        self.microphones = []
        self.mic_box = ttk.Combobox(
            row,
            values=["Default microphone"],
            state="readonly",
            style="JARVIS.TCombobox",
            width=28,
        )
        self.mic_box.current(0)
        self.mic_box.bind("<<ComboboxSelected>>", self._mic_changed)
        self.mic_box.pack(side="right")

        tk.Button(
            section,
            text="Refresh microphones",
            command=self.load_microphones,
            background=colors["panel_alt"],
            foreground=colors["text"],
            activebackground=colors["card_hover"],
            activeforeground=colors["text"],
            relief="flat",
            borderwidth=0,
            padx=12,
            pady=4,
            cursor="hand2",
            font=fonts["small"],
        ).pack(anchor="w", pady=(4, 0))

        section = self._section(
            page,
            "Output",
            "Choose when JARVIS speaks its answers.",
        )

        row = self._row(section, "Voice output", "Text always stays in the chat.")
        self.mode_box = ttk.Combobox(
            row,
            values=list(VOICE_MODES.values()),
            state="readonly",
            style="JARVIS.TCombobox",
            width=26,
        )
        self.mode_box.set(VOICE_MODES[self.app.prefs.voice_mode])
        self.mode_box.bind("<<ComboboxSelected>>", self._mode_changed)
        self.mode_box.pack(side="right")

        self.wake_var = tk.BooleanVar(
            value=bool(self.app.prefs.get("wake_word"))
        )
        self._check(
            section,
            "Listen for \u201cHey Jarvis\u201d",
            "When on, you can start talking without pressing Speak.",
            self.wake_var,
            self._wake_changed,
        )

        tk.Button(
            section,
            text="Test voice",
            command=self.test_voice,
            background=colors["panel_alt"],
            foreground=colors["text"],
            activebackground=colors["card_hover"],
            activeforeground=colors["text"],
            relief="flat",
            borderwidth=0,
            padx=12,
            pady=5,
            cursor="hand2",
            font=fonts["small"],
        ).pack(anchor="w", pady=(8, 0))

        self.load_microphones()

    # ------------------------------------------------------------------
    # Computer control
    # ------------------------------------------------------------------

    def _build_computer(self, page):
        colors = self.colors
        fonts = self.fonts

        section = self._section(
            page,
            "Computer control",
            "Let JARVIS use the mouse, keyboard, applications and screen. "
            "Changes to the two permission switches apply after a restart.",
        )

        self.control_var = tk.BooleanVar(
            value=bool(Settings.COMPUTER_CONTROL_ENABLED)
        )
        self._check(
            section,
            "Allow computer control",
            "Mouse, keyboard and application windows.",
            self.control_var,
            self._control_changed,
        )

        self.screen_var = tk.BooleanVar(
            value=bool(Settings.SCREEN_CAPTURE_ENABLED)
        )
        self._check(
            section,
            "Allow screen reading",
            "JARVIS takes one picture only when you ask, reads the text, "
            "then deletes the picture.",
            self.screen_var,
            self._screen_changed,
        )

        self.confirm_var = tk.BooleanVar(
            value=bool(Settings.TOOL_CONFIRM_DESTRUCTIVE)
        )
        self._check(
            section,
            "Ask before a risky action",
            "Shortcuts that can close a window or lock the computer need "
            "your confirmation.",
            self.confirm_var,
            self._confirm_changed,
        )

        tk.Label(
            page,
            text=(
                "JARVIS never runs shell commands, PowerShell or code from "
                "the model. Only registered tools can run."
            ),
            background=colors["background"],
            foreground=colors["subtle"],
            font=fonts["tiny"],
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(2, 0))

    # ------------------------------------------------------------------
    # About
    # ------------------------------------------------------------------

    def _build_about(self, page):
        colors = self.colors
        fonts = self.fonts

        section = self._section(page, "JARVIS")

        tk.Label(
            section,
            text=f"Version 1.0",
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
        ).pack(anchor="w", pady=(0, 8))

        tk.Label(
            section,
            text=(
                "A local personal assistant for Windows. It can talk, listen, "
                "control applications and help with code, using a model that "
                "runs on this computer."
            ),
            background=colors["panel"],
            foreground=colors["text"],
            font=fonts["body"],
            wraplength=500,
            justify="left",
        ).pack(anchor="w")

        section = self._section(page, "Privacy")

        tk.Label(
            section,
            text=(
                "Conversations, preferences and backups stay in this project "
                "folder. Weather and web answers use the internet only when "
                "you ask for them."
            ),
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
            wraplength=500,
            justify="left",
        ).pack(anchor="w")

        section = self._section(page, "Keyboard shortcuts")

        for keys, action in (
            ("Ctrl + N", "New conversation"),
            ("Ctrl + K", "Search conversations"),
            ("Ctrl + ,", "Open settings"),
            ("Enter", "Send a message"),
            ("Shift + Enter", "New line"),
            ("Escape", "Stop recording, speech or an answer"),
        ):
            row = tk.Frame(section, background=colors["panel"])
            row.pack(fill="x", pady=2)

            tk.Label(
                row,
                text=keys,
                width=16,
                anchor="w",
                background=colors["panel"],
                foreground=colors["text"],
                font=fonts["small"],
            ).pack(side="left")

            tk.Label(
                row,
                text=action,
                anchor="w",
                background=colors["panel"],
                foreground=colors["muted"],
                font=fonts["small"],
            ).pack(side="left")

        tk.Button(
            page,
            text="Close settings",
            command=self.destroy,
            background=self.colors["accent_dim"],
            foreground=self.colors["text"],
            activebackground=self.colors["accent"],
            activeforeground=self.colors["background"],
            relief="flat",
            borderwidth=0,
            padx=16,
            pady=6,
            cursor="hand2",
            font=fonts["bold"],
        ).pack(anchor="w", pady=(8, 0))

    # ------------------------------------------------------------------
    # callbacks
    # ------------------------------------------------------------------

    def _theme_changed(self, _event=None):
        names = list(theme.THEMES)
        index = self.theme_box.current()

        if not 0 <= index < len(names):
            return

        name = names[index]
        self.app.prefs.set("theme", name)

        # Rebuilding the main window also rebuilds this dialog's parent.
        self.app.set_theme(name)

    def _animation_changed(self):
        self.app.prefs.set("animations", bool(self.animation_var.get()))

    def _language_changed(self, _event=None):
        label = self.language_box.get()
        code = "auto"

        for key, text in LANGUAGES.items():
            if text == label:
                code = key
                break

        self.app.prefs.set("language", code)
        Settings.LANGUAGE_AUTO_DETECT = code == "auto"

        if code != "auto":
            Settings.DEFAULT_REPLY_LANGUAGE = code

    def _sidebar_changed(self):
        wanted = bool(self.sidebar_var.get())

        if wanted != bool(self.app.prefs.get("sidebar", True)):
            self.app.toggle_sidebar()

    def _panel_changed(self):
        wanted = bool(self.panel_var.get())

        if wanted != bool(self.app.prefs.get("right_panel", True)):
            self.app.toggle_right_panel()

    def _model_changed(self, _event=None):
        model = self.model_box.get().strip()

        if not model:
            return

        Settings.LLM_MODEL = model
        llm = getattr(self.app.service.assistant, "llm", None)

        if llm is not None:
            llm.model = model

        self.ai_status.set(f"New answers will use {model}.")

    def refresh_models(self):
        self.ai_status.set("Checking LM Studio\u2026")

        def worker():
            models, error = probe_lmstudio()
            self.after(0, lambda: self._models_ready(models, error))

        threading.Thread(target=worker, daemon=True).start()

    def _models_ready(self, models, error):
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return

        if error:
            self.ai_status.set(
                "LM Studio is not reachable. Start LM Studio and load a model."
            )
            return

        if not models:
            self.ai_status.set("Connected, but no model is loaded.")
            return

        self.model_box.configure(values=models)

        if Settings.LLM_MODEL not in models:
            self.model_box.set(models[0])
            self._model_changed()

        self.ai_status.set("Connected. Choose a model above.")

    def load_microphones(self):
        def worker():
            rows = []
            error = ""

            try:
                import sounddevice as sd

                for index, info in enumerate(sd.query_devices()):
                    if info.get("max_input_channels", 0) > 0:
                        rows.append(f"{index}: {info.get('name', 'Input')}")
            except Exception as problem:
                error = str(problem)

            self.after(0, lambda: self._set_microphones(rows, error))

        threading.Thread(target=worker, daemon=True).start()

    def _set_microphones(self, rows, error):
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return

        self.microphones = rows
        self.mic_box.configure(values=["Default microphone"] + rows)

        saved = Settings.VOICE_INPUT_DEVICE
        position = 0

        if isinstance(saved, int):
            for index, row in enumerate(rows, start=1):
                if row.startswith(f"{saved}:"):
                    position = index
                    break

        self.mic_box.current(position)

        if error:
            self.mic_box.set("No microphone found")

    def _mic_changed(self, _event=None):
        choice = self.mic_box.current()

        if choice <= 0:
            Settings.VOICE_INPUT_DEVICE = None
            self.app.prefs.set("microphone", None)
            return

        try:
            index = int(self.mic_box.get().split(":", 1)[0])
        except ValueError:
            return

        Settings.VOICE_INPUT_DEVICE = index
        self.app.prefs.set("microphone", index)

    def _mode_changed(self, _event=None):
        label = self.mode_box.get()

        for code, text in VOICE_MODES.items():
            if text == label:
                self.app.prefs.set("voice_mode", code)
                break

        self.app._update_voice_toggle()

    def _wake_changed(self):
        enabled = bool(self.wake_var.get())
        self.app.prefs.set("wake_word", enabled)

        if enabled:
            self.app._start_wake()
        else:
            self.app._stop_wake()

    def _control_changed(self):
        value = bool(self.control_var.get())
        Settings.COMPUTER_CONTROL_ENABLED = value
        self.app.prefs.set("computer_control", value)
        self.ai_status.set("") if hasattr(self, "ai_status") else None

    def _screen_changed(self):
        value = bool(self.screen_var.get())
        Settings.SCREEN_CAPTURE_ENABLED = value
        self.app.prefs.set("screen_capture", value)

    def _confirm_changed(self):
        value = bool(self.confirm_var.get())
        Settings.TOOL_CONFIRM_DESTRUCTIVE = value
        self.app.prefs.set("confirm_destructive", value)

        executor = getattr(
            getattr(self.app.service.assistant, "tool_system", None),
            "executor",
            None,
        )

        if executor is not None:
            executor.confirm_destructive = value

    def test_voice(self):
        self.app.voice.speak("This is the JARVIS voice test.")

"""
Settings panel for the JARVIS desktop application.

The panel shows real configuration values, tests the LM Studio connection,
lists real microphones, and changes only interface preferences and the
existing safety switches. No key or secret is shown.
"""

import threading
import tkinter as tk
from tkinter import ttk

from app.ui import theme
from app.ui.prefs import VOICE_MODES
from app.ui.services import probe_lmstudio
from config.settings import Settings


class SettingsDialog(tk.Toplevel):

    def __init__(self, app):

        super().__init__(app.root)
        self.app = app
        self.colors = app.colors
        self.fonts = app.fonts

        self.title("JARVIS settings")
        self.geometry("720x640")
        self.minsize(640, 560)
        self.configure(background=self.colors["background"])
        self.transient(app.root)

        self._build()

    # ------------------------------------------------------------------

    def _section(self, parent, title):
        frame = tk.Frame(
            parent, background=self.colors["panel"], padx=14, pady=10
        )
        frame.pack(fill="x", pady=6)

        tk.Label(
            frame,
            text=title,
            background=self.colors["panel"],
            foreground=self.colors["accent"],
            font=self.fonts["bold"],
        ).pack(anchor="w", pady=(0, 4))

        return frame

    def _row(self, parent, label, value):
        row = tk.Frame(parent, background=self.colors["panel"])
        row.pack(fill="x", pady=2)

        tk.Label(
            row,
            text=label,
            width=22,
            anchor="w",
            background=self.colors["panel"],
            foreground=self.colors["muted"],
            font=self.fonts["small"],
        ).pack(side="left")

        tk.Label(
            row,
            text=value,
            anchor="w",
            background=self.colors["panel"],
            foreground=self.colors["text"],
            font=self.fonts["body"],
        ).pack(side="left", fill="x", expand=True)

    def _build(self):
        colors = self.colors
        fonts = self.fonts

        header = tk.Frame(self, background=colors["background"], pady=10)
        header.pack(fill="x", padx=16)

        tk.Label(
            header,
            text="Settings",
            background=colors["background"],
            foreground=colors["text"],
            font=fonts["title"],
        ).pack(side="left")

        tk.Button(
            header,
            text="Close",
            command=self.destroy,
            background=colors["panel_alt"],
            foreground=colors["text"],
            relief="flat",
            padx=12,
            pady=4,
            cursor="hand2",
        ).pack(side="right")

        body = tk.Frame(self, background=colors["background"])
        body.pack(fill="both", expand=True, padx=16, pady=(0, 16))

        # AI ---------------------------------------------------------
        ai = self._section(body, "AI model")

        self._row(ai, "Provider", "LM Studio")
        self._row(ai, "Configured model", str(Settings.LLM_MODEL))
        self._row(ai, "Server address", str(Settings.LM_STUDIO_BASE_URL))

        self.ai_status = tk.StringVar(value="Not tested")
        tk.Label(
            ai,
            textvariable=self.ai_status,
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
            wraplength=620,
            justify="left",
        ).pack(anchor="w", pady=(4, 4))

        tk.Button(
            ai,
            text="Test connection",
            command=self.test_connection,
            background=colors["accent_dim"],
            foreground=colors["text"],
            relief="flat",
            padx=12,
            pady=4,
            cursor="hand2",
        ).pack(anchor="w")

        # Voice ------------------------------------------------------
        voice = self._section(body, "Voice")

        mic_row = tk.Frame(voice, background=colors["panel"])
        mic_row.pack(fill="x", pady=2)

        tk.Label(
            mic_row,
            text="Microphone",
            width=22,
            anchor="w",
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
        ).pack(side="left")

        self.microphones = []
        self.mic_box = ttk.Combobox(
            mic_row,
            values=["Default microphone"],
            state="readonly",
            style="JARVIS.TCombobox",
            width=34,
        )
        self.mic_box.current(0)
        self.mic_box.bind("<<ComboboxSelected>>", self._mic_changed)
        self.mic_box.pack(side="left")

        tk.Button(
            mic_row,
            text="Refresh",
            command=self.load_microphones,
            background=colors["panel_alt"],
            foreground=colors["text"],
            relief="flat",
            padx=8,
            cursor="hand2",
        ).pack(side="left", padx=6)

        mode_row = tk.Frame(voice, background=colors["panel"])
        mode_row.pack(fill="x", pady=2)

        tk.Label(
            mode_row,
            text="Output",
            width=22,
            anchor="w",
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
        ).pack(side="left")

        self.mode_box = ttk.Combobox(
            mode_row,
            values=list(VOICE_MODES.values()),
            state="readonly",
            style="JARVIS.TCombobox",
            width=24,
        )
        self.mode_box.set(VOICE_MODES[self.app.prefs.voice_mode])
        self.mode_box.bind("<<ComboboxSelected>>", self._mode_changed)
        self.mode_box.pack(side="left")

        self.wake_var = tk.BooleanVar(value=bool(self.app.prefs.get("wake_word")))
        ttk.Checkbutton(
            voice,
            text="Listen for 'Hey Jarvis' in the background",
            variable=self.wake_var,
            command=self._wake_changed,
            style="JARVIS.TCheckbutton",
        ).pack(anchor="w", pady=(6, 2))

        self._row(voice, "Whisper model", str(Settings.WHISPER_MODEL_PATH))
        self._row(voice, "Piper voice", str(Settings.PIPER_MODEL_PATH))

        # Computer control -------------------------------------------
        control = self._section(body, "Computer control")

        self.control_var = tk.BooleanVar(
            value=bool(Settings.COMPUTER_CONTROL_ENABLED)
        )
        ttk.Checkbutton(
            control,
            text="Allow mouse, keyboard and application tools (restart needed)",
            variable=self.control_var,
            command=self._control_changed,
            style="JARVIS.TCheckbutton",
        ).pack(anchor="w")

        self.screen_var = tk.BooleanVar(
            value=bool(Settings.SCREEN_CAPTURE_ENABLED)
        )
        ttk.Checkbutton(
            control,
            text="Allow screen capture and OCR (restart needed)",
            variable=self.screen_var,
            command=self._screen_changed,
            style="JARVIS.TCheckbutton",
        ).pack(anchor="w")

        self.confirm_var = tk.BooleanVar(
            value=bool(Settings.TOOL_CONFIRM_DESTRUCTIVE)
        )
        ttk.Checkbutton(
            control,
            text="Ask for confirmation before a destructive tool",
            variable=self.confirm_var,
            command=self._confirm_changed,
            style="JARVIS.TCheckbutton",
        ).pack(anchor="w")

        # Appearance -------------------------------------------------
        look = self._section(body, "Appearance")

        theme_row = tk.Frame(look, background=colors["panel"])
        theme_row.pack(fill="x", pady=2)

        tk.Label(
            theme_row,
            text="Theme",
            width=22,
            anchor="w",
            background=colors["panel"],
            foreground=colors["muted"],
            font=fonts["small"],
        ).pack(side="left")

        self.theme_box = ttk.Combobox(
            theme_row,
            values=[theme.PALETTES[name]["name"] for name in theme.THEMES],
            state="readonly",
            style="JARVIS.TCombobox",
            width=20,
        )
        current_theme = self.app.prefs.get("theme", "cyan")
        names = list(theme.THEMES)
        self.theme_box.current(
            names.index(current_theme) if current_theme in names else 0
        )
        self.theme_box.bind("<<ComboboxSelected>>", self._theme_changed)
        self.theme_box.pack(side="left")

        self.animation_var = tk.BooleanVar(
            value=bool(self.app.prefs.get("animations", True))
        )
        ttk.Checkbutton(
            look,
            text="Recording and thinking animations",
            variable=self.animation_var,
            command=self._animation_changed,
            style="JARVIS.TCheckbutton",
        ).pack(anchor="w", pady=(6, 0))

        tk.Button(
            body,
            text="Test voice",
            command=self.test_voice,
            background=colors["panel_alt"],
            foreground=colors["text"],
            relief="flat",
            padx=12,
            pady=5,
            cursor="hand2",
        ).pack(anchor="w", pady=(4, 0))

        self.load_microphones()

    # ------------------------------------------------------------------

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
        if not self.winfo_exists():
            return

        self.microphones = rows
        self.mic_box.configure(values=["Default microphone"] + rows)
        self.mic_box.current(0)

        if error:
            self.ai_status.set(f"Microphone list failed: {error}")

    def _mic_changed(self, _event=None):
        choice = self.mic_box.current()

        if choice <= 0:
            Settings.VOICE_INPUT_DEVICE = None
            return

        Settings.VOICE_INPUT_DEVICE = int(self.mic_box.get().split(":", 1)[0])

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
        Settings.COMPUTER_CONTROL_ENABLED = bool(self.control_var.get())

    def _screen_changed(self):
        Settings.SCREEN_CAPTURE_ENABLED = bool(self.screen_var.get())

    def _confirm_changed(self):
        value = bool(self.confirm_var.get())
        Settings.TOOL_CONFIRM_DESTRUCTIVE = value

        executor = getattr(
            getattr(self.app.service.assistant, "tool_system", None),
            "executor",
            None,
        )

        if executor is not None:
            executor.confirm_destructive = value

    def _theme_changed(self, _event=None):
        index = self.theme_box.current()
        names = list(theme.THEMES)

        if 0 <= index < len(names):
            self.app.set_theme(names[index])

    def _animation_changed(self):
        self.app.prefs.set("animations", bool(self.animation_var.get()))

    def test_connection(self):
        self.ai_status.set("Checking LM Studio…")

        def worker():
            models, error = probe_lmstudio()
            self.after(0, lambda: self._connection_result(models, error))

        threading.Thread(target=worker, daemon=True).start()

    def _connection_result(self, models, error):
        if not self.winfo_exists():
            return

        if error:
            self.ai_status.set(error)
        elif models:
            self.ai_status.set("Connected. Models: " + ", ".join(models[:5]))
        else:
            self.ai_status.set("Connected, but no model is loaded.")

    def test_voice(self):
        self.app.voice.speak("This is the JARVIS voice test.")

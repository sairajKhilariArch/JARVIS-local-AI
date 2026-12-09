"""
Dark interface theme for the JARVIS desktop application.

Colours and fonts only. No assistant logic lives here.
"""

import tkinter as tk
from tkinter import font as tkfont


PALETTES = {
    "cyan": {
        "name": "Cyan",
        "background": "#05080f",
        "sidebar": "#080d18",
        "panel": "#0b1220",
        "panel_alt": "#0e1728",
        "card": "#101a2c",
        "border": "#1b2a44",
        "text": "#e6f0ff",
        "muted": "#7d8ea8",
        "accent": "#23d3ff",
        "accent_dim": "#0f6f8c",
        "user": "#7fb2ff",
        "assistant": "#23d3ff",
        "success": "#39d98a",
        "warning": "#f2b84b",
        "error": "#ff6b81",
    },
    "blue": {
        "name": "Electric blue",
        "background": "#05070f",
        "sidebar": "#070b17",
        "panel": "#0a1022",
        "panel_alt": "#0d1630",
        "card": "#101b38",
        "border": "#1c2b52",
        "text": "#e8efff",
        "muted": "#7b8bb0",
        "accent": "#5b8cff",
        "accent_dim": "#2f4f9e",
        "user": "#9fb8ff",
        "assistant": "#5b8cff",
        "success": "#39d98a",
        "warning": "#f2b84b",
        "error": "#ff6b81",
    },
}

THEMES = tuple(PALETTES)


def palette(theme="cyan"):
    return dict(PALETTES.get(theme, PALETTES["cyan"]))


def fonts(root):
    """A small, consistent font set built from the Tk default font."""

    base = tkfont.nametofont("TkDefaultFont")
    size = max(10, int(base.cget("size")))

    body = base.copy()
    body.configure(size=size)

    small = base.copy()
    small.configure(size=max(8, size - 1))

    bold = base.copy()
    bold.configure(size=size, weight="bold")

    title = base.copy()
    title.configure(size=size + 8, weight="bold")

    brand = base.copy()
    brand.configure(size=size + 4, weight="bold")

    code = tkfont.nametofont("TkFixedFont").copy()
    code.configure(size=max(9, size - 1))

    return {
        "body": body,
        "small": small,
        "bold": bold,
        "title": title,
        "brand": brand,
        "code": code,
    }


def apply_ttk_style(root, colors):
    """One flat dark style for the few ttk widgets that are used."""

    from tkinter import ttk

    style = ttk.Style(root)

    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(
        "JARVIS.TButton",
        background=colors["panel_alt"],
        foreground=colors["text"],
        bordercolor=colors["border"],
        focuscolor=colors["accent"],
        padding=6,
    )
    style.map(
        "JARVIS.TButton",
        background=[("active", colors["card"]), ("disabled", colors["panel"])],
        foreground=[("disabled", colors["muted"])],
    )
    style.configure(
        "JARVIS.Accent.TButton",
        background=colors["accent_dim"],
        foreground=colors["text"],
        bordercolor=colors["accent"],
        padding=6,
    )
    style.map(
        "JARVIS.Accent.TButton",
        background=[("active", colors["accent"]), ("disabled", colors["panel"])],
    )
    style.configure(
        "JARVIS.TEntry",
        fieldbackground=colors["panel_alt"],
        foreground=colors["text"],
        insertcolor=colors["accent"],
        bordercolor=colors["border"],
        lightcolor=colors["border"],
        darkcolor=colors["border"],
    )
    style.configure(
        "JARVIS.TCombobox",
        fieldbackground=colors["panel_alt"],
        background=colors["panel_alt"],
        foreground=colors["text"],
        arrowcolor=colors["accent"],
        bordercolor=colors["border"],
    )
    style.configure(
        "JARVIS.TCheckbutton",
        background=colors["panel"],
        foreground=colors["text"],
        focuscolor=colors["accent"],
    )
    style.map(
        "JARVIS.TCheckbutton",
        background=[("active", colors["panel"])],
    )
    style.configure(
        "JARVIS.TLabel",
        background=colors["panel"],
        foreground=colors["text"],
    )
    style.configure(
        "JARVIS.Muted.TLabel",
        background=colors["panel"],
        foreground=colors["muted"],
    )
    style.configure(
        "JARVIS.Treeview",
        background=colors["panel_alt"],
        fieldbackground=colors["panel_alt"],
        foreground=colors["text"],
        bordercolor=colors["border"],
        rowheight=26,
    )
    style.map(
        "JARVIS.Treeview",
        background=[("selected", colors["accent_dim"])],
        foreground=[("selected", colors["text"])],
    )
    style.configure(
        "JARVIS.TNotebook",
        background=colors["panel"],
        bordercolor=colors["border"],
    )
    style.configure(
        "JARVIS.TNotebook.Tab",
        background=colors["panel_alt"],
        foreground=colors["muted"],
        padding=(10, 5),
    )
    style.map(
        "JARVIS.TNotebook.Tab",
        background=[("selected", colors["card"])],
        foreground=[("selected", colors["accent"])],
    )

    return style


def chat_tags(text_widget, colors, font_set):
    """Text tags for every message kind and markdown element."""

    text_widget.tag_configure(
        "user_name", font=font_set["bold"], foreground=colors["user"],
        spacing1=10, spacing3=2,
    )
    text_widget.tag_configure(
        "user_text", font=font_set["body"], foreground=colors["text"],
        lmargin1=2, lmargin2=2, spacing3=8,
    )
    text_widget.tag_configure(
        "assistant_name", font=font_set["bold"],
        foreground=colors["accent"], spacing1=10, spacing3=2,
    )
    text_widget.tag_configure(
        "assistant_text", font=font_set["body"], foreground=colors["text"],
        lmargin1=2, lmargin2=2, spacing3=8,
    )
    text_widget.tag_configure(
        "error_text", font=font_set["body"], foreground=colors["error"],
        lmargin1=2, lmargin2=2, spacing3=8,
    )
    text_widget.tag_configure(
        "system_text", font=font_set["small"], foreground=colors["muted"],
        lmargin1=2, lmargin2=2, spacing3=6,
    )
    text_widget.tag_configure(
        "heading", font=font_set["bold"], foreground=colors["text"],
        spacing1=6, spacing3=4,
    )
    text_widget.tag_configure(
        "bold", font=font_set["bold"], foreground=colors["text"],
    )
    text_widget.tag_configure(
        "italic", font=font_set["body"], foreground=colors["muted"],
    )
    text_widget.tag_configure(
        "inline_code", font=font_set["code"], foreground=colors["accent"],
    )
    text_widget.tag_configure(
        "code_block", font=font_set["code"], foreground=colors["text"],
        background=colors["panel_alt"], lmargin1=10, lmargin2=10,
        spacing1=4, spacing3=4,
    )
    text_widget.tag_configure(
        "quote", font=font_set["body"], foreground=colors["muted"],
        lmargin1=16, lmargin2=16,
    )
    text_widget.tag_configure(
        "bullet", font=font_set["body"], foreground=colors["text"],
        lmargin1=14, lmargin2=26,
    )

"""
Light interface theme for the JARVIS desktop application.

Colours and fonts only. No assistant logic lives here. The light palette is
the default; the two dark palettes stay available in Settings.
"""

import tkinter as tk
from tkinter import font as tkfont


PALETTES = {
    "OpenCode": {
        "name": "Studio dark",
        "background": "#24232b",
        "sidebar": "#302e38",
        "panel": "#2c2a34",
        "panel_alt": "#302e38",
        "card": "#393642",
        "card_hover": "#43404e",
        "border": "#514d5a",
        "border_soft": "#3d3947",
        "text": "#f5f3f7",
        "muted": "#a8a4b0",
        "subtle": "#8b8796",
        "accent": "#f2c94c",
        "accent_soft": "#4a3f1e",
        "accent_dim": "#c9a227",
        "user": "#f2c94c",
        "assistant": "#f2c94c",
        "success": "#43b581",
        "warning": "#f2c94c",
        "error": "#e05d5d",
        "selection": "#4a4636",
        "on_accent": "#24232b",
        "primary_text": "#24232b",
        "error_bg": "#3d2426",
        "error_border": "#6b3a3d",
        "error_text": "#f5d7d7",
        "code_keyword": "#7ee787",
        "code_string": "#f2c94c",
        "code_number": "#ff9f68",
        "code_comment": "#8b8796",
    },
    "light": {
        "name": "Light",
        "background": "#f6f7f9",
        "sidebar": "#edf0f4",
        "panel": "#ffffff",
        "panel_alt": "#edf0f4",
        "card": "#ffffff",
        "card_hover": "#e6edf3",
        "border": "#c3cedb",
        "border_soft": "#dbe2ea",
        "text": "#172231",
        "muted": "#4f6076",
        "subtle": "#66788d",
        "accent": "#086a8c",
        "accent_soft": "#d9e9f2",
        "accent_dim": "#0b7fa5",
        "user": "#1d4ed8",
        "assistant": "#086a8c",
        "success": "#15803d",
        "warning": "#b45309",
        "error": "#b91c1c",
        "selection": "#d3e4f4",
        "on_accent": "#ffffff",
        "primary_text": "#ffffff",
        "error_bg": "#fdecec",
        "error_border": "#f0b4b4",
        "error_text": "#7f1d1d",
        "code_keyword": "#15803d",
        "code_string": "#b45309",
        "code_number": "#c2410c",
        "code_comment": "#66788d",
    },
    "cyan": {
        "name": "Midnight cyan",
        "background": "#04070e",
        "sidebar": "#070c16",
        "panel": "#0a1220",
        "panel_alt": "#0d1728",
        "card": "#111c30",
        "card_hover": "#16243c",
        "border": "#1d2d46",
        "border_soft": "#142136",
        "text": "#eaf2ff",
        "muted": "#8a9bb4",
        "subtle": "#5f7189",
        "accent": "#2fd8ff",
        "accent_soft": "#0f3a4d",
        "accent_dim": "#0f6f8c",
        "user": "#8ab8ff",
        "assistant": "#2fd8ff",
        "success": "#3cdb95",
        "warning": "#f4bc55",
        "error": "#ff7186",
        "selection": "#173a52",
        "on_accent": "#04070e",
        "primary_text": "#eaf2ff",
        "error_bg": "#2a1118",
        "error_border": "#5a2230",
        "error_text": "#ffdde4",
        "code_keyword": "#7ee787",
        "code_string": "#f4bc55",
        "code_number": "#ff9f68",
        "code_comment": "#6f8ba8",
    },
    "blue": {
        "name": "Electric blue",
        "background": "#04060d",
        "sidebar": "#070b16",
        "panel": "#0a1022",
        "panel_alt": "#0d1530",
        "card": "#111b39",
        "card_hover": "#17244a",
        "border": "#1e2d54",
        "border_soft": "#151f3a",
        "text": "#eaf0ff",
        "muted": "#8796bb",
        "subtle": "#5d6c92",
        "accent": "#5b8cff",
        "accent_soft": "#16234d",
        "accent_dim": "#2f4f9e",
        "user": "#a9c2ff",
        "assistant": "#5b8cff",
        "success": "#3cdb95",
        "warning": "#f4bc55",
        "error": "#ff7186",
        "selection": "#1b2b58",
        "on_accent": "#04060d",
        "primary_text": "#eaf0ff",
        "error_bg": "#2a1118",
        "error_border": "#5a2230",
        "error_text": "#ffdde4",
        "code_keyword": "#9ee7a8",
        "code_string": "#f4bc55",
        "code_number": "#ffb86b",
        "code_comment": "#7f92b8",
    },
}

THEMES = tuple(PALETTES)

# "studio" is the saved default name from the desktop preferences. The
# palette list keeps the historical "OpenCode" key, so map the alias here.
PALETTE_ALIASES = {"studio": "OpenCode"}


def palette(theme="studio"):
    name = PALETTE_ALIASES.get(theme, theme)
    return dict(PALETTES.get(name, PALETTES["OpenCode"]))


def _family(root, wanted, fallback):
    """A real font family from a short preference list."""

    try:
        families = set(tkfont.families(root))
    except tk.TclError:
        return fallback

    for name in wanted:
        if name in families:
            return name

    return fallback


def fonts(root):
    """One consistent font set, with a modern Windows face when present."""

    base = tkfont.nametofont("TkDefaultFont")
    size = max(10, int(base.cget("size")))
    family = _family(
        root,
        ("Segoe UI", "Segoe UI Variable Text", "Inter", "Helvetica Neue"),
        base.cget("family"),
    )

    def make(delta=0, weight="normal"):
        item = base.copy()
        item.configure(size=max(8, size + delta), family=family, weight=weight)
        return item

    code_family = _family(
        root,
        ("Cascadia Mono", "Consolas", "JetBrains Mono", "Courier New"),
        "Courier",
    )
    code = tkfont.nametofont("TkFixedFont").copy()
    code.configure(size=max(9, size - 1), family=code_family)

    return {
        "tiny": make(-2),
        "small": make(-1),
        "body": make(0),
        "bold": make(0, "bold"),
        "heading": make(3, "bold"),
        "brand": make(6, "bold"),
        "title": make(14, "bold"),
        "hero": make(18, "bold"),
        "code": code,
        "family": family,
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
        foreground=colors.get("primary_text", colors["text"]),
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
        bordercolor=colors["border_soft"],
        lightcolor=colors["border_soft"],
        darkcolor=colors["border_soft"],
        padding=6,
    )
    style.map(
        "JARVIS.TEntry",
        fieldbackground=[("focus", colors["card"])],
        bordercolor=[("focus", colors["accent_dim"])],
    )
    style.configure(
        "JARVIS.TCombobox",
        fieldbackground=colors["panel_alt"],
        background=colors["panel_alt"],
        foreground=colors["text"],
        arrowcolor=colors["accent"],
        bordercolor=colors["border"],
        padding=4,
    )
    style.map(
        "JARVIS.TCombobox",
        fieldbackground=[("readonly", colors["panel_alt"])],
        foreground=[("readonly", colors["text"])],
        background=[("active", colors["card"])],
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
        foreground=[("disabled", colors["muted"])],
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
        "user_name", font=font_set["small"], foreground=colors["user"],
        spacing1=16, spacing3=3,
    )
    text_widget.tag_configure(
        "user_text", font=font_set["body"], foreground=colors["text"],
        background=colors["card"], lmargin1=14, lmargin2=14, rmargin=14,
        spacing1=6, spacing3=10,
    )
    text_widget.tag_configure(
        "assistant_name", font=font_set["small"],
        foreground=colors["accent"], spacing1=16, spacing3=3,
    )
    text_widget.tag_configure(
        "assistant_text", font=font_set["body"], foreground=colors["text"],
        lmargin1=2, lmargin2=2, spacing3=4,
    )
    text_widget.tag_configure(
        "error_name", font=font_set["small"], foreground=colors["error"],
        spacing1=16, spacing3=3,
    )
    text_widget.tag_configure(
        "error_text", font=font_set["body"], foreground=colors["error"],
        background=colors["card"], lmargin1=14, lmargin2=14, rmargin=14,
        spacing1=4, spacing3=10,
    )
    text_widget.tag_configure(
        "system_text", font=font_set["small"], foreground=colors["muted"],
        lmargin1=2, lmargin2=2, spacing1=2, spacing3=6,
    )
    text_widget.tag_configure(
        "heading", font=font_set["heading"], foreground=colors["text"],
        spacing1=10, spacing3=5,
    )
    text_widget.tag_configure(
        "bold", font=font_set["bold"], foreground=colors["text"],
    )
    text_widget.tag_configure(
        "italic", font=font_set["body"], foreground=colors["muted"],
    )
    text_widget.tag_configure(
        "inline_code", font=font_set["code"], foreground=colors["accent"],
        background=colors["panel_alt"],
    )
    text_widget.tag_configure(
        "code_block", font=font_set["code"], foreground=colors["text"],
        background=colors["panel_alt"], lmargin1=14, lmargin2=14, rmargin=14,
        spacing1=2, spacing3=2,
    )
    text_widget.tag_configure(
        "code_keyword", foreground=colors["accent"],
    )
    text_widget.tag_configure(
        "code_string", foreground=colors["success"],
    )
    text_widget.tag_configure(
        "code_comment", foreground=colors["subtle"],
    )
    text_widget.tag_configure(
        "code_number", foreground=colors["warning"],
    )
    text_widget.tag_configure(
        "code_function", foreground=colors["user"],
    )
    text_widget.tag_configure(
        "quote", font=font_set["body"], foreground=colors["muted"],
        lmargin1=18, lmargin2=18,
    )
    text_widget.tag_configure(
        "bullet", font=font_set["body"], foreground=colors["text"],
        lmargin1=14, lmargin2=28, spacing3=2,
    )
    text_widget.tag_configure(
        "paragraph_break", spacing1=4,
    )
    text_widget.tag_configure(
        "tool_ok", font=font_set["small"], foreground=colors["success"],
        lmargin1=4, lmargin2=4, spacing1=6, spacing3=2,
    )
    text_widget.tag_configure(
        "tool_error", font=font_set["small"], foreground=colors["error"],
        lmargin1=4, lmargin2=4, spacing1=6, spacing3=2,
    )
    text_widget.tag_configure(
        "tool_wait", font=font_set["small"], foreground=colors["warning"],
        lmargin1=4, lmargin2=4, spacing1=6, spacing3=2,
    )
    text_widget.tag_configure(
        "tool_detail", font=font_set["tiny"], foreground=colors["subtle"],
        lmargin1=22, lmargin2=22, spacing3=4,
    )

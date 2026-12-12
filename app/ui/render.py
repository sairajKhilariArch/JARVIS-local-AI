"""
Small markdown renderer for the conversation view.

The model answers with simple markdown. This module draws headings, lists,
bold and italic text, inline code and fenced code blocks in a Tk Text widget.
Every code block gets a real Copy button, and common code tokens are
highlighted without a new dependency.
"""

import re
import tkinter as tk


FENCE = re.compile(r"^```([A-Za-z0-9_+-]*)\s*$")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
QUOTE = re.compile(r"^\s*>\s?(.*)$")
INLINE = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)")

TOKEN = re.compile(
    r"(?P<comment>//[^\n]*|#[^\n]*|/\*.*?\*/|<!--.*?-->)"
    r"|(?P<string>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)"
    r"|(?P<number>\b\d+(?:\.\d+)?\b)"
    r"|(?P<word>\b[A-Za-z_][A-Za-z0-9_]*\b)",
    re.DOTALL,
)

KEYWORDS = {
    "python": {
        "and", "as", "assert", "async", "await", "break", "class", "continue",
        "def", "del", "elif", "else", "except", "False", "finally", "for",
        "from", "global", "if", "import", "in", "is", "lambda", "None",
        "nonlocal", "not", "or", "pass", "raise", "return", "True", "try",
        "while", "with", "yield", "self",
    },
    "javascript": {
        "async", "await", "break", "case", "catch", "class", "const",
        "continue", "default", "delete", "do", "else", "export", "extends",
        "false", "finally", "for", "function", "if", "import", "in",
        "instanceof", "let", "new", "null", "of", "return", "static",
        "super", "switch", "this", "throw", "true", "try", "typeof",
        "undefined", "var", "while", "yield",
    },
}

LANGUAGE_ALIASES = {
    "py": "python", "python3": "python",
    "js": "javascript", "jsx": "javascript", "ts": "javascript",
    "tsx": "javascript", "node": "javascript",
}


class MarkdownRenderer:
    """Writes assistant text into a Text widget."""

    def __init__(self, text_widget, colors, font_set):
        self.text = text_widget
        self.colors = colors
        self.fonts = font_set

    # ------------------------------------------------------------------

    def write(self, source, base_tag="assistant_text"):
        text = str(source if source is not None else "")
        lines = text.splitlines()
        index = 0
        first = True

        while index < len(lines):
            line = lines[index]
            fence = FENCE.match(line.strip())

            if fence is not None:
                language = fence.group(1)
                block = []
                index += 1

                while index < len(lines) and not FENCE.match(
                    lines[index].strip()
                ):
                    block.append(lines[index])
                    index += 1

                index += 1
                self._code_block(language, "\n".join(block))
                first = False
                continue

            heading = HEADING.match(line)

            if heading is not None:
                self._line(
                    heading.group(2),
                    ("heading",) + (() if first else ("paragraph_break",)),
                )
                first = False
                index += 1
                continue

            bullet = BULLET.match(line) or NUMBERED.match(line)

            if bullet is not None:
                self._inline("\u2022  " + bullet.group(1), "bullet")
                first = False
                index += 1
                continue

            quote = QUOTE.match(line)

            if quote is not None:
                self._inline(quote.group(1), "quote")
                first = False
                index += 1
                continue

            if line.strip():
                self._inline(line, base_tag)
                first = False
            elif not first:
                self.text.insert("end", "\n", base_tag)

            index += 1

    # ------------------------------------------------------------------

    def _line(self, text, tags):
        self.text.insert("end", text + "\n", tags)

    def _inline(self, line, base_tag):
        parts = INLINE.split(line)

        for part in parts:
            if not part:
                continue

            if part.startswith("`") and part.endswith("`") and len(part) > 1:
                self.text.insert("end", part[1:-1], "inline_code")
            elif part.startswith("**") and part.endswith("**"):
                self.text.insert("end", part[2:-2], "bold")
            elif part.startswith("*") and part.endswith("*") and len(part) > 1:
                self.text.insert("end", part[1:-1], "italic")
            else:
                self.text.insert("end", part, base_tag)

        self.text.insert("end", "\n", base_tag)

    def _copy(self, content, button):
        try:
            self.text.clipboard_clear()
            self.text.clipboard_append(content)
            self.text.update_idletasks()
        except tk.TclError:
            return

        button.configure(text="Copied")
        self.text.after(1200, lambda: self._reset_button(button))

    @staticmethod
    def _reset_button(button):
        try:
            button.configure(text="Copy")
        except tk.TclError:
            pass

    def _code_block(self, language, content):
        colors = self.colors
        fonts = self.fonts

        wrapper = tk.Frame(
            self.text,
            background=colors["panel_alt"],
            highlightbackground=colors["border_soft"],
            highlightthickness=1,
        )

        header = tk.Frame(wrapper, background=colors["panel_alt"], padx=12, pady=5)
        header.pack(fill="x")

        tk.Label(
            header,
            text=(language or "code").upper(),
            background=colors["panel_alt"],
            foreground=colors["muted"],
            font=fonts["tiny"],
        ).pack(side="left")

        button = tk.Button(
            header,
            text="Copy",
            background=colors["card"],
            foreground=colors["muted"],
            activebackground=colors["accent_dim"],
            activeforeground=colors.get("primary_text", colors["text"]),
            relief="flat",
            borderwidth=0,
            font=fonts["tiny"],
            padx=8,
            pady=2,
            cursor="hand2",
        )
        button.configure(command=lambda: self._copy(content, button))
        button.pack(side="right")

        body = tk.Text(
            wrapper,
            height=max(1, min(content.count("\n") + 1, 18)),
            wrap="none",
            background=colors["panel_alt"],
            foreground=colors["text"],
            relief="flat",
            borderwidth=0,
            padx=12,
            pady=6,
            font=fonts["code"],
            cursor="arrow",
        )
        body.pack(fill="x")

        self._highlight(body, language, content)

        body.configure(state="disabled")

        self.text.insert("end", "\n")
        self.text.window_create("end", window=wrapper, padx=2, stretch=1)
        self.text.insert("end", "\n")

    def _highlight(self, widget, language, content):
        """One small, dependency-free syntax highlight pass."""

        widget.tag_configure("keyword", foreground=self.colors["accent"])
        widget.tag_configure("string", foreground=self.colors["success"])
        widget.tag_configure("comment", foreground=self.colors["subtle"])
        widget.tag_configure("number", foreground=self.colors["warning"])
        widget.tag_configure("function", foreground=self.colors["user"])

        name = LANGUAGE_ALIASES.get(
            str(language or "").lower(), str(language or "").lower()
        )
        keywords = KEYWORDS.get(name, set())

        for line in content.splitlines() or [""]:
            position = 0

            for match in TOKEN.finditer(line):
                start, end = match.span()

                if start > position:
                    widget.insert("end", line[position:start])

                token = match.group(0)
                kind = match.lastgroup

                if kind == "word" and token in keywords:
                    tag = "keyword"
                elif kind == "word" and line[end:end + 1] == "(":
                    tag = "function"
                elif kind in ("string", "comment", "number"):
                    tag = kind
                else:
                    tag = None

                if tag:
                    widget.insert("end", token, tag)
                else:
                    widget.insert("end", token)

                position = end

            if position < len(line):
                widget.insert("end", line[position:])

            widget.insert("end", "\n")

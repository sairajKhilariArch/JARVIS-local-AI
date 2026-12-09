"""
Small markdown renderer for the conversation view.

The model answers with simple markdown. This module draws headings, lists,
bold and italic text, inline code and fenced code blocks in a Tk Text widget.
Every code block gets a real Copy button.
"""

import re
import tkinter as tk

from app.ui import theme


FENCE = re.compile(r"^```([A-Za-z0-9_+-]*)\s*$")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
QUOTE = re.compile(r"^\s*>\s?(.*)$")
INLINE = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)")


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
                self._inline("• " + bullet.group(1), "bullet")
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

    def _copy(self, content):
        try:
            self.text.clipboard_clear()
            self.text.clipboard_append(content)
        except tk.TclError:
            pass

    def _code_block(self, language, content):
        header = tk.Frame(
            self.text, background=self.colors["panel_alt"],
            padx=8, pady=3,
        )

        tk.Label(
            header,
            text=(language or "code").upper(),
            background=self.colors["panel_alt"],
            foreground=self.colors["muted"],
            font=self.fonts["small"],
        ).pack(side="left")

        button = tk.Button(
            header,
            text="Copy",
            command=lambda: self._copy(content),
            background=self.colors["card"],
            foreground=self.colors["text"],
            activebackground=self.colors["accent_dim"],
            activeforeground=self.colors["text"],
            relief="flat",
            font=self.fonts["small"],
            padx=8,
            cursor="hand2",
        )
        button.pack(side="right")

        self.text.insert("end", "\n")
        self.text.window_create("end", window=header)
        self.text.insert("end", "\n")
        self.text.insert("end", content.rstrip("\n") + "\n", "code_block")
        self.text.insert("end", "\n")

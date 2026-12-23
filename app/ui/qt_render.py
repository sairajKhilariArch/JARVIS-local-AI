"""
Markdown to HTML for the Qt chat view.

The assistant replies use a small markdown subset. This module turns it into
rich text that QLabel can draw: headings, bold/italic, inline code, lists,
quotes and fenced code blocks with light syntax highlighting. There is no
extra dependency.
"""

import html
import re

from app.ui import design_tokens as _tokens

FENCE = re.compile(r"^```([A-Za-z0-9_+-]*)\s*$")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
NUMBERED = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
QUOTE = re.compile(r"^\s*>\s?(.*)$")
INLINE = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*|\*[^*\n]+\*)")
CODE_TOKEN = re.compile(
    r"(?P<comment>//[^\n]*|#[^\n]*|/\*.*?\*/|<!--.*?-->)"
    r"|(?P<string>\"(?:\\\\.|[^\"\\])*\"|'(?:\\\\.|[^'\\])*'|`(?:\\\\.|[^`\\])*`)"
    r"|(?P<number>\b\d+(?:\.\d+)?\b)"
    r"|(?P<word>\b[A-Za-z_][A-Za-z0-9_]*\b)",
    re.DOTALL,
)

KEYWORDS = {
    "python": {
        "and", "as", "assert", "async", "await", "break", "class",
        "continue", "def", "del", "elif", "else", "except", "False",
        "finally", "for", "from", "global", "if", "import", "in", "is",
        "lambda", "None", "nonlocal", "not", "or", "pass", "raise",
        "return", "True", "try", "while", "with", "yield", "self",
    },
    "javascript": {
        "async", "await", "break", "case", "catch", "class", "const",
        "continue", "default", "delete", "do", "else", "export",
        "extends", "false", "finally", "for", "function", "if", "import",
        "in", "instanceof", "let", "new", "null", "of", "return", "static",
        "super", "switch", "this", "throw", "true", "try", "typeof",
        "undefined", "var", "while", "yield",
    },
}

LANGUAGE_ALIASES = {
    "py": "python",
    "python3": "python",
    "js": "javascript",
    "jsx": "javascript",
    "ts": "javascript",
    "tsx": "javascript",
    "node": "javascript",
}


def _escape(text):
    return html.escape(str(text), quote=True)


def _inline(text, colors, font_family="Segoe UI"):
    """Convert a single line's inline markdown into rich text."""

    pieces = []
    position = 0

    for match in INLINE.finditer(str(text)):
        pieces.append(_escape(text[position:match.start()]))
        token = match.group(1)

        if token.startswith("`") and token.endswith("`"):
            code = token[1:-1]
            pieces.append(
                f'<span style="color:{colors["accent"]};'
                f'background:{colors["panel_alt"]};'
                f'border-radius:4px;padding:0 3px;">{_escape(code)}</span>'
            )
        elif token.startswith("**") and token.endswith("**"):
            pieces.append(f"<b>{_escape(token[2:-2])}</b>")
        else:
            pieces.append(f"<i>{_escape(token[1:-1])}</i>")

        position = match.end()

    pieces.append(_escape(text[position:]))
    return "".join(pieces)


def _highlight_code(code, language, colors):
    """Add light syntax colours to a fenced code block."""

    language = LANGUAGE_ALIASES.get(str(language or "").lower(), "")
    keywords = KEYWORDS.get(language, set())
    keyword_color = colors.get("code_keyword") or "#7ee787"
    string_color = colors.get("code_string") or colors["warning"]
    number_color = colors.get("code_number") or colors["error"]
    comment_color = colors.get("code_comment") or colors["subtle"]

    out = []
    position = 0

    for match in CODE_TOKEN.finditer(str(code)):
        out.append(_escape(code[position:match.start()]))
        kind = match.lastgroup
        value = match.group(0)

        if kind == "comment":
            out.append(
                f'<span style="color:{comment_color};">{_escape(value)}</span>'
            )
        elif kind == "string":
            out.append(
                f'<span style="color:{string_color};">{_escape(value)}</span>'
            )
        elif kind == "number":
            out.append(
                f'<span style="color:{number_color};">{_escape(value)}</span>'
            )
        elif kind == "word" and value in keywords:
            out.append(
                f'<span style="color:{keyword_color};font-weight:bold;">'
                f"{_escape(value)}</span>"
            )
        else:
            out.append(_escape(value))

        position = match.end()

    out.append(_escape(str(code)[position:]))
    return "".join(out)


def _list_html(items, ordered, colors, font_family, code_family):
    tag = "ol" if ordered else "ul"
    style = (
        "margin:4px 0 4px 18px;padding:0;"
        if not ordered
        else "margin:4px 0 4px 20px;padding:0;"
    )
    lines = [f"<{tag} style='{style}'>"]
    for item in items:
        lines.append(f"<li>{_inline(item, colors, font_family)}</li>")
    lines.append(f"</{tag}>")
    return "".join(lines)


def render_markdown(
    text,
    colors,
    font_family="Segoe UI",
    code_family="Cascadia Mono",
):
    """Render assistant markdown into an HTML string for QLabel."""

    source = "" if text is None else str(text)
    lines = source.splitlines()
    output = []
    index = 0
    font_family = font_family or "Segoe UI"
    code_family = code_family or "Cascadia Mono"

    body_font = f'font-family:"{font_family}",sans-serif;'
    code_bg = colors["card_hover"]
    code_border = colors["border"]
    code_fg = colors["text"]

    def paragraph(items):
        text = "<br>".join(_inline(item, colors, font_family) for item in items)
        return f"<div style='{body_font}margin:3px 0;'>{text}</div>"

    while index < len(lines):
        line = lines[index]

        fence = FENCE.match(line.strip())

        if fence is not None:
            language = fence.group(1)
            block = []
            index += 1
            while index < len(lines) and not FENCE.match(lines[index].strip()):
                block.append(lines[index])
                index += 1
            index += 1  # closing fence

            code = "\n".join(block)
            highlighted = _highlight_code(code, language, colors)
            output.append(
                "<pre style='"
                f"background:{code_bg};color:{code_fg};"
                f"border:1px solid {code_border};border-radius:8px;"
                f"padding:10px;margin:6px 0;"
                f"font-family:{code_family},monospace;font-size:{_tokens.FONT_CODE_PX}px;"
                "white-space:pre-wrap;'>"
                f"{highlighted}</pre>"
            )
            continue

        heading = HEADING.match(line)

        if heading is not None:
            level = len(heading.group(1))
            sizes = {
                1: _tokens.FONT_TITLE_PX,
                2: _tokens.FONT_HEADING_PX,
                3: _tokens.FONT_PROSE_PX,
                4: _tokens.FONT_BODY_PX,
                5: _tokens.FONT_SMALL_PX,
                6: _tokens.FONT_SMALL_PX,
            }
            size = sizes.get(level, _tokens.FONT_BODY_PX)
            output.append(
                "<div style="
                f"font-family:'{font_family}',sans-serif;"
                f"font-size:{size}px;font-weight:bold;"
                f"color:{colors['text']};margin:10px 0 4px 0;"
                f"line-height:1.25;'>"
                f"{_inline(heading.group(2), colors, font_family)}</div>"
            )
            index += 1
            continue

        bullet = BULLET.match(line)
        numbered = NUMBERED.match(line)

        if bullet is not None or numbered is not None:
            ordered = numbered is not None
            items = []

            while index < len(lines):
                current = BULLET.match(lines[index])
                current_numbered = NUMBERED.match(lines[index])

                if current is not None and not ordered:
                    items.append(current.group(1))
                    index += 1
                elif current_numbered is not None and ordered:
                    items.append(current_numbered.group(2))
                    index += 1
                else:
                    break

            output.append(
                _list_html(
                    items, ordered, colors, font_family, code_family
                )
            )
            continue

        quote = QUOTE.match(line)

        if quote is not None:
            output.append(
                "<blockquote style="
                f"margin:6px 0;padding:2px 0 2px 10px;"
                f"border-left:3px solid {colors['accent']};"
                f"color:{colors['muted']};{body_font}'>"
                f"{_inline(quote.group(1), colors, font_family)}</blockquote>"
            )
            index += 1
            continue

        if not line.strip():
            index += 1
            continue

        paragraph_lines = [line.strip()]
        index += 1

        while index < len(lines):
            nxt = lines[index]

            if (
                not nxt.strip()
                or FENCE.match(nxt.strip())
                or HEADING.match(nxt)
                or BULLET.match(nxt)
                or NUMBERED.match(nxt)
                or QUOTE.match(nxt)
            ):
                break

            paragraph_lines.append(nxt.strip())
            index += 1

        output.append(paragraph(paragraph_lines))

    return "".join(output) if output else "<div></div>"
"""Helpers for copying chat messages and whole conversations."""

from __future__ import annotations

import re

_CODE_BLOCK = re.compile(r"```[^\n`]*\n(.*?)```", re.DOTALL)


def code_blocks(text):
    """Return the fenced code blocks in a message, joined by a blank line."""

    blocks = []

    for match in _CODE_BLOCK.finditer(str(text or "")):
        block = match.group(1).strip("\n")

        if block.strip():
            blocks.append(block)

    return "\n\n".join(blocks)


def conversation_text(messages):
    """Return a readable transcript of the stored chat messages."""

    lines = []

    for message in messages or []:
        if not isinstance(message, dict):
            continue

        role = str(message.get("role") or "").strip().lower()
        text = str(message.get("text") or "").strip()

        if not text or role == "tool":
            continue

        if role == "user":
            speaker = "YOU"
        elif role == "assistant":
            speaker = "JARVIS"
        elif role == "error":
            speaker = "PROBLEM"
        elif role == "system":
            speaker = "SYSTEM"
        else:
            speaker = role.upper() or "MESSAGE"

        lines.append(f"{speaker}:\n{text}")

    return "\n\n".join(lines).strip()

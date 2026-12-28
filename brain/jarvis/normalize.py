"""Normalize typed and transcribed text."""

import re


FILLERS = (
    "hey jarvis",
    "okay jarvis",
    "ok jarvis",
    "hey",
    "jarvis",
    "please",
    "can you",
    "could you",
    "would you",
    "will you",
)


def normalize(text):
    value = " ".join(str(text or "").lower().strip().split())
    value = re.sub(r"[,!?;:]+", " ", value)
    value = " ".join(value.split())
    value = value.strip(" .\"'")

    changed = True
    while changed:
        changed = False
        for filler in FILLERS:
            if value == filler:
                value = ""
                changed = True
                break
            if value.startswith(filler + " "):
                value = value[len(filler):].strip()
                changed = True
                break
            if value.endswith(" " + filler):
                value = value[: -len(filler)].strip()
                changed = True
                break

    return re.sub(r"\s+", " ", value).strip()

"""Correct known misheard names."""

import difflib
import re


def _known_words(table):
    return {str(key).lower(): str(value).lower() for key, value in table.items()}


def apply_aliases(text, table=None, threshold=0.88):
    value = str(text or "")
    mapping = _known_words(table or {})
    applied = []

    for key in sorted(mapping, key=len, reverse=True):
        pattern = re.compile(r"(?<!\w)" + re.escape(key) + r"(?!\w)", re.IGNORECASE)

        if pattern.search(value):
            value = pattern.sub(mapping[key], value)
            applied.append(f"{key}->{mapping[key]}")

    words = re.findall(r"[A-Za-z][A-Za-z0-9_-]*", value)

    for word in words:
        lowered = word.lower()

        if lowered in mapping:
            continue

        match = difflib.get_close_matches(
            lowered, list(mapping), n=1, cutoff=threshold
        )

        if not match:
            continue

        target = mapping[match[0]]
        value = re.sub(
            r"(?<!\w)" + re.escape(word) + r"(?!\w)",
            target,
            value,
            count=1,
        )
        applied.append(f"{lowered}->{target}")

    return value, applied

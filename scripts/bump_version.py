#!/usr/bin/env python3
"""Bump the app version in version.txt by one patch step.

Run by the post-commit hook, and by hand when needed:
    python scripts/bump_version.py

2.0.0 -> 2.0.1 -> 2.0.2 ...
Patch step only. Major and minor steps stay manual.
The bump is written to version.txt only. It is not committed
by the hook. The next normal commit carries it.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "version.txt"


def read_version():
    text = VERSION_FILE.read_text(encoding="utf-8").strip()
    parts = text.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError(f"Bad version in version.txt: {text!r}")
    return [int(part) for part in parts]


def bump(parts):
    parts[2] += 1
    return ".".join(str(part) for part in parts)


def main():
    old = read_version()
    new = bump(list(old))
    VERSION_FILE.write_text(new + "\n", encoding="utf-8")
    print(f"version {' '.join(map(str, old))} -> {new}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

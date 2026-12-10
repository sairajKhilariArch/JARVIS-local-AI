"""
JARVIS command line for fast file work.

Examples:
    python -m app.cli write notes.txt "hello" --folder Documents
    python -m app.cli edit notes.txt "old text" "new text" --folder Documents
    python -m app.cli append notes.txt "a new line" --folder Documents
    python -m app.cli read notes.txt --folder Documents
    python -m app.cli list Documents

The same path rules apply as in the app: only allowed folders are touched,
existing files are never overwritten by `write`, and edits need the exact
old text unless you append.
"""

import argparse
import sys
from pathlib import Path

from computer_control.file_commands import FileController
from computer_control.files import FileManager, FileAccessError


def _controller():
    return FileController(manager=FileManager())


def main(argv=None):
    parser = argparse.ArgumentParser(prog="jarvis", description="JARVIS file commands")
    parser.add_argument("action", choices=("write", "edit", "append", "read", "list"))
    parser.add_argument("name", nargs="?", help="file or folder name")
    parser.add_argument("text", nargs="?", help="text to write or the old text to edit")
    parser.add_argument("replacement", nargs="?", help="new text for edit")
    parser.add_argument("--folder", default=None, help="folder name or path")
    args = parser.parse_args(argv)

    controller = _controller()

    try:
        if args.action == "write":
            if not args.name or args.text is None:
                parser.error("write needs a name and text")
            print(controller.write_new_file(args.folder, args.name, args.text))
        elif args.action == "edit":
            if not args.name or args.text is None or args.replacement is None:
                parser.error("edit needs a name, old text and new text")
            print(controller.handle(
                f"edit {args.name} replace {args.text} with {args.replacement} "
                f"in {args.folder or 'Documents'}"
            ))
        elif args.action == "append":
            if not args.name or args.text is None:
                parser.error("append needs a name and text")
            print(controller.handle(f"edit {args.name} add {args.text} in {args.folder or 'Documents'}"))
        elif args.action == "read":
            if not args.name:
                parser.error("read needs a file name")
            print(controller.handle(f"read {args.name} in {args.folder or 'Documents'}"))
        elif args.action == "list":
            print(controller.handle(f"list {args.folder or 'Documents'}"))
    except FileAccessError as error:
        print(error)
        return 1
    except OSError as error:
        print(f"I could not finish that: {error}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())

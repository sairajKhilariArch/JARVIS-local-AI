"""
Natural-language file commands with confirmation for risky actions.

Parsing and formatting only. Every file operation goes through
FileManager, which refuses paths outside the allowed folders.
"""

import re
from pathlib import Path

from computer_control.files import FileAccessError, FileManager, known_folder


AFFIRMATIVE = frozenset((
    "yes", "yeah", "yep", "sure", "ok", "okay", "confirm",
    "do it", "go ahead", "please do", "yes please",
))

NEGATIVE = frozenset((
    "no", "nope", "cancel", "stop", "dont", "do not",
    "never mind", "nevermind", "no thanks",
))

# Spoken type -> file extensions it means.
EXTENSIONS = {
    "python": ("py",),
    "py": ("py",),
    "pdf": ("pdf",),
    "text": ("txt",),
    "txt": ("txt",),
    "word": ("docx", "doc"),
    "docx": ("docx",),
    "document": ("docx", "doc", "pdf", "txt"),
    "excel": ("xlsx", "xls"),
    "spreadsheet": ("xlsx", "xls", "csv"),
    "powerpoint": ("pptx", "ppt"),
    "slides": ("pptx", "ppt"),
    "json": ("json",),
    "markdown": ("md",),
    "image": ("png", "jpg", "jpeg", "gif", "bmp"),
    "images": ("png", "jpg", "jpeg", "gif", "bmp"),
    "photo": ("png", "jpg", "jpeg", "gif", "bmp"),
    "photos": ("png", "jpg", "jpeg", "gif", "bmp"),
    "csv": ("csv",),
    "zip": ("zip",),
    "audio": ("mp3", "wav", "flac"),
    "video": ("mp4", "mkv", "avi"),
}

FOLDER_WORDS = ("documents", "downloads", "desktop", "pictures")

IN_FOLDER = re.compile(
    r"\s+(?:in|inside|under|from)\s+(?:my\s+|the\s+)?(.+?)\s*$",
    re.IGNORECASE,
)

SEARCH_PREFIXES = ("find ", "search for ", "search ", "locate ", "look for ")

RENAME_COMMAND = re.compile(
    r"^rename\s+(.+?)\s+(?:to|as)\s+(.+?)\s*[.!?]*$", re.IGNORECASE
)

MOVE_COMMAND = re.compile(
    r"^(?:move|cut)\s+(.+?)\s+(?:to|into|in)\s+(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)

COPY_COMMAND = re.compile(
    r"^copy\s+(.+?)\s+(?:to|into|in)\s+(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)

MKDIR_COMMAND = re.compile(
    r"^(?:create|make|new)\s+(?:a\s+)?(?:new\s+)?folder\s+(?:named|called)?\s*(.+)$",
    re.IGNORECASE,
)

LIST_COMMAND = re.compile(
    r"^(?:list|show|see|display|view|read)\s+(?:me\s+)?(?:all\s+)?"
    r"(?:the\s+)?(?:files|folders|contents|items)"
    r"\s*(?:in|inside|of|under)?\s*(.*)$",
    re.IGNORECASE,
)

LIST_NAMED_FOLDER = re.compile(
    r"^(?:list|show|see)\s+(?:me\s+)?(?:my\s+|the\s+)?(.+?)\s+"
    r"(?:files|folders|contents)\s*[.!?]*$",
    re.IGNORECASE,
)

LIST_SHORT = re.compile(
    r"^(?:list|show|see)\s+(?:me\s+)?(?:my\s+|the\s+)?(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)

LIST_WHATS_IN = re.compile(
    r"^(?:what(?:'s|\s+is)\s+in|what\s+files\s+are\s+in|"
    r"which\s+files\s+are\s+in|what\s+is\s+inside)\s+"
    r"(?:my\s+|the\s+)?(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)

REQUEST_PREFIX = re.compile(
    r"^(?:please\s+|hey\s+jarvis[\s,]*|jarvis[\s,]*)*"
    r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?"
    r"(?:also\s+)?|i\s+want\s+you\s+to\s+|i\s+need\s+you\s+to\s+)?",
    re.IGNORECASE,
)


def strip_request_prefix(text):
    """Remove 'can you', 'please' and the name from a request."""

    return REQUEST_PREFIX.sub("", str(text or "").strip()).strip()

OPEN_COMMAND = re.compile(
    r"^(?:open|show)\s+(?:me\s+)?(?:my\s+|the\s+)?(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)

INFO_PATTERNS = (
    (
        "size",
        re.compile(
            r"^(?:how\s+big\s+is|what(?:'s|\s+is)\s+the\s+size\s+of)\s+(.+?)\s*[.!?]*$",
            re.IGNORECASE,
        ),
    ),
    (
        "modified",
        re.compile(
            r"^when\s+was\s+(.+?)\s+(?:last\s+)?(?:modified|changed|updated)\s*[.!?]*$",
            re.IGNORECASE,
        ),
    ),
    (
        "info",
        re.compile(
            r"^(?:file|folder)\s+(?:info|information|details|metadata)"
            r"\s+(?:for|about|of)\s+(.+?)\s*[.!?]*$",
            re.IGNORECASE,
        ),
    ),
)

VAGUE_NAMES = frozenset((
    "this file", "the file", "it", "this", "this folder", "the folder",
    "that file", "that folder",
))


def format_size(num_bytes):

    if num_bytes is None:
        return "an unknown size"

    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / (1024 ** 3):.1f} GB"

    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / (1024 ** 2):.1f} MB"

    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"

    return f"{num_bytes} bytes"


def _clean(text):
    return str(text).strip(" .!?\"'")


def _split_folder(text):
    """'PDF files in Downloads' -> ('PDF files', 'Downloads')."""

    match = IN_FOLDER.search(text)

    if match is None:
        return text.strip(" .!?"), None

    return text[: match.start()].strip(" .!?"), _clean(match.group(1))


def _parse_search(text):

    lowered = text.strip().lower()
    body = text.strip()

    for prefix in SEARCH_PREFIXES:
        if lowered.startswith(prefix):
            body = body[len(prefix):]
            break

    body, folder = _split_folder(body)
    body = re.sub(r"^(?:me|my|all|the)\s+", "", body, flags=re.IGNORECASE)

    named = re.match(
        r"(?:files?|folders?)\s+(?:named|called)\s+(.+)$", body, re.IGNORECASE
    )

    if named:
        return {
            "action": "search",
            "name": _clean(named.group(1)),
            "folder": folder,
        }

    plural = re.match(r"(.+?)\s+files?$", body, re.IGNORECASE)

    if plural:
        subject = _clean(plural.group(1))
        extensions = EXTENSIONS.get(subject.lower())

        if extensions:
            return {
                "action": "search",
                "extensions": extensions,
                "folder": folder,
            }

        return {"action": "search", "name": subject, "folder": folder}

    if body:
        extensions = EXTENSIONS.get(body.lower())

        if extensions:
            return {
                "action": "search",
                "extensions": extensions,
                "folder": folder,
            }

        return {"action": "search", "name": body, "folder": folder}

    return None


def _parse_list(text):

    message = text.strip()

    match = LIST_COMMAND.match(message)

    if match is not None:
        folder = _clean(match.group(1))
        return {"action": "list", "folder": folder or None}

    match = LIST_WHATS_IN.match(message)

    if match is not None:
        return {"action": "list", "folder": _clean(match.group(1))}

    match = LIST_NAMED_FOLDER.match(message)

    if match is not None:
        return {"action": "list", "folder": _clean(match.group(1))}

    match = LIST_SHORT.match(message)

    if match is not None:
        target = _clean(match.group(1))

        if target.lower().endswith(("folder", "directory")) or known_folder(
            target
        ) is not None:
            return {"action": "list", "folder": target}

    return None


def _parse_mkdir(text):

    match = MKDIR_COMMAND.match(text.strip())

    if match is None:
        return None

    body, folder = _split_folder(match.group(1))
    body = re.sub(r"^(?:named|called)\s+", "", body, flags=re.IGNORECASE)
    body = _clean(body)

    if not body:
        return None

    return {"action": "mkdir", "name": body, "folder": folder}


def _parse_info(text):

    for kind, pattern in INFO_PATTERNS:
        match = pattern.match(text.strip())

        if match is not None:
            return {
                "action": "info",
                "target": _clean(match.group(1)),
                "kind": kind,
            }

    return None


def _parse_open(text):

    match = OPEN_COMMAND.match(text.strip())

    if match is None:
        return None

    target = _clean(match.group(1))

    if not target:
        return None

    suffix = Path(target).suffix
    looks_like_file = bool(suffix) and 2 <= len(suffix) <= 6

    lowered = target.lower()
    looks_like_folder = (
        lowered.endswith(("folder", "directory"))
        or lowered in FOLDER_WORDS
    )

    looks_like_path = "/" in target or "\\" in target

    if not (looks_like_file or looks_like_folder or looks_like_path):
        return None

    return {"action": "open", "target": target, "is_folder": looks_like_folder}


# "read notes.txt in Documents" / "show notes.txt"
READ_COMMAND = re.compile(
    r"^(?:read|show|cat)\s+(?P<name>[^\s/]+\.[A-Za-z0-9]{1,8})"
    r"(?:\s+(?:in|inside|into|under)\s+(?P<folder>"
    r"Documents|Downloads|Desktop|Pictures|Music|Videos"
    r"|Project|Projects|Programming|Programming\s+Folder|Code\s+Folder"
    r"|[A-Za-z]:\[^\s]+|/[^\s]+"
    r"))?\s*[.!?]*$",
    re.IGNORECASE,
)

# "edit notes.txt replace old with new in Documents"
EDIT_COMMAND = re.compile(
    r"^edit\s+(?P<name>[^\s/]+\.[A-Za-z0-9]{1,8})"
    r"(?:\s+(?:in|inside|into|under)\s+(?P<folder>"
    r"Documents|Downloads|Desktop|Pictures|Music|Videos"
    r"|Project|Projects|Programming|Programming\s+Folder|Code\s+Folder"
    r"|[A-Za-z]:\[^\s]+|/[^\s]+"
    r"))?\s*[:;,-]?\s*(?P<instruction>.+)$",
    re.IGNORECASE,
)

def _parse_read(text):
    """A read-file request, or None."""

    match = READ_COMMAND.match(text.strip())

    if match is None:
        return None

    folder = match.group("folder")

    if folder:
        folder = _clean(folder)
    else:
        folder = None
        for known in (
            "Documents", "Downloads", "Desktop", "Pictures", "Music",
            "Videos", "Project", "Projects", "Programming",
        ):
            suffix = f" in {known}"
            if text.strip().lower().endswith(suffix.lower()):
                folder = known
                break

    return {
        "action": "read",
        "name": _clean(match.group("name")),
        "folder": folder,
    }


def _parse_edit(text):
    """An edit request, or None when it does not name a file and an action."""

    match = EDIT_COMMAND.match(text.strip())

    if match is None:
        return None

    instruction = match.group("instruction").strip()

    if not instruction:
        return None

    # The folder may also arrive at the end of the instruction; take it out
    # so the edit itself does not include the folder name.
    folder = match.group("folder")
    if folder:
        folder = _clean(folder)
    else:
        folder = None
        for known in (
            "Documents", "Downloads", "Desktop", "Pictures", "Music",
            "Videos", "Project", "Projects", "Programming",
        ):
            suffix = f" in {known}"
            if instruction.lower().endswith(suffix.lower()):
                instruction = instruction[: -len(suffix)].strip()
                folder = known
                break

    if not folder:
        folder = None

    return {
        "action": "edit",
        "name": _clean(match.group("name")),
        "folder": folder,
        "instruction": instruction,
    }


# "write this to snake.html in Documents" / "save the code as snake.html"
# The folder must be a known folder name or a path, so content like
# "Downloads: hello there" stays part of the text instead of becoming the
# destination. The name has an extension, so this never swallows a sentence
# like "write a poem".
WRITE_COMMAND = re.compile(
    r"^(?P<verb>write|save|put)\s+(?P<content>.+?)\s+"
    r"(?:to|as)\s+(?P<name>[^\s/]+\.[A-Za-z0-9]{1,8})"
    r"(?:\s+(?:in|inside|into|under)\s+"
    r"(?P<folder>"
    r"Documents|Downloads|Desktop|Pictures|Music|Videos"
    r"|Project|Projects|Programming|Programming\s+Folder|Code\s+Folder"
    r"|[A-Za-z]:\\[^\s]+|/[^\s]+"
    r"))?\s*[.!?]*$",
    re.IGNORECASE,
)


# A sentence that only points at a file ("write this file to something.txt")
# is not something the parser can finish; the model handles it instead.
WRITE_WITHOUT_CONTENT = re.compile(
    r"^(?:write|save|put)\s+(?:(?:this|the)\s+)?"
    r"(?:file|code|text)\s+(?:to|as)\s+",
    re.IGNORECASE,
)


def _looks_like_code(content):
    """True when the text clearly contains code or markup."""

    return any(
        marker in content
        for marker in ("<", ">", "{", "}", "import ", "def ", "function ", "=")
    )


def _parse_write(text):
    """A write/save command, or None when there is no content to write."""

    # A sentence that only points at a file ("write this file to something.txt")
    # is not something the parser can finish; the model handles it instead.
    if re.match(
        r"^(?:write|save|put)\s+(?:(?:this|the)\s+)?"
        r"(?:file|code|text)\s+(?:to|as)\s+",
        text.strip(),
        re.IGNORECASE,
    ):
        return None

    match = WRITE_COMMAND.match(text.strip())

    if match is None:
        return None

    content = match.group("content").strip()

    if not content:
        return None

    # Only take over when the user actually supplied text or code. Otherwise
    # the model needs to generate the content, so let the tool path handle it.
    if len(content) < 20 and not _looks_like_code(content):
        return None

    name = _clean(match.group("name"))
    folder = match.group("folder")

    if folder is not None:
        folder = _clean(folder)

    return {"action": "write", "content": content, "name": name, "folder": folder}


OPEN_TYPOS = re.compile(r"^(?:oppen|openn|opeen|opne|ope)\b", re.IGNORECASE)


def parse_file_command(text):
    """A file command description, or None for every other sentence."""

    message = strip_request_prefix(str(text or "").strip())

    if not message:
        return None

    # A common typing slip must not send an open request to the model.
    message = OPEN_TYPOS.sub("open", message)
    lowered = message.lower()

    if lowered.startswith(SEARCH_PREFIXES):
        return _parse_search(message)

    if lowered.startswith((
        "list ", "show ", "see ", "view ", "display ", "read ",
        "what files", "which files", "what's in ", "what is in ",
        "what is inside",
    )):
        listing = _parse_list(message)

        if listing is not None:
            return listing

    if MKDIR_COMMAND.match(message) is not None:
        return _parse_mkdir(message)

    if lowered.startswith("rename "):
        match = RENAME_COMMAND.match(message)

        if match is not None:
            return {
                "action": "rename",
                "source": _clean(match.group(1)),
                "new_name": _clean(match.group(2)),
            }

        return {"action": "rename_missing"}

    if lowered.startswith(("move ", "cut ")):
        match = MOVE_COMMAND.match(message)

        if match is not None:
            return {
                "action": "move",
                "source": _clean(match.group(1)),
                "destination": _clean(match.group(2)),
            }

        return {"action": "move_missing"}

    if lowered.startswith("copy "):
        match = COPY_COMMAND.match(message)

        if match is not None:
            return {
                "action": "copy",
                "source": _clean(match.group(1)),
                "destination": _clean(match.group(2)),
            }

        return {"action": "copy_missing"}

    info = _parse_info(message)

    if info is not None:
        return info

    read = _parse_read(message)

    if read is not None:
        return read

    if lowered.startswith("edit "):
        edit = _parse_edit(message)

        if edit is not None:
            return edit

    if "folder" not in lowered and lowered.startswith(("write ", "save ", "put ")):
        write = _parse_write(message)

        if write is not None:
            return write

    return _parse_open(message)


FILE_ACTION = re.compile(
    r"\b(?:create|make|write|save|put|generate|build)\b", re.IGNORECASE
)
FILE_OBJECT = re.compile(
    r"\b(?:file|files|script|program|game|document|text)\b",
    re.IGNORECASE,
)
FILE_NAME = re.compile(r"[^\s/\\]+\.[A-Za-z0-9]{1,8}\b")


def looks_like_file_request(text):
    """True when a sentence asks to create or save a file.

    The local model may choose the write_file tool for these sentences, so
    the tool pipeline must see them. Normal conversation stays out.
    """

    message = strip_request_prefix(str(text or "").strip())

    if not message or not FILE_ACTION.search(message):
        return False

    if FILE_NAME.search(message):
        return True

    return FILE_OBJECT.search(message) is not None


class FileController:
    def __init__(self, manager=None, access_store=None):
        self.files = (
            manager
            if manager is not None
            else FileManager(access_store=access_store)
        )
        self.pending = None

    # ------------------------------------------------------------------

    def handle(self, text):
        """Reply to a file command, or None for every other sentence."""

        message = str(text or "").strip()

        if not message:
            return None

        if self.pending is not None:
            reply = self._confirmation_reply(message)

            if reply is not None:
                return reply

        command = parse_file_command(message)

        if command is None:
            return None

        try:
            return self._dispatch(command)
        except FileAccessError as error:
            return str(error)
        except OSError:
            return "I could not finish that: permission denied or the file is in use."

    # ------------------------------------------------------------------

    def _dispatch(self, command):

        action = command["action"]

        if action == "search":
            results = self.files.search(
                name=command.get("name"),
                extensions=command.get("extensions"),
                folder=command.get("folder"),
            )
            return self._format_search(results)

        if action == "list":
            listing = self.files.list_directory(command.get("folder"))
            return self._format_list(listing)

        if action == "open":
            path = self._locate(command["target"], command.get("is_folder"))
            result = self.files.open(path)
            return result.message

        if action == "info":
            path = self._locate(command["target"])
            return self._format_info(
                self.files.metadata(path), command.get("kind", "info")
            )

        if action == "read":
            path = self.files.folder_by_name(command.get("folder")) / command["name"]

            if not path.exists():
                raise FileAccessError(f"'{command['name']}' does not exist in {Path(command.get('folder') or 'the default folder').name}.")

            return path.read_text(encoding="utf-8", errors="replace")

        if action == "edit":
            return self._apply_edit(command)

        if action == "write":
            folder = command.get("folder") or self.files.default_folder
            try:
                saved = self.files.save_text(
                    self.files.folder_by_name(folder) / command["name"],
                    command["content"],
                )
            except FileAccessError as error:
                return str(error)
            return (
                f"Saved '{saved.name}' in {saved.parent.name} "
                f"({len(command['content'].encode('utf-8'))} bytes)."
            )

        if action == "mkdir":
            folder = self.files.create_folder(
                command["name"], command.get("folder")
            )
            return f"Created the folder '{folder.name}' in {folder.parent.name}."

        if action == "rename":
            return self._ask_rename(command["source"], command["new_name"])

        if action == "move":
            return self._ask_move(command["source"], command["destination"])

        if action == "copy":
            return self._copy_now(command["source"], command["destination"])

        if action == "rename_missing":
            return (
                "Please tell me both names, like: rename report.txt to "
                "final.txt."
            )

        if action == "move_missing":
            return "Please tell me what to move and where, like: move notes.txt to Downloads."

        if action == "copy_missing":
            return "Please tell me what to copy and where, like: copy notes.txt to Documents."

        return None

    # ------------------------------------------------------------------
    # locating and formatting
    # ------------------------------------------------------------------

    def _locate(self, target, is_folder=False):

        if target.lower() in VAGUE_NAMES:
            raise FileAccessError(
                "Which file or folder do you mean? Please say its name."
            )

        if is_folder:
            return self.files.folder_by_name(target)

        try:
            return self.files.find(target)
        except FileAccessError:
            return self.files.folder_by_name(target)

    @staticmethod
    def _format_search(results):

        if not results:
            return "I could not find any matching files."

        names = ", ".join(path.name for path in results[:5])

        if len(results) > 5:
            names += f", and {len(results) - 5} more"

        count = len(results)
        word = "file" if count == 1 else "files"

        return f"I found {count} matching {word}: {names}."

    @staticmethod
    def _format_list(listing):

        name = listing["path"].name
        folders = listing["folders"]
        files = listing["files"]

        if not folders and not files:
            return f"{name} is empty."

        parts = []

        if folders:
            shown = ", ".join(folders[:5])
            more = "" if len(folders) <= 5 else ", and more"
            parts.append(f"{listing['folder_count']} folders ({shown}{more})")

        if files:
            shown = ", ".join(files[:5])
            more = "" if len(files) <= 5 else ", and more"
            parts.append(f"{listing['file_count']} files ({shown}{more})")

        return f"{name} has " + " and ".join(parts) + "."

    @staticmethod
    def _format_info(info, kind="info"):

        when = info["modified"].strftime("%d %B %Y at %H:%M")

        if info["is_dir"]:
            return f"{info['name']} is a folder, last modified on {when}."

        size = format_size(info["size_bytes"])

        if kind == "size":
            return f"{info['name']} is {size}."

        if kind == "modified":
            return f"{info['name']} was last modified on {when}."

        return f"{info['name']} is {size}, last modified on {when}."

    # ------------------------------------------------------------------
    # actions that need an explicit yes
    # ------------------------------------------------------------------

    def _ask_rename(self, source_name, new_name):

        source = self._locate(source_name)
        target = source.with_name(new_name)

        if target.exists():
            raise FileAccessError(
                f"'{new_name}' already exists; I will not overwrite it."
            )

        self.pending = {
            "action": "rename",
            "source": source,
            "new_name": new_name,
        }

        return (
            f"Rename '{source.name}' to '{new_name}'? Say yes to confirm."
        )

    def _ask_move(self, source_name, destination_name):

        source = self._locate(source_name)

        if source.is_dir():
            raise FileAccessError("I can move files, but not folders.")

        destination = self.files.folder_by_name(destination_name)

        if (destination / source.name).exists():
            raise FileAccessError(
                f"'{source.name}' already exists in {destination.name}; "
                "I will not overwrite it."
            )

        self.pending = {
            "action": "move",
            "source": source,
            "destination": destination,
        }

        return (
            f"Move '{source.name}' to {destination.name}? Say yes to confirm."
        )

    def _copy_now(self, source_name, destination_name):

        source = self._locate(source_name)
        destination = self.files.folder_by_name(destination_name)

        target = self.files.copy(source, destination)

        return f"Copied '{source.name}' to {target.parent.name}."

    def write_new_file(self, folder, name, content):
        """Write a new file from a direct caller such as the CLI.

        This bypasses the conversational content gate, because the caller
        supplied the text itself.
        """

        folder = folder or self.files.default_folder
        try:
            saved = self.files.save_text(
                self.files.folder_by_name(folder) / name,
                content,
            )
        except FileAccessError as error:
            return str(error)
        return f"Saved '{saved.name}' in {saved.parent.name}."

    def _apply_edit(self, command):
        """Apply an edit instruction that names the file and the change."""

        name = command["name"]
        folder = command.get("folder") or self.files.default_folder
        instruction = command["instruction"]

        # "replace X with Y" or "change X to Y"
        match = re.match(
            r"^(?:replace|change|swap)\s+(.+?)\s+(?:with|to)\s+(.+)$",
            instruction,
            re.IGNORECASE,
        )

        if match is not None:
            old_text = match.group(1).strip()
            new_text = match.group(2).strip()
            return self._edit_file(folder, name, old_text, new_text)

        # "add X" / "append X"
        match = re.match(
            r"^(?:add|append|insert)\s+(.+)$", instruction, re.IGNORECASE
        )

        if match is not None:
            return self._edit_file(folder, name, "", match.group(1).strip())

        # "remove X"
        match = re.match(
            r"^remove\s+(.+)$", instruction, re.IGNORECASE
        )

        if match is not None:
            return self._edit_file(folder, name, match.group(1).strip(), "")

        return (
            "Tell me what to change, like: edit notes.txt replace old with new, "
            "or edit notes.txt add a line at the end."
        )

    def make_job(self, text):
        """Build a background job for a file request, or None."""

        from computer_control.shell_commands import parse_shell_command

        job = parse_shell_command(text)

        if job is not None:
            return job

        command = parse_file_command(text)

        if command is None:
            return None

        action = command.get("action")

        if action == "write":
            return {
                "action": "write",
                "folder": command.get("folder"),
                "name": command["name"],
                "content": command.get("content") or "",
            }

        if action == "edit":
            instruction = command["instruction"]
            folder = command.get("folder") or self.files.default_folder
            name = command["name"]

            match = re.match(
                r"^(?:replace|change|swap)(?:\s+all)?\s+(.+?)\s+(?:with|to)\s+(.+)$",
                instruction,
                re.IGNORECASE,
            )

            if match is not None:
                replace_all = re.match(
                    r"^(?:replace|change|swap)\s+all\b",
                    instruction,
                    re.IGNORECASE,
                ) is not None
                return {
                    "action": "edit",
                    "folder": folder,
                    "name": name,
                    "old_text": match.group(1).strip(),
                    "new_text": match.group(2).strip(),
                    "replace_all": replace_all,
                }

            match = re.match(
                r"^(?:add|append|insert)\s+(.+)$", instruction, re.IGNORECASE
            )

            if match is not None:
                return {
                    "action": "edit",
                    "folder": folder,
                    "name": name,
                    "old_text": "",
                    "new_text": match.group(1).strip(),
                    "replace_all": False,
                }

            match = re.match(r"^remove\s+(.+)$", instruction, re.IGNORECASE)

            if match is not None:
                return {
                    "action": "edit",
                    "folder": folder,
                    "name": name,
                    "old_text": match.group(1).strip(),
                    "new_text": "",
                    "replace_all": False,
                }

            return None

        return None

    def _edit_file(self, folder, name, old_text, new_text):
        path = self.files.folder_by_name(folder) / name

        if not path.exists():
            raise FileAccessError(
                f"'{name}' does not exist in {Path(folder).name}; I will not create it by editing."
            )

        original = path.read_text(encoding="utf-8", errors="replace")

        if old_text == "":
            updated = original + new_text
        else:
            count = original.count(old_text)

            if count == 0:
                raise FileAccessError("That text is not in the file, so nothing was changed.")

            if count > 1:
                raise FileAccessError(
                    f"That text appears {count} times; be more specific or say replace all."
                )

            updated = original.replace(old_text, new_text)

        if updated == original:
            raise FileAccessError("Nothing changed.")

        path.write_text(updated, encoding="utf-8")
        return f"Updated '{name}' in {Path(folder).name}."

    def _confirmation_reply(self, message):

        normalized = " ".join(
            "".join(
                character if character.isalnum() else " "
                for character in message.lower()
            ).split()
        )

        command = self.pending
        self.pending = None

        if normalized in AFFIRMATIVE:
            try:
                return self._execute(command)
            except FileAccessError as error:
                return str(error)
            except OSError:
                return "I could not finish that: permission denied or the file is in use."

        if normalized in NEGATIVE:
            return "Okay, I cancelled that."

        return None

    def _execute(self, command):

        if command["action"] == "rename":
            final = self.files.rename(
                command["source"], command["new_name"]
            )
            return f"Renamed to '{final.name}'."

        if command["action"] == "move":
            final = self.files.move(
                command["source"], command["destination"]
            )
            return f"Moved '{final.name}' to {final.parent.name}."

        return "Nothing to do."

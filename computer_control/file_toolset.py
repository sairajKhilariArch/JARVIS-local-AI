"""
File tools for the unified tool registry.

- list_directory(path)
- open_folder(path)
- search_files(path, query)
- write_file(folder, name, content)

They reuse FileManager, so every path is still checked against the allowed
folders, nothing is overwritten, and a missing folder has a clear message.
"""

from computer_control.files import FileAccessError, FileManager
from tools.errors import InvalidArguments, ToolFailed
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter


PERMISSION = "read_only"

TOOL_NAMES = (
    "list_directory",
    "open_folder",
    "search_files",
    "write_file",
    "edit_file",
)


def _checked(function):
    def wrapper(**arguments):
        try:
            return function(**arguments)
        except FileAccessError as error:
            raise InvalidArguments(str(error)) from error
        except OSError as error:
            raise ToolFailed(
                "Windows refused the file action, or the folder is in use."
            ) from error

    wrapper.__name__ = getattr(function, "__name__", "tool")

    return wrapper


def build_file_registry(registry=None, manager=None, permission=PERMISSION):
    """Register the file tools. Returns the registry."""

    registry = registry if registry is not None else ToolRegistry()
    manager = manager if manager is not None else FileManager()

    def list_directory(path):
        listing = manager.list_directory(path)
        folders = listing["folders"]
        files = listing["files"]
        name = listing["path"].name

        if not folders and not files:
            return {
                "message": f"{name} is empty.",
                "data": {
                    "path": str(listing["path"]),
                    "folders": [],
                    "files": [],
                },
            }

        parts = []

        if folders:
            parts.append(f"{len(folders)} folders")
        if files:
            parts.append(f"{len(files)} files")

        details = []

        if folders:
            details.append("folders: " + ", ".join(folders[:10]))
        if files:
            details.append("files: " + ", ".join(files[:10]))

        return {
            "message": f"{name} has " + " and ".join(parts)
                       + ". " + " | ".join(details),
            "data": {
                "path": str(listing["path"]),
                "folder_count": listing["folder_count"],
                "file_count": listing["file_count"],
                "folders": folders,
                "files": files,
            },
        }

    def open_folder(path):
        folder = manager.folder_by_name(path) if isinstance(
            path, str
        ) else manager.ensure_allowed(path)

        result = manager.open(folder)

        return {
            "message": result.message,
            "data": {"path": str(folder), "opened": True},
        }

    def search_files(path, query):
        results = manager.search(name=query, folder=path)
        names = [item.name for item in results]

        if not names:
            message = f"I found no files matching '{query}' in {path}."
        else:
            message = (
                f"I found {len(names)} matching files in {path}: "
                + ", ".join(names[:5])
            )

        return {
            "message": message,
            "data": {
                "folder": path,
                "query": query,
                "files": [
                    {"name": item.name, "path": str(item)}
                    for item in results
                ],
            },
        }

    registry.register(Tool(
        name="list_directory",
        description="List the folders and files inside one allowed folder. "
                    "The answer shows which names are folders and which are "
                    "files.",
        handler=_checked(list_directory),
        parameters=(
            Parameter(
                "path", "string",
                "A known folder name such as Downloads, Documents, "
                "Programming or Project, or a full path",
                min_length=1, max_length=260,
            ),
        ),
        permissions=(permission,),
        category="files",
    ))

    registry.register(Tool(
        name="open_folder",
        description="Open one allowed folder in File Explorer.",
        handler=_checked(open_folder),
        parameters=(
            Parameter(
                "path", "string",
                "A known folder name such as Downloads or a full path",
                min_length=1, max_length=260,
            ),
        ),
        permissions=(permission,),
        category="files",
    ))

    def write_file(folder, name, content):
        """Create a new text file inside one allowed folder."""

        directory = manager.folder_by_name(folder)
        target = directory / str(name).strip()

        if not target.name or any(
            separator in target.name for separator in ("/", "\\")
        ):
            raise FileAccessError("Please give a file name, not a path.")

        saved = manager.save_text(target, content)

        return {
            "message": f"Saved '{saved.name}' in {saved.parent.name}.",
            "data": {
                "path": str(saved),
                "name": saved.name,
                "folder": saved.parent.name,
                "bytes": len(str(content).encode("utf-8")),
            },
        }

    registry.register(Tool(
        name="write_file",
        description="Create a new text file inside an allowed folder such as "
                    "Documents or Downloads. It never overwrites an existing "
                    "file; if the name is already taken it says so instead.",
        handler=_checked(write_file),
        parameters=(
            Parameter(
                "folder",
                "string",
                "A known folder name such as Documents or Downloads, or a "
                "folder path",
                min_length=1,
                max_length=260,
            ),
            Parameter(
                "name",
                "string",
                "The file name, for example snake.html",
                min_length=1,
                max_length=200,
            ),
            Parameter(
                "content",
                "string",
                "The full text to put in the file",
                min_length=0,
                max_length=200000,
            ),
        ),
        permissions=("write",),
        category="files",
    ))

    def edit_file(folder, name, old_text, new_text, replace_all=False):
        """Replace text in an existing allowed file, or append with an empty old_text."""

        directory = manager.folder_by_name(folder)
        target = directory / str(name).strip()

        if not target.exists():
            raise FileAccessError(f"'{target.name}' does not exist; I will not create it by editing.")

        original = target.read_text(encoding="utf-8", errors="replace")

        if old_text == "":
            updated = original + str(new_text)
        else:
            count = original.count(old_text)
            if count == 0:
                raise FileAccessError("That text is not in the file, so nothing was changed.")
            if replace_all:
                updated = original.replace(old_text, str(new_text))
            elif count > 1:
                raise FileAccessError(
                    f"That text appears {count} times; say replace all or be more specific."
                )
            else:
                updated = original.replace(old_text, str(new_text))

        if updated == original:
            raise FileAccessError("Nothing changed.")

        temp = target.with_name(target.name + ".jarvis-tmp")
        temp.write_text(updated, encoding="utf-8")
        temp.replace(target)

        return {
            "message": f"Updated '{target.name}' in {target.parent.name}.",
            "data": {"path": str(target), "name": target.name},
        }

    registry.register(Tool(
        name="edit_file",
        description="Edit an existing text file inside an allowed folder. "
                    "Give the exact old text and the new text; by default it "
                    "replaces the only match. Use replace_all to change every "
                    "match, or leave old_text empty to append to the end.",
        handler=_checked(edit_file),
        parameters=(
            Parameter("folder", "string", "A known folder name or folder path", min_length=1, max_length=260),
            Parameter("name", "string", "The file name, for example notes.txt", min_length=1, max_length=200),
            Parameter("old_text", "string", "The exact text to replace, or empty to append", min_length=0, max_length=200000, required=False),
            Parameter("new_text", "string", "The replacement text, or the text to append", min_length=0, max_length=200000),
            Parameter("replace_all", "boolean", "Replace every match instead of only the one", required=False, default=False),
        ),
        permissions=("write",),
        category="files",
    ))

    registry.register(Tool(
        name="search_files",
        description="Find files by name inside one allowed folder.",
        handler=_checked(search_files),
        parameters=(
            Parameter(
                "path", "string",
                "The folder to search in, for example Downloads",
                min_length=1, max_length=260,
            ),
            Parameter(
                "query", "string",
                "Part of the file name to find",
                min_length=1, max_length=120,
            ),
        ),
        permissions=(permission,),
        category="files",
    ))

    return registry

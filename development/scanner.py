"""
Read-only project scanning.

The scanner walks a folder, skips heavy and secret files, reads small text
files, and reports what the project is made of. It never writes, deletes or
runs anything.
"""

import ast
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from config.settings import Settings
from development.errors import ProjectError


IGNORED_DIRECTORIES = frozenset((
    ".git", ".venv", "venv", "env", "__pycache__", "node_modules",
    "dist", "build", "target", "out", "bin", "obj", ".next", ".nuxt",
    "coverage", "htmlcov", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".tox", ".eggs", ".idea", ".vs", ".cache", "site-packages",
    ".freebuff", ".vscode",
))

SECRET_PATTERNS = (
    re.compile(r"^\.env(\..*)?$", re.IGNORECASE),
    re.compile(r".*\.(pem|key|pfx|p12|keystore|crt|cer)$", re.IGNORECASE),
    re.compile(r"^(id_rsa|id_dsa|id_ecdsa|id_ed25519).*$", re.IGNORECASE),
    re.compile(r"^(credentials|secrets|tokens?)", re.IGNORECASE),
    re.compile(r".*secret.*", re.IGNORECASE),
    re.compile(r"^\.npmrc$|^\.pypirc$|^\.netrc$", re.IGNORECASE),
)

LANGUAGES = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".java": "Java",
    ".kt": "Kotlin",
    ".cs": "C#",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".hpp": "C++",
    ".go": "Go",
    ".rs": "Rust",
    ".rb": "Ruby",
    ".php": "PHP",
    ".swift": "Swift",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".sql": "SQL",
    ".sh": "Shell",
    ".ps1": "PowerShell",
    ".bat": "Batch",
    ".cmd": "Batch",
}

TEXT_SUFFIXES = frozenset(LANGUAGES) | frozenset((
    ".txt", ".md", ".rst", ".toml", ".ini", ".cfg", ".yaml", ".yml",
    ".json", ".lock", ".xml", ".gradle", ".env.example", "",
))

CONFIG_NAMES = frozenset((
    "pyproject.toml", "setup.py", "setup.cfg", "tox.ini", "pytest.ini",
    "requirements.txt", "pipfile", "package.json", "tsconfig.json",
    "vite.config.js", "vite.config.ts", "webpack.config.js",
    "next.config.js", "next.config.mjs", "cargo.toml", "go.mod",
    "pom.xml", "build.gradle", "makefile", "dockerfile",
    "docker-compose.yml", "docker-compose.yaml", ".gitattributes",
    "zipapp.py", "manifest.in",
))

DEPENDENCY_NAMES = frozenset((
    "requirements.txt", "requirements-dev.txt", "pyproject.toml",
    "setup.py", "setup.cfg", "pipfile", "poetry.lock", "package.json",
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "cargo.toml",
    "go.mod", "pom.xml", "build.gradle", "composer.json",
))

DOC_PATTERNS = (
    re.compile(r"^readme.*$", re.IGNORECASE),
    re.compile(r"^license.*$", re.IGNORECASE),
    re.compile(r"^changelog.*$", re.IGNORECASE),
    re.compile(r"^contributing.*$", re.IGNORECASE),
    re.compile(r"^.*\.md$", re.IGNORECASE),
)

FRAMEWORK_WORDS = {
    "django": "Django",
    "flask": "Flask",
    "fastapi": "FastAPI",
    "streamlit": "Streamlit",
    "gradio": "Gradio",
    "torch": "PyTorch",
    "tensorflow": "TensorFlow",
    "keras": "Keras",
    "scikit-learn": "scikit-learn",
    "pandas": "pandas",
    "numpy": "NumPy",
    "langchain": "LangChain",
    "openai": "OpenAI API",
    "pytest": "pytest",
    "tkinter": "Tkinter",
    "pyqt": "PyQt",
    "requests": "requests",
    "react": "React",
    "next": "Next.js",
    "express": "Express",
    "vue": "Vue",
    "angular": "Angular",
    "electron": "Electron",
    "svelte": "Svelte",
    "django_rest_framework": "Django REST",
    "sqlalchemy": "SQLAlchemy",
    "pycaw": "pycaw",
    "sounddevice": "sounddevice",
    "faster-whisper": "faster-whisper",
}

FILE_SIGNALS = (
    ("manage.py", "Django"),
    ("next.config.js", "Next.js"),
    ("next.config.mjs", "Next.js"),
    ("pubspec.yaml", "Flutter"),
    ("cargo.toml", "Rust/Cargo"),
    ("go.mod", "Go modules"),
    ("package.json", "Node.js"),
    ("dockerfile", "Docker"),
    ("requirements.txt", "Python packages"),
)

ENTRY_NAMES = frozenset((
    "main.py", "app.py", "__main__.py", "run.py", "manage.py", "index.js",
    "index.ts", "main.js", "main.ts", "main.tsx", "main.go", "main.rs",
    "program.cs", "main.java", "start.py",
))

IMPORT_PATTERN = re.compile(
    r"^\s*(?:import\s+([A-Za-z0-9_.]+)|from\s+([A-Za-z0-9_.]+)\s+import)",
    re.MULTILINE,
)
JS_IMPORT = re.compile(
    r"^\s*import\s+(?:.+?\s+from\s+)?[\"']([^\"']+)[\"']", re.MULTILINE
)
CLASS_PATTERN = re.compile(r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)
FUNCTION_PATTERN = re.compile(
    r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE
)
JS_FUNCTION_PATTERN = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
MAIN_BLOCK = re.compile(r"__name__\s*==\s*[\"']__main__[\"']")

PURPOSE_PUNCTUATION = frozenset(" .,:;!?()-'")


@dataclass
class FileInfo:
    relative_path: str
    name: str
    suffix: str
    language: str
    size_bytes: int
    lines: int = 0
    is_config: bool = False
    is_documentation: bool = False
    is_dependency: bool = False
    is_entry: bool = False
    has_main_block: bool = False
    imports: tuple = field(default_factory=tuple)
    classes: tuple = field(default_factory=tuple)
    functions: tuple = field(default_factory=tuple)
    docstring: str = ""
    skipped: str = ""

    def summary(self):
        parts = [f"{self.relative_path} — {self.language}"]

        if self.lines:
            parts.append(f"{self.lines} lines")

        if self.classes:
            parts.append("classes: " + ", ".join(self.classes[:5]))

        if self.functions:
            parts.append("functions: " + ", ".join(self.functions[:5]))

        if self.docstring:
            parts.append(self.docstring)

        return ". ".join(parts[:4]) + "."


@dataclass
class ScanResult:
    root: Path
    files: list
    directories: tuple
    tree: str
    languages: dict
    frameworks: tuple
    entry_points: tuple
    purpose: str
    skipped_secrets: int = 0
    skipped_large: int = 0
    truncated: bool = False

    @property
    def important_files(self):
        return [
            info for info in self.files
            if info.is_entry or info.is_config or info.is_dependency
            or info.is_documentation
        ]


def is_secret_name(name):
    return any(pattern.match(name) for pattern in SECRET_PATTERNS)


def is_documentation(name):
    return any(pattern.match(name) for pattern in DOC_PATTERNS)


def language_for(name):
    return LANGUAGES.get(Path(name).suffix.lower(), "")


def _read_text(path, max_bytes):
    try:
        with open(path, "rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError as error:
        raise ProjectError(f"I could not read '{path.name}'.") from error

    if len(raw) > max_bytes:
        return None

    return raw.decode("utf-8", errors="replace")


def _python_details(text):
    """Imports, classes and functions from real Python, or a regex guess."""

    imports = []
    classes = []
    functions = []
    docstring = ""

    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        tree = None

    if tree is not None:
        doc = (ast.get_docstring(tree) or "").strip()
        docstring = doc.splitlines()[0][:160] if doc else ""

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.append(node.module)
            elif isinstance(node, ast.ClassDef):
                classes.append(node.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append(node.name)

    else:
        for match in IMPORT_PATTERN.finditer(text):
            imports.append(match.group(1) or match.group(2))

        classes = CLASS_PATTERN.findall(text)
        functions = FUNCTION_PATTERN.findall(text)
        docstring = ""

    return (
        tuple(dict.fromkeys(imports)),
        tuple(dict.fromkeys(classes)),
        tuple(dict.fromkeys(functions)),
        docstring,
    )


def _script_details(text):
    imports = JS_IMPORT.findall(text)

    return (
        tuple(dict.fromkeys(imports)),
        tuple(dict.fromkeys(CLASS_PATTERN.findall(text))),
        tuple(dict.fromkeys(JS_FUNCTION_PATTERN.findall(text))),
        "",
    )


def describe_file(path, root, limit_bytes):
    """Metadata for one file. Large and secret files are only counted."""

    name = path.name
    suffix = path.suffix.lower()
    relative = path.relative_to(root).as_posix()

    try:
        size = path.stat().st_size
    except OSError as error:
        raise ProjectError(f"I could not read '{name}'.") from error

    info = FileInfo(
        relative_path=relative,
        name=name,
        suffix=suffix,
        language=language_for(name) or "Text",
        size_bytes=size,
        is_config=name.lower() in CONFIG_NAMES,
        is_documentation=is_documentation(name),
        is_dependency=name.lower() in DEPENDENCY_NAMES,
        is_entry=name.lower() in ENTRY_NAMES,
    )

    if info.size_bytes > limit_bytes:
        info.skipped = "too large"
        return info

    if suffix not in TEXT_SUFFIXES and suffix != "":
        info.skipped = "binary"
        return info

    text = _read_text(path, limit_bytes)

    if text is None:
        info.skipped = "too large"
        return info

    info.lines = text.count("\n") + (0 if text.endswith("\n") else 1)
    info.has_main_block = bool(MAIN_BLOCK.search(text))

    if suffix in (".py", ".pyi"):
        imports, classes, functions, docstring = _python_details(text)
    elif suffix in (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"):
        imports, classes, functions, docstring = _script_details(text)
    else:
        imports, classes, functions, docstring = (), (), (), ""

    info.imports = imports
    info.classes = classes
    info.functions = functions
    info.docstring = docstring

    return info


class ProjectScanner:
    """Walks one allowed project folder."""

    def __init__(self, max_files=None, max_bytes=None, max_depth=None):
        self.max_files = (
            max_files if max_files is not None else Settings.PROJECT_MAX_FILES
        )
        self.max_bytes = (
            max_bytes if max_bytes is not None else Settings.PROJECT_MAX_FILE_BYTES
        )
        self.max_depth = (
            max_depth if max_depth is not None else Settings.PROJECT_MAX_DEPTH
        )

    # ------------------------------------------------------------------

    def scan(self, root):
        root = Path(root)

        if not root.is_dir():
            raise ProjectError(f"I could not find the folder '{root}'.")

        files = []
        directories = []
        skipped_secrets = 0
        skipped_large = 0
        truncated = False

        for current, subdirs, names in os.walk(
            root, onerror=lambda _error: None
        ):
            current_path = Path(current)
            depth = len(current_path.relative_to(root).parts)

            if depth >= self.max_depth:
                subdirs[:] = []

            subdirs[:] = sorted(
                name for name in subdirs
                if name.lower() not in IGNORED_DIRECTORIES
                and not name.startswith(".")
                and not name.endswith(".egg-info")
            )

            directories.extend(
                (current_path / name).relative_to(root).as_posix()
                for name in subdirs
            )

            for name in sorted(names):
                if is_secret_name(name):
                    skipped_secrets += 1
                    continue

                info = describe_file(current_path / name, root, self.max_bytes)

                if info.skipped == "too large":
                    skipped_large += 1

                files.append(info)

                if len(files) >= self.max_files:
                    truncated = True
                    break

            if truncated:
                break

        languages = {}
        frameworks = set()

        for info in files:
            if info.language and info.language != "Text":
                languages[info.language] = languages.get(info.language, 0) + 1

        frameworks.update(self._frameworks(root, files))

        entry_points = tuple(
            info.relative_path for info in files
            if info.is_entry or info.has_main_block
        )

        purpose = self._purpose(root, files)

        return ScanResult(
            root=root,
            files=files,
            directories=tuple(directories),
            tree=build_tree(root, directories, files),
            languages=dict(
                sorted(languages.items(), key=lambda item: -item[1])
            ),
            frameworks=tuple(sorted(frameworks)),
            entry_points=entry_points,
            purpose=purpose,
            skipped_secrets=skipped_secrets,
            skipped_large=skipped_large,
            truncated=truncated,
        )

    # ------------------------------------------------------------------

    @staticmethod
    def _purpose(root, files):
        """The first useful line of the README, when there is one."""

        for info in files:
            if not info.is_documentation:
                continue

            if not info.name.lower().startswith("readme"):
                continue

            if info.skipped:
                return ""

            try:
                text = (Path(root) / info.relative_path).read_text(
                    encoding="utf-8", errors="replace"
                )
            except OSError:
                return ""

            cleaned = []

            for line in text.splitlines():
                line = line.strip().lstrip("#").strip()

                if not line or line.startswith(("!", "[", "<", "---")):
                    continue

                # Keep readable text only: no markdown or emoji for speech.
                line = "".join(
                    character for character in line
                    if character.isalnum()
                    or character in PURPOSE_PUNCTUATION
                ).strip()

                if not line:
                    continue

                cleaned.append(line)

                if len(" ".join(cleaned)) >= 240:
                    break

            return " ".join(cleaned)[:240]

        return ""

    @staticmethod
    def _frameworks(root, files):
        found = set()

        for info in files:
            lowered = info.name.lower()

            for signal, name in FILE_SIGNALS:
                if lowered == signal:
                    found.add(name)

            if not info.is_dependency or info.skipped:
                continue

            try:
                text = (Path(root) / info.relative_path).read_text(
                    encoding="utf-8", errors="replace"
                )
            except OSError:
                continue

            lowered_text = text.lower()

            for word, name in FRAMEWORK_WORDS.items():
                if word in lowered_text:
                    found.add(name)

        return found


def scan_project(root, **options):
    """Scan one folder with a new ProjectScanner."""

    return ProjectScanner(**options).scan(root)


def build_tree(root, directories, files, max_lines=140):
    """A short, correctly nested text tree of the project."""

    root = Path(root)
    tree = {}

    def folder_node(parts):
        node = tree

        for part in parts:
            node = node.setdefault(part, {})

        return node

    for directory in directories:
        folder_node([part for part in directory.split("/") if part])

    for info in files:
        parts = info.relative_path.split("/")
        node = folder_node(parts[:-1])
        node.setdefault("\x00files", set()).add(parts[-1])

    lines = [root.name + "/"]
    shown = [0]
    truncated = [False]

    def add(line):
        if shown[0] >= max_lines:
            truncated[0] = True
            return False

        lines.append(line)
        shown[0] += 1

        return True

    def render(node, depth):
        for name in sorted(key for key in node if key != "\x00files"):
            if not add("    " * depth + name + "/"):
                return False

            if not render(node[name], depth + 1):
                return False

        for name in sorted(node.get("\x00files", ())):
            if not add("    " * depth + name):
                return False

        return True

    render(tree, 1)

    if truncated[0]:
        lines.append("... (more files)")

    return "\n".join(lines)

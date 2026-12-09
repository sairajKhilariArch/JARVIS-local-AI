"""
Static code validation.

These checks read the code and never run it: syntax, imports, structure and
secrets. They cannot prove that a program works.
"""

import ast
import shutil
import sys
from pathlib import Path

from development.errors import ProjectError
from development.file_edit import read_text_file
from development.generator import find_secret
from development.scanner import LANGUAGES
from development.validation_report import (
    FAILED,
    PASSED,
    SKIPPED,
    STATUS_FAILED,
    STATUS_PARTIAL,
    WARNING,
    Check,
    ValidationReport,
)

RISKY_NAMES = frozenset(("eval", "exec", "compile", "__import__"))
RISKY_MODULES = frozenset(("subprocess", "os", "shutil", "ctypes", "pickle"))
LINT_TOOLS = ("ruff", "flake8", "pylint")
MAX_FILES = 12


class StaticValidator:
    """Checks source files without running them."""

    def __init__(self, service=None):
        self.service = service

    # ------------------------------------------------------------------

    def validate(self, project_path, files=(), report=None):
        if report is None:
            if self.service is None:
                raise ProjectError(
                    "I need the project engine to check the files."
                )

            report = self.service.analyze(project_path)

        root = Path(report.location)
        names = tuple(
            dict.fromkeys(str(name).replace("\\", "/") for name in files if name)
        )[:MAX_FILES]

        checks = []
        methods = []
        notes = []

        for name in names:
            path = root / name

            try:
                text = read_text_file(path)
            except ProjectError as error:
                checks.append(Check(f"{name}: read", FAILED, str(error)))
                continue

            language = LANGUAGES.get(path.suffix.lower(), "")

            if path.suffix.lower() == ".py":
                checks.extend(self._python(name, text, report))
                methods.extend(("python syntax check", "import check"))
            else:
                checks.extend(
                    self._basic(name, text, language or "unknown language")
                )
                methods.append("basic structure check")

            checks.append(self._secret_check(name, text))

        methods.append("secret scan")
        methods.append(self._lint_note(checks))
        notes.append(
            "Static checks read the text only. They do not run the code."
        )
        notes.append(
            "A Python syntax check proves the file parses; it does not prove "
            "the logic is correct."
        )

        if not names:
            checks.append(
                Check("files", SKIPPED, "no target file was given")
            )

        status = STATUS_PARTIAL

        if any(check.status == FAILED for check in checks):
            status = STATUS_FAILED

        return ValidationReport(
            project=report.name,
            location=str(root),
            files=names,
            methods=tuple(dict.fromkeys(methods)),
            checks=tuple(checks),
            environment="static analysis only (nothing was executed)",
            notes=tuple(notes),
            status=status,
        )

    # ------------------------------------------------------------------

    @staticmethod
    def _python(name, text, report):
        checks = []
        path = Path(name)

        if not text.strip():
            checks.append(Check(f"{name}: syntax", FAILED, "the file is empty"))

            return checks

        try:
            compile(text, name, "exec", dont_inherit=True)
        except SyntaxError as error:
            detail = (
                f"line {error.lineno}: {error.msg}" if error.lineno
                else str(error.msg)
            )
            checks.append(Check(f"{name}: syntax", FAILED, detail))

            return checks

        checks.append(Check(f"{name}: syntax", PASSED, "the file parses"))
        checks.extend(StaticValidator._imports(name, text, report))
        checks.extend(StaticValidator._risky(name, text))

        return checks

    @staticmethod
    def _imports(name, text, report):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return []

        modules = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                modules.append(node.module)

        if not modules:
            return [Check(f"{name}: imports", PASSED, "no imports")]

        known = set(sys.stdlib_module_names) if hasattr(
            sys, "stdlib_module_names"
        ) else set()
        local = StaticValidator._local_modules(report)
        dependencies = StaticValidator._dependency_names(report)

        unknown = []

        for module in dict.fromkeys(modules):
            top = module.split(".")[0]

            if top in known or top in local or top in dependencies:
                continue

            unknown.append(top)

        if unknown:
            return [Check(
                f"{name}: imports", WARNING,
                "not in the project dependencies: " + ", ".join(unknown),
            )]

        return [Check(f"{name}: imports", PASSED, "all imports are known")]

    @staticmethod
    def _risky(name, text):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return []

        found = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                function = node.func

                if isinstance(function, ast.Name) and function.id in RISKY_NAMES:
                    found.append(function.id)
                elif (
                    isinstance(function, ast.Attribute)
                    and isinstance(function.value, ast.Name)
                    and function.value.id in RISKY_MODULES
                    and function.attr in ("system", "popen", "run", "Popen")
                ):
                    found.append(f"{function.value.id}.{function.attr}")

        if found:
            return [Check(
                f"{name}: risky calls", WARNING,
                "found " + ", ".join(sorted(set(found)))
                + "; the code was not run",
            )]

        return [Check(f"{name}: risky calls", PASSED, "none found")]

    @staticmethod
    def _basic(name, text, language):
        checks = []

        if not text.strip():
            return [Check(
                f"{name}: structure", FAILED, "the file is empty"
            )]

        pairs = {"(": ")", "{": "}", "[": "]"}
        counts = {symbol: text.count(symbol) for symbol in pairs}
        unbalanced = [
            symbol for symbol, close in pairs.items()
            if counts[symbol] != text.count(close)
        ]

        if unbalanced:
            checks.append(Check(
                f"{name}: structure", WARNING,
                "possible unbalanced brackets; this is a basic check only",
            ))
        else:
            checks.append(Check(
                f"{name}: structure", PASSED,
                f"basic {language} check only",
            ))

        return checks

    @staticmethod
    def _secret_check(name, text):
        secret = find_secret(text)

        if secret:
            return Check(
                f"{name}: secrets", FAILED,
                f"possible hard-coded secret ({secret})",
            )

        return Check(f"{name}: secrets", PASSED, "none found")

    @staticmethod
    def _lint_note(checks):
        tool = next((name for name in LINT_TOOLS if shutil.which(name)), "")

        if tool:
            checks.append(Check(
                "lint", SKIPPED,
                f"{tool} is installed, but lint was not run in this step",
            ))

            return "lint (not run)"

        checks.append(Check("lint", SKIPPED, "no lint tool is installed"))

        return "lint (not run)"

    @staticmethod
    def _local_modules(report):
        names = set()
        root = Path(report.location)

        for info in StaticValidator._project_files(root):
            parts = info.relative_path.replace("\\", "/").split("/")

            if parts[-1].endswith(".py"):
                names.add(parts[-1][:-3])

            for part in parts[:-1]:
                names.add(part)

        return names

    @staticmethod
    def _project_files(root):
        try:
            files = []
            for path in Path(root).rglob("*.py"):
                if any(
                    part in (".git", ".venv", "venv", "node_modules",
                             "__pycache__", "build", "dist")
                    for part in path.parts
                ):
                    continue

                files.append(path.relative_to(root))
        except OSError:
            return []

        return [
            type("File", (), {"relative_path": path.as_posix()})()
            for path in files
        ]

    @staticmethod
    def _dependency_names(report):
        names = set()

        for info in report.dependency_files:
            path = Path(report.location) / info

            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            for line in text.splitlines():
                line = line.strip().strip("\"',")

                if not line or line.startswith("#"):
                    continue

                name = line.split("=")[0].split("<")[0].split(">")[0]
                name = name.split("[")[0].split(";")[0].strip()
                name = name.split(":")[0].strip().strip("\"").lower()

                if name and not name.startswith(("{", "[")):
                    names.add(name.replace("-", "_"))
                    names.add(name)

        return names


__all__ = ["StaticValidator"]

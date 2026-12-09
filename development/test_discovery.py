"""
Test discovery.

Finds test files and a safe, fixed test command for a project. It never takes
a command from a model or from a project file.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

IGNORED = frozenset((
    ".git", ".venv", "venv", "env", "__pycache__", "node_modules", "build",
    "dist", ".tox", ".mypy_cache", ".pytest_cache", "site-packages",
    ".jarvis_backups",
))


@dataclass
class TestPlan:
    framework: str = "none"
    command: tuple = field(default_factory=tuple)
    files: tuple = field(default_factory=tuple)
    relevant: tuple = field(default_factory=tuple)
    supported: bool = False
    note: str = ""
    reason: str = ""

    def to_text(self):
        if not self.files and not self.command:
            return self.note or "I found no tests."

        lines = [
            f"Test framework: {self.framework}",
            "Test files: " + (", ".join(self.files[:8]) or "none"),
        ]

        if self.relevant:
            lines.append(
                "Tests for the changed file: " + ", ".join(self.relevant)
            )

        if self.command:
            lines.append("Command: " + " ".join(self.command))

        if self.note:
            lines.append(self.note)

        if not self.supported:
            lines.append(
                "I cannot run these tests safely in the sandbox."
            )

        return "\n".join(lines)


def _walk(root):
    for path in Path(root).rglob("*"):
        if not path.is_file():
            continue

        if any(part in IGNORED for part in path.parts):
            continue

        yield path


def _is_python_test(path):
    name = path.name

    return name.startswith("test_") and name.endswith(".py") or (
        name.endswith("_test.py")
    )


def _pytest_configured(root):
    for name in ("pytest.ini", "tox.ini", "setup.cfg"):
        path = Path(root) / name

        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            if "[pytest]" in text or "[tool:pytest]" in text:
                return True

    pyproject = Path(root) / "pyproject.toml"

    if pyproject.is_file():
        try:
            return "[tool.pytest" in pyproject.read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            return False

    return False


def _package_test_command(root):
    package = Path(root) / "package.json"

    if not package.is_file():
        return None

    try:
        data = json.loads(package.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    scripts = data.get("scripts") or {}

    if "test" in scripts:
        return ("npm", "test")

    return None


def discover_tests(project_path, affected_files=()):
    """The test plan for one project."""

    root = Path(project_path)
    tests = [path for path in _walk(root) if _is_python_test(path)]

    if tests:
        relative = tuple(
            sorted(path.relative_to(root).as_posix() for path in tests)
        )
        stems = {
            Path(name).stem.replace("test_", "").replace("_test", "")
            for name in affected_files
        }
        relevant = tuple(
            name for name in relative
            if any(stem and stem.lower() in name.lower() for stem in stems)
        )

        if _pytest_configured(root):
            return TestPlan(
                framework="pytest",
                command=("python", "-m", "pytest", "-q"),
                files=relative,
                relevant=relevant,
                supported=True,
                note=(
                    "The project has pytest configuration. The sandbox "
                    "image must contain pytest."
                ),
            )

        return TestPlan(
            framework="unittest",
            command=("python", "-m", "unittest", "discover", "-v"),
            files=relative,
            relevant=relevant,
            supported=True,
            note="The standard-library unittest runner is used.",
        )

    package_command = _package_test_command(root)

    if package_command is not None:
        return TestPlan(
            framework="npm",
            command=package_command,
            supported=False,
            note=(
                "A npm test script exists, but only Python tests run in the "
                "sandbox. Static checks are still available."
            ),
        )

    if (root / "Cargo.toml").is_file():
        return TestPlan(
            framework="cargo",
            command=("cargo", "test"),
            supported=False,
            note=(
                "A Rust test command exists, but only Python tests run in "
                "the sandbox."
            ),
        )

    if (root / "go.mod").is_file():
        return TestPlan(
            framework="go",
            command=("go", "test", "./..."),
            supported=False,
            note=(
                "A Go test command exists, but only Python tests run in the "
                "sandbox."
            ),
        )

    return TestPlan(note="I found no tests in this project.")


def count_tests(root):
    """How many Python test files a project has."""

    return len([path for path in _walk(root) if _is_python_test(path)])


__all__ = ["TestPlan", "discover_tests", "count_tests"]

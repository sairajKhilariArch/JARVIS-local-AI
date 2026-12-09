"""
Test sandbox detection and setup.

A subprocess with a timeout is not a sandbox. Tests run only inside a Docker
container: a separate filesystem, no network, a memory limit and a process
limit. When Docker is not available, the engine refuses to run tests and
offers static checks only.
"""

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from config.settings import Settings
from development.errors import SandboxUnavailable

PROBE = ("docker", "version", "--format", "{{.Server.Version}}")

ALLOWED_COMMANDS = (
    ("python", "-m", "unittest"),
    ("python3", "-m", "unittest"),
    ("python", "-m", "pytest"),
    ("python3", "-m", "pytest"),
)

IGNORED = frozenset((
    ".git", ".venv", "venv", "env", "__pycache__", "node_modules", "build",
    "dist", "models", ".jarvis_backups", ".mypy_cache", ".pytest_cache",
    "site-packages", ".freebuff",
))

ENV_NAMES = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "HOME")


def minimal_env():
    """A small environment with no tokens, keys or personal settings."""

    return {
        name: value for name, value in os.environ.items()
        if name in ENV_NAMES
    }


@dataclass(frozen=True)
class SandboxInfo:
    available: bool
    kind: str
    detail: str
    image: str = ""


def command_is_allowed(command):
    """True only for the fixed test commands on the allowlist."""

    if not command:
        return False

    return any(tuple(command[: len(prefix)]) == prefix
               for prefix in ALLOWED_COMMANDS)


def detect_sandbox():
    """The sandbox this computer offers."""

    kind = str(getattr(Settings, "VALIDATION_SANDBOX", "none")).lower()

    if kind != "docker":
        return SandboxInfo(
            False, "none",
            "No sandbox is configured. I will not run tests directly on "
            "this computer.",
        )

    try:
        completed = subprocess.run(
            PROBE,
            capture_output=True,
            text=True,
            timeout=8,
            env=minimal_env(),
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return SandboxInfo(
            False, "docker",
            f"Docker is not available: {error}",
        )

    if completed.returncode != 0:
        return SandboxInfo(
            False, "docker",
            "Docker is installed but the Docker service is not running.",
        )

    version = (completed.stdout or "").strip()

    return SandboxInfo(
        True, "docker",
        f"Docker {version}".strip(),
        Settings.VALIDATION_DOCKER_IMAGE,
    )


def build_workspace(project_root, base=None):
    """A temporary copy of the project. The original is never touched."""

    project_root = Path(project_root)
    parent = Path(base) if base is not None else Path(tempfile.mkdtemp(
        prefix="jarvis-sandbox-"
    ))
    workspace = parent / "project"
    workspace.mkdir(parents=True, exist_ok=False)

    def ignore(directory, names):
        return [
            name for name in names
            if name.lower() in IGNORED or name.endswith(".pyc")
        ]

    try:
        for entry in project_root.iterdir():
            if entry.name.lower() in IGNORED:
                continue

            target = workspace / entry.name

            if entry.is_dir():
                shutil.copytree(entry, target, ignore=ignore)
            else:
                shutil.copy2(entry, target)
    except OSError as error:
        shutil.rmtree(parent, ignore_errors=True)
        raise SandboxUnavailable(
            f"I could not copy the project for the sandbox: {error}"
        ) from error

    return workspace


def docker_command(workspace, command):
    """The docker run arguments for one test command."""

    image = Settings.VALIDATION_DOCKER_IMAGE

    return [
        "docker", "run", "--rm",
        "--network", "none",
        "--memory", "512m",
        "--cpus", "1",
        "--pids-limit", "128",
        "-e", "HOME=/tmp",
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        "-v", f"{Path(workspace).as_posix()}:/work",
        "-w", "/work",
        image,
        *command,
    ]


def cleanup(workspace):
    """Remove the temporary copy and its parent folder."""

    workspace = Path(workspace)
    shutil.rmtree(workspace.parent, ignore_errors=True)


__all__ = [
    "SandboxInfo",
    "SandboxUnavailable",
    "command_is_allowed",
    "detect_sandbox",
    "build_workspace",
    "docker_command",
    "cleanup",
    "minimal_env",
]

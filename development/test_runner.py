"""
Safe test execution.

The runner needs an explicit approval, a fixed allowlisted command and a
Docker sandbox. It copies the project into a temporary folder, runs there,
collects the output and removes the copy.
"""

import re
import subprocess
from pathlib import Path

from config.settings import Settings
from development.errors import SandboxUnavailable, ValidationError
from development.sandbox import (
    build_workspace,
    cleanup,
    command_is_allowed,
    detect_sandbox,
    docker_command,
    minimal_env,
)
from development.validation_report import TestResult

UNITTEST_HEADER = re.compile(r"Ran (\d+) tests? in")
UNITTEST_OUTCOME = re.compile(r"(FAILED|OK)(?: \(([^)]*)\))?")
COUNT = re.compile(r"(\w+)=(\d+)")
PYTEST_FAILED = re.compile(r"(\d+) failed")
PYTEST_PASSED = re.compile(r"(\d+) passed")
PYTEST_ERRORS = re.compile(r"(\d+) errors?")
PYTEST_SKIPPED = re.compile(r"(\d+) skipped")


def parse_output(framework, text, exit_code):
    """Test counts from the runner output."""

    text = str(text or "")
    passed = failed = errors = skipped = 0
    header = UNITTEST_HEADER.search(text)

    if framework == "pytest":
        failed = _count(PYTEST_FAILED, text)
        passed = _count(PYTEST_PASSED, text)
        errors = _count(PYTEST_ERRORS, text)
        skipped = _count(PYTEST_SKIPPED, text)
    elif header is not None:
        total = int(header.group(1))
        outcome = UNITTEST_OUTCOME.search(text)
        counts = {}

        if outcome is not None and outcome.group(2):
            counts = {
                name: int(value)
                for name, value in COUNT.findall(outcome.group(2))
            }

        failed = counts.get("failures", 0)
        errors = counts.get("errors", 0)
        skipped = counts.get("skipped", 0)
        passed = max(0, total - failed - errors - skipped)
    else:
        total = None

    if header is not None:
        passed = max(0, passed)

    return TestResult(
        framework=framework,
        passed=passed,
        failed=failed,
        errors=errors,
        skipped=skipped,
        exit_code=exit_code,
        output=text,
    )


def _count(pattern, text):
    found = pattern.search(text)

    return int(found.group(1)) if found else 0


class TestRunner:
    """Runs a fixed test command inside the sandbox."""

    def __init__(self, sandbox=None, workspace_root=None):
        self._sandbox = sandbox
        self.workspace_root = workspace_root

    def sandbox(self):
        return self._sandbox if self._sandbox is not None else detect_sandbox()

    # ------------------------------------------------------------------

    def run(self, project_path, plan, approved=False, timeout=None):
        if approved is not True:
            raise ValidationError(
                "I need your approval before I run any test."
            )

        if plan is None or not plan.command:
            return TestResult(note=(
                plan.note if plan is not None else "No test plan."
            ))

        if not plan.supported:
            raise ValidationError(
                plan.note or "These tests cannot run in the sandbox."
            )

        if not command_is_allowed(plan.command):
            raise ValidationError(
                "I will not run that command. Only the known test runners "
                "are allowed."
            )

        sandbox = self.sandbox()

        if not sandbox.available:
            raise SandboxUnavailable(
                f"{sandbox.detail} I did not run the tests."
            )

        limit = int(
            timeout if timeout is not None else Settings.VALIDATION_TIMEOUT
        )
        project_path = Path(project_path)

        try:
            workspace = build_workspace(project_path, self.workspace_root)
        except SandboxUnavailable:
            raise

        command = docker_command(workspace, plan.command)
        text = ""
        timed_out = False
        exit_code = -1

        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=limit,
                env=minimal_env(),
                stdin=subprocess.DEVNULL,
            )
            text = (completed.stdout or "") + (completed.stderr or "")
            exit_code = completed.returncode
        except subprocess.TimeoutExpired as error:
            timed_out = True
            text = (
                (error.stdout or "") if isinstance(error.stdout, str) else ""
            )
            text += f"\nThe tests did not finish in {limit} seconds."
        except OSError as error:
            raise SandboxUnavailable(
                f"I could not start the sandbox: {error}"
            ) from error
        finally:
            cleanup(workspace)

        result = parse_output(plan.framework, text, exit_code)
        result.command = tuple(plan.command)
        result.location = f"sandbox copy of {project_path.name}"
        result.timed_out = timed_out

        if timed_out:
            result.exit_code = -1
            result.note = (
                f"The tests were stopped after {limit} seconds. They may "
                "need more time, or they may be stuck."
            )

        return result


__all__ = ["TestRunner", "parse_output"]

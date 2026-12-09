"""
Validation and test reports.

One report collects the static checks, the test plan, the test result and the
final status. The text form is written for a beginner.
"""

from dataclasses import dataclass, field

PASSED = "passed"
FAILED = "failed"
WARNING = "warning"
SKIPPED = "skipped"

STATUS_PASSED = "passed"
STATUS_FAILED = "failed"
STATUS_PARTIAL = "partially validated"
STATUS_NOT_TESTED = "not tested"
STATUS_BLOCKED = "blocked for safety"


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""

    @property
    def ok(self):
        return self.status in (PASSED, SKIPPED, WARNING)


@dataclass
class TestResult:
    framework: str = ""
    command: tuple = field(default_factory=tuple)
    location: str = ""
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    exit_code: int = 0
    timed_out: bool = False
    output: str = ""
    note: str = ""

    @property
    def ran(self):
        return bool(self.command) and not self.timed_out and self.exit_code >= 0

    def summary(self):
        if self.timed_out:
            return "The tests were stopped because they took too long."

        if not self.command:
            return self.note or "No tests were run."

        return (
            f"{self.passed} passed, {self.failed} failed, "
            f"{self.errors} errors, {self.skipped} skipped."
        )


@dataclass
class ValidationReport:
    project: str
    location: str
    files: tuple = field(default_factory=tuple)
    methods: tuple = field(default_factory=tuple)
    checks: tuple = field(default_factory=tuple)
    test_result: TestResult = None
    environment: str = ""
    notes: tuple = field(default_factory=tuple)
    status: str = STATUS_NOT_TESTED

    # ------------------------------------------------------------------

    def failed_checks(self):
        return [check for check in self.checks if check.status == FAILED]

    def warnings(self):
        return [check for check in self.checks if check.status == WARNING]

    def skipped_checks(self):
        return [check for check in self.checks if check.status == SKIPPED]

    def to_text(self):
        lines = [
            f"Validation report for {self.project}",
            f"Status: {self.status}",
            "Files checked: " + (", ".join(self.files) or "none"),
            "Methods used: " + (", ".join(self.methods) or "none"),
            f"Environment: {self.environment or 'none'}",
            "",
            "Checks:",
        ]

        marks = {
            PASSED: "ok",
            FAILED: "FAILED",
            WARNING: "warning",
            SKIPPED: "skipped",
        }

        for check in self.checks:
            detail = f" - {check.detail}" if check.detail else ""
            lines.append(
                f"  [{marks.get(check.status, check.status)}] "
                f"{check.name}{detail}"
            )

        if self.test_result is not None:
            lines.append("")
            lines.append("Tests:")

            if self.test_result.command:
                lines.append(
                    "  Command: " + " ".join(self.test_result.command)
                )

            lines.append("  " + self.test_result.summary())

            if self.test_result.note:
                lines.append("  Note: " + self.test_result.note)

            if self.test_result.output:
                lines.append("  Output (last part):")

                for line in self.test_result.output.strip().splitlines()[-12:]:
                    lines.append("    " + line)

        if self.notes:
            lines.append("")
            lines.append("Notes:")
            lines.extend(f"  - {note}" for note in self.notes)

        lines.append("")
        lines.append(self.explanation())

        return "\n".join(lines)

    def explanation(self):
        if self.status == STATUS_PASSED:
            return (
                "The checks passed. Read the notes: the code was still not "
                "written into your project by this report."
            )

        if self.status == STATUS_FAILED:
            return (
                "Something failed. Read the failed lines above, then ask me "
                "for a correction. I will not change a file by myself."
            )

        if self.status == STATUS_BLOCKED:
            return (
                "I stopped before running the tests because there is no safe "
                "sandbox on this computer. Only the static checks were done."
            )

        if self.status == STATUS_PARTIAL:
            return (
                "Some checks passed, but the code was not fully tested. "
                "This is not proof that the code works."
            )

        return (
            "The code was checked but not tested. Static checks cannot prove "
            "that the code works."
        )

    def to_dict(self):
        result = None

        if self.test_result is not None:
            result = {
                "framework": self.test_result.framework,
                "command": list(self.test_result.command),
                "passed": self.test_result.passed,
                "failed": self.test_result.failed,
                "errors": self.test_result.errors,
                "skipped": self.test_result.skipped,
                "exit_code": self.test_result.exit_code,
                "timed_out": self.test_result.timed_out,
            }

        return {
            "project": self.project,
            "location": self.location,
            "files": list(self.files),
            "methods": list(self.methods),
            "checks": [
                {"name": check.name, "status": check.status,
                 "detail": check.detail}
                for check in self.checks
            ],
            "test_result": result,
            "environment": self.environment,
            "status": self.status,
        }


def overall_status(checks, test_result=None, blocked=False):
    """The final status from the checks and the test result."""

    if blocked:
        return STATUS_BLOCKED

    for check in checks:
        if check.status == FAILED:
            return STATUS_FAILED

    if test_result is None or not test_result.command:
        return STATUS_PARTIAL if checks else STATUS_NOT_TESTED

    if test_result.timed_out:
        return STATUS_FAILED

    if test_result.failed or test_result.errors or test_result.exit_code != 0:
        return STATUS_FAILED

    return STATUS_PASSED

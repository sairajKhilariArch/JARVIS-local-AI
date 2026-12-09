"""
Workflow state.

A workflow records the request, the project, the stages, the proposal and the
final result. It changes nothing on disk by itself.
"""

import time
from dataclasses import dataclass, field

UNDERSTAND = "understand_project"
DETECT = "detect_language"
INSPECT = "inspect_files"
ANALYZE = "analyze_existing"
PLAN = "implementation_plan"
GENERATE = "generate_code"
PROPOSE = "prepare_proposal"
PRESENT = "present_changes"
APPLY = "apply_changes"
VERIFY = "verify_result"
VALIDATE = "static_validation"
DISCOVER = "discover_tests"
AWAIT_TESTS = "await_test_approval"
RUN_TESTS = "run_tests"
REPORT = "validation_report"

ANALYSIS_STAGES = (UNDERSTAND, DETECT, INSPECT, ANALYZE, PLAN)
CREATE_STAGES = ANALYSIS_STAGES + (
    GENERATE, PROPOSE, PRESENT, APPLY, VERIFY, VALIDATE, DISCOVER,
    AWAIT_TESTS, RUN_TESTS, REPORT,
)
MODIFY_STAGES = ANALYSIS_STAGES + (
    PROPOSE, PRESENT, APPLY, VERIFY, VALIDATE, DISCOVER,
    AWAIT_TESTS, RUN_TESTS, REPORT,
)

STAGE_TITLES = {
    UNDERSTAND: "understand the project",
    DETECT: "identify the language and frameworks",
    INSPECT: "inspect the relevant files",
    ANALYZE: "find existing code",
    PLAN: "prepare the implementation plan",
    GENERATE: "generate the code",
    PROPOSE: "prepare the change for approval",
    PRESENT: "show the plan and the changes",
    APPLY: "apply the approved change",
    VERIFY: "verify the result",
    VALIDATE: "check the code without running it",
    DISCOVER: "find the project tests",
    AWAIT_TESTS: "wait for test approval",
    RUN_TESTS: "run the tests in a sandbox",
    REPORT: "prepare the validation report",
}

PLANNING = "planning"
AWAITING_APPROVAL = "awaiting_approval"
AWAITING_TESTS = "awaiting_test_approval"
COMPLETED = "completed"
REJECTED = "rejected"
CANCELLED = "cancelled"
FAILED = "failed"


@dataclass
class Workflow:
    id: str
    request: str
    goal: str
    intent: str
    project: str = ""
    location: str = ""
    language: str = ""
    frameworks: tuple = field(default_factory=tuple)
    target_file: str = ""
    inspected_files: tuple = field(default_factory=tuple)
    existing_symbols: tuple = field(default_factory=tuple)
    stages: tuple = field(default_factory=tuple)
    completed: list = field(default_factory=list)
    stage_notes: dict = field(default_factory=dict)
    current: str = ""
    status: str = PLANNING
    proposal: object = None
    proposal_id: str = ""
    approval: str = "pending"
    plan_steps: tuple = field(default_factory=tuple)
    risks: tuple = field(default_factory=tuple)
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    result: str = ""
    validation: object = None
    test_plan: object = None
    written: bool = False
    approvals: list = field(default_factory=list)
    files_generated: list = field(default_factory=list)
    files_modified: list = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    # ------------------------------------------------------------------

    @property
    def pending_stages(self):
        return [stage for stage in self.stages if stage not in self.completed]

    def begin(self, stage):
        self.current = stage
        self.updated_at = time.time()

    def finish(self, stage, note=""):
        if stage not in self.completed:
            self.completed.append(stage)

        if note:
            self.stage_notes[stage] = note

        self.current = ""
        self.updated_at = time.time()

    def fail(self, stage, message):
        self.errors.append(f"{stage}: {message}")
        self.current = ""
        self.status = FAILED
        self.updated_at = time.time()

    def warn(self, message):
        self.warnings.append(str(message))
        self.updated_at = time.time()

    def needs_approval(self):
        return self.status == AWAITING_APPROVAL and self.proposal is not None

    def needs_test_approval(self):
        return self.status == AWAITING_TESTS

    # ------------------------------------------------------------------

    def to_text(self):
        """The state, the plan and the review text for the user."""

        lines = [
            f"Workflow {self.id}: {self.goal}",
            f"Status: {self.status}",
            f"Project: {self.project or 'not found'}"
            + (f" ({self.location})" if self.location else ""),
            f"Intent: {self.intent}",
        ]

        if self.language:
            lines.append(
                f"Language: {self.language}"
                + (
                    "; frameworks: " + ", ".join(self.frameworks)
                    if self.frameworks
                    else ""
                )
            )

        if self.target_file:
            lines.append(f"Target file: {self.target_file}")

        if self.inspected_files:
            lines.append("Files inspected: " + ", ".join(self.inspected_files))

        if self.existing_symbols:
            lines.append(
                "Existing code found: " + ", ".join(self.existing_symbols)
            )

        lines.append("")
        lines.append("Plan:")

        for index, stage in enumerate(self.stages, 1):
            mark = "done" if stage in self.completed else "waiting"

            if self.status == FAILED and self.current == stage:
                mark = "failed"

            title = STAGE_TITLES.get(stage, stage)
            note = self.stage_notes.get(stage, "")

            lines.append(
                f"  {index}. {title} [{mark}]" + (f" - {note}" if note else "")
            )

        if self.warnings:
            lines.append("")
            lines.append("Warnings:")
            lines.extend(f"  - {warning}" for warning in self.warnings)

        if self.errors:
            lines.append("")
            lines.append("Errors:")
            lines.extend(f"  - {error}" for error in self.errors)

        if self.proposal is not None:
            lines.append("")
            lines.append(self.proposal.to_text())
        elif self.result:
            lines.append("")
            lines.append(self.result)

        if self.validation is not None:
            lines.append("")
            lines.append(self.validation.to_text())

        if self.test_plan is not None and self.needs_test_approval():
            lines.append("")
            lines.append("Tests I can run:")
            lines.append(self.test_plan.to_text())
            lines.append("")
            lines.append(
                "Say 'run the tests' to start them in the sandbox, or "
                "'skip the tests' to finish without running them."
            )

        return "\n".join(lines)

    def to_dict(self):
        return {
            "id": self.id,
            "request": self.request,
            "goal": self.goal,
            "intent": self.intent,
            "project": self.project,
            "location": self.location,
            "language": self.language,
            "target_file": self.target_file,
            "stages": list(self.stages),
            "completed": list(self.completed),
            "current": self.current,
            "status": self.status,
            "proposal_id": self.proposal_id,
            "approval": self.approval,
            "written": self.written,
            "validation": (
                self.validation.to_dict()
                if self.validation is not None else None
            ),
            "approvals": list(self.approvals),
            "files_generated": list(self.files_generated),
            "files_modified": list(self.files_modified),
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }

"""
Workflow execution.

The engine runs the planned stages in order and stops at approval. It calls
the existing engines: project analysis, source selection, code generation
and the safe modification engine.
"""

import secrets
import time
from pathlib import Path

from config.settings import Settings
from development.errors import (
    HistoryError,
    ModificationError,
    ProjectError,
    SandboxUnavailable,
    StaleProposalError,
    ValidationError,
    WorkflowError,
)
from development.file_edit import read_text_file
from development.generator import CodeGenerator
from development.modifier import CodeModifier
from development.service import ProjectService
from development.task_history import DevelopmentHistory
from development.test_discovery import discover_tests
from development.test_runner import TestRunner
from development.validation import StaticValidator
from development.validation_report import (
    STATUS_NOT_TESTED,
    TestResult,
    ValidationReport,
    overall_status,
)
from development.workflow import (
    ANALYZE,
    APPLY,
    AWAIT_TESTS,
    AWAITING_APPROVAL,
    AWAITING_TESTS,
    CANCELLED,
    COMPLETED,
    CREATE_STAGES,
    DETECT,
    DISCOVER,
    FAILED,
    GENERATE,
    INSPECT,
    PLAN,
    PLANNING,
    PRESENT,
    PROPOSE,
    REJECTED,
    REPORT,
    RUN_TESTS,
    STAGE_TITLES,
    UNDERSTAND,
    VALIDATE,
    VERIFY,
    Workflow,
)
from development.workflow_plan import WorkflowPlanner


class WorkflowEngine:
    """Plans and runs one development workflow at a time."""

    def __init__(self, llm=None, service=None, generator=None, modifier=None,
                 planner=None, validator=None, runner=None, history=None):
        self.service = service if service is not None else ProjectService(llm=llm)
        self.generator = (
            generator if generator is not None
            else CodeGenerator(llm=llm, service=self.service)
        )
        self.modifier = (
            modifier if modifier is not None
            else CodeModifier(llm=llm, service=self.service)
        )
        self.planner = (
            planner if planner is not None else WorkflowPlanner(self.service)
        )
        self.validator = (
            validator if validator is not None
            else StaticValidator(self.service)
        )
        self.runner = runner if runner is not None else TestRunner()

        if history is not None:
            self.history = history
        elif Settings.DEVELOPMENT_MEMORY_ENABLED:
            # The database opens when the first task is saved, so a lazy
            # start does not create files.
            self.history = DevelopmentHistory()
        else:
            self.history = None

        self.workflows = {}
        self.current_id = None
        self._generated = {}

    # ------------------------------------------------------------------
    # public actions
    # ------------------------------------------------------------------

    def start(self, request, path=None):
        plan = self.planner.plan(request, path)

        workflow = Workflow(
            id=self._new_id(),
            request=plan.request,
            goal=plan.goal,
            intent=plan.intent,
            project=plan.project,
            location=plan.location,
            language=plan.language,
            frameworks=plan.frameworks,
            target_file=plan.target_file,
            inspected_files=plan.inspected_files,
            existing_symbols=plan.symbols,
            stages=plan.stages,
            plan_steps=plan.plan_steps,
            risks=plan.risks,
        )

        for warning in plan.warnings:
            workflow.warn(warning)

        self.workflows[workflow.id] = workflow
        self.current_id = workflow.id
        self._remember(workflow, "created", workflow.goal)

        result = self._run(workflow)
        self._remember(workflow)

        return result

    def status(self, workflow_id=None):
        workflow = self._select(workflow_id)

        if workflow is None:
            raise WorkflowError(
                "There is no development workflow yet. Start one with "
                "'start a workflow to ...'."
            )

        return workflow

    def approve(self, workflow_id=None, confirm=False):
        workflow = self._select(workflow_id)

        if workflow is None:
            raise WorkflowError("There is no workflow to approve.")

        if not workflow.needs_approval():
            raise WorkflowError(
                f"Workflow {workflow.id} is not waiting for approval "
                f"(status: {workflow.status})."
            )

        proposal = workflow.proposal

        try:
            result = self.modifier.apply(proposal, allow_critical=confirm)
        except StaleProposalError as error:
            self._drop_proposal(workflow)
            workflow.fail(APPLY, str(error))
            workflow.approval = "stale"
            self._note(workflow, "stale_proposal", str(error))
            self._remember(workflow)

            raise WorkflowError(
                f"Workflow {workflow.id} stopped: {error} Start a new "
                "workflow to get a fresh proposal."
            ) from error
        except ModificationError as error:
            if workflow.proposal is not None and workflow.proposal.critical:
                workflow.warn(str(error))

            raise WorkflowError(
                f"Workflow {workflow.id}: {error}"
            ) from error

        workflow.approval = "approved"
        workflow.written = True
        workflow.proposal = None
        workflow.approvals.append({
            "decision": "approved",
            "proposal": result.proposal_id,
            "time": time.time(),
        })
        workflow.files_modified.append(result.relative_path)
        workflow.finish(APPLY, f"Wrote {result.relative_path}")
        workflow.result = result.to_text()
        workflow.status = COMPLETED
        self._note(workflow, "approved", result.relative_path)
        self._note(workflow, "modification_applied", result.relative_path)
        self._verify(workflow, proposal)

        if workflow.status == FAILED:
            self._remember(workflow)

            return workflow

        try:
            self._stage(
                workflow, VALIDATE, lambda: self._static(workflow)
            )
            self._stage(
                workflow, DISCOVER, lambda: self._discover(workflow)
            )
        except ProjectError as error:
            workflow.fail(workflow.current or VALIDATE, str(error))
            self._remember(workflow)

            return workflow

        plan = workflow.test_plan

        if plan is None or not plan.command:
            workflow.finish(AWAIT_TESTS, "no runnable tests")
            workflow.finish(RUN_TESTS, "nothing to run")
            workflow.finish(REPORT)
            workflow.status = COMPLETED
            workflow.result += (
                " I found no tests to run, so I stopped after the static "
                "checks."
            )
            self._note(workflow, "no_tests", "the workflow finished")
            self._remember(workflow)

            return workflow

        workflow.status = AWAITING_TESTS
        workflow.begin(AWAIT_TESTS)
        self._remember(workflow)

        return workflow

    def approve_tests(self, workflow_id=None, timeout=None):
        """Run the tests after the user approves them."""

        workflow = self._select(workflow_id)

        if workflow is None:
            raise WorkflowError("There is no workflow to test.")

        if not workflow.needs_test_approval():
            raise WorkflowError(
                f"Workflow {workflow.id} is not waiting for test approval "
                f"(status: {workflow.status})."
            )

        workflow.begin(RUN_TESTS)
        blocked = False

        try:
            result = self.runner.run(
                workflow.location,
                workflow.test_plan,
                approved=True,
                timeout=timeout,
            )
        except SandboxUnavailable as error:
            blocked = True
            result = TestResult(note=str(error))
            workflow.warn(str(error))
        except ValidationError as error:
            result = TestResult(note=str(error))
            workflow.warn(str(error))

        workflow.finish(RUN_TESTS, result.summary())
        report = workflow.validation

        if report is None:
            report = ValidationReport(
                project=workflow.project, location=workflow.location
            )
            workflow.validation = report

        report.test_result = result
        report.status = overall_status(report.checks, result, blocked)

        workflow.finish(REPORT, report.status)
        workflow.status = COMPLETED
        workflow.result += "\n" + result.summary()
        self._note(
            workflow, "tests_run",
            f"{report.status}: {result.summary()}",
        )
        self._remember(workflow)

        return workflow

    def skip_tests(self, workflow_id=None):
        """Finish the workflow without running any test."""

        workflow = self._select(workflow_id)

        if workflow is None:
            raise WorkflowError("There is no workflow to finish.")

        if not workflow.needs_test_approval():
            raise WorkflowError(
                f"Workflow {workflow.id} is not waiting for test approval "
                f"(status: {workflow.status})."
            )

        workflow.finish(AWAIT_TESTS, "the user skipped the tests")
        workflow.finish(RUN_TESTS, "skipped")
        workflow.finish(REPORT, STATUS_NOT_TESTED)
        workflow.warn("The tests were not run.")

        if workflow.validation is not None:
            workflow.validation.status = STATUS_NOT_TESTED
            workflow.validation.test_result = TestResult(
                note="The tests were skipped, so the code was not tested."
            )

        workflow.status = COMPLETED
        workflow.result += (
            " I did not run the tests, so this code is not tested."
        )
        self._note(workflow, "tests_skipped", "the user skipped the tests")
        self._remember(workflow)

        return workflow

    def reject(self, workflow_id=None):
        workflow = self._select(workflow_id)

        if workflow is None:
            raise WorkflowError("There is no workflow to reject.")

        if not workflow.needs_approval():
            raise WorkflowError(
                f"Workflow {workflow.id} is not waiting for approval "
                f"(status: {workflow.status})."
            )

        self._drop_proposal(workflow)
        workflow.approval = "rejected"
        workflow.status = REJECTED
        workflow.approvals.append({
            "decision": "rejected", "time": time.time(),
        })
        workflow.finish(PRESENT, "Rejected by the user")
        workflow.result = (
            f"I rejected workflow {workflow.id}. No file was changed."
        )
        self._note(workflow, "rejected", "the user rejected the proposal")
        self._remember(workflow)

        return workflow

    def cancel(self, workflow_id=None):
        workflow = self._select(workflow_id)

        if workflow is None:
            raise WorkflowError("There is no workflow to cancel.")

        if workflow.written:
            raise WorkflowError(
                f"Workflow {workflow.id} already wrote a file, so it cannot "
                "be cancelled. Use 'rollback <file>' to undo the change."
            )

        if workflow.status in (COMPLETED, REJECTED, CANCELLED):
            raise WorkflowError(
                f"Workflow {workflow.id} is already {workflow.status}."
            )

        self._drop_proposal(workflow)
        workflow.status = CANCELLED
        workflow.result = (
            f"I cancelled workflow {workflow.id}. No file was changed."
        )
        self._note(workflow, "cancelled", "the user cancelled the workflow")
        self._remember(workflow)

        return workflow

    def resume(self, workflow_id=None):
        workflow = self._select(workflow_id)

        if workflow is None:
            raise WorkflowError("There is no workflow to resume.")

        if workflow.status == AWAITING_APPROVAL:
            self._revalidate(workflow)

            workflow.warn(
                "The proposal was checked again against the file on disk."
            )
            self._note(workflow, "resumed", "the proposal was rechecked")
            self._remember(workflow)

            return workflow

        if workflow.status == AWAITING_TESTS:
            workflow.warn("The tests still need your approval.")

            return workflow

        if workflow.status == FAILED:
            if workflow.written:
                raise WorkflowError(
                    "That workflow already wrote a file. Use rollback if "
                    "you want to undo it."
                )

            workflow.warn("Resumed after a failure.")
            self._note(workflow, "resumed", "after a failure")
            result = self._run(workflow)
            self._remember(result)

            return result

        raise WorkflowError(
            f"Workflow {workflow.id} is {workflow.status}, so there is "
            "nothing to resume."
        )

    def to_text(self, workflow_id=None):
        return self.status(workflow_id).to_text()

    # ------------------------------------------------------------------
    # stages
    # ------------------------------------------------------------------

    def _run(self, workflow):
        workflow.status = PLANNING
        workflow.errors.clear()
        self._generated.pop(workflow.id, None)

        try:
            self._stage(
                workflow, UNDERSTAND, lambda: self._understand(workflow)
            )
            self._stage(workflow, DETECT, lambda: self._detect(workflow))
            self._stage(workflow, INSPECT, lambda: self._inspect(workflow))
            self._stage(workflow, ANALYZE, lambda: self._analyze(workflow))
            self._stage(workflow, PLAN, lambda: self._plan(workflow))
            self._note(workflow, "planned", f"{len(workflow.plan_steps)} steps")
            self._remember(workflow)

            if workflow.intent == "explain":
                workflow.status = COMPLETED
                workflow.result = self._explanation_text(workflow)
                self._remember(workflow, "explained")

                return workflow

            if workflow.intent == "create":
                self._stage(
                    workflow, GENERATE,
                    lambda: self._generate(workflow),
                )

            self._stage(
                workflow, PROPOSE, lambda: self._propose(workflow)
            )
            self._stage(
                workflow, PRESENT, lambda: self._present(workflow)
            )
        except ProjectError as error:
            workflow.fail(workflow.current or "workflow", str(error))
            self._note(workflow, "failed", str(error))
            self._remember(workflow)
        except OSError:
            workflow.fail(
                workflow.current or "workflow",
                "permission denied while reading the project",
            )

        return workflow

    def _stage(self, workflow, stage, action):
        workflow.begin(stage)
        note = action()

        if note:
            workflow.finish(stage, note)
        else:
            workflow.finish(stage)

    def _understand(self, workflow):
        report = self.service.analyze(workflow.location)

        return f"{report.name}: {report.file_count} files"

    def _detect(self, workflow):
        if not workflow.language:
            report = self.service.analyze(workflow.location)
            workflow.language = next(iter(report.languages), "unknown")
            workflow.frameworks = report.frameworks

        return workflow.language

    def _inspect(self, workflow):
        if workflow.intent == "modify" and workflow.target_file:
            report = self.service.analyze(workflow.location)
            root = Path(report.location)
            target = self.service.paths.resolve_file(
                root, workflow.target_file
            )
            relative = target.relative_to(root).as_posix()

            if relative not in workflow.inspected_files:
                workflow.inspected_files = (relative,) + tuple(
                    name for name in workflow.inspected_files
                    if name != relative
                )

        return (
            ", ".join(workflow.inspected_files[:3])
            or "no related file found"
        )

    def _analyze(self, workflow):
        if not workflow.existing_symbols:
            report = self.service.analyze(workflow.location)
            target = workflow.target_file

            for info in self.service.scanner.scan(
                Path(report.location)
            ).files:
                if info.relative_path != target:
                    continue

                workflow.existing_symbols = tuple(
                    dict.fromkeys(info.classes + info.functions)
                )[:10]

        if workflow.existing_symbols:
            return (
                "found " + ", ".join(workflow.existing_symbols[:5])
            )

        return "nothing related found"

    def _plan(self, workflow):
        return f"{len(workflow.plan_steps)} steps"

    def _generate(self, workflow):
        result = self.generator.generate(workflow.goal, workflow.location)
        self._generated[workflow.id] = result

        if not workflow.language:
            workflow.language = result.language

        if not workflow.target_file:
            workflow.target_file = result.filename

        return f"{result.filename} ({result.language})"

    def _propose(self, workflow):
        if workflow.intent == "create":
            generated = self._generated.get(workflow.id)

            if generated is None:
                raise WorkflowError(
                    "I have no generated code to propose."
                )

            filename = generated.filename

            if generated.destination not in ("", "."):
                filename = f"{generated.destination}/{filename}"

            proposal = self.modifier.prepare(
                workflow.goal,
                workflow.location,
                filename,
                generated.code,
                reason=workflow.goal,
                explanation=generated.explanation,
                impact=(
                    "One new file; existing files are not changed."
                ),
                risks=workflow.risks,
            )
        else:
            proposal = self.modifier.propose(
                workflow.goal, workflow.location, workflow.target_file
            )

        workflow.proposal = proposal
        workflow.proposal_id = proposal.id
        workflow.target_file = proposal.relative_path

        if proposal.creation:
            workflow.files_generated.append(proposal.relative_path)

        self._note(
            workflow, "proposal_created",
            f"{proposal.id} for {proposal.relative_path}",
        )
        self._remember(workflow)

        return f"proposal {proposal.id} for {proposal.relative_path}"

    def _present(self, workflow):
        workflow.status = AWAITING_APPROVAL
        workflow.approval = "pending"
        self._note(workflow, "waiting_for_approval", "the proposal was shown")
        self._remember(workflow)

        return "waiting for your approval"

    def _verify(self, workflow, proposal):
        workflow.begin(VERIFY)

        try:
            report = self.service.analyze(workflow.location)
            root = Path(report.location)
            target = (root / proposal.relative_path).resolve()
            relative = target.relative_to(root.resolve()).as_posix()
            text = read_text_file(target)

            if text != proposal.proposed:
                workflow.fail(
                    VERIFY,
                    "the file on disk does not match the approved change",
                )

                return

            workflow.finish(VERIFY, f"{relative} checked on disk")
        except (ProjectError, OSError) as error:
            workflow.fail(VERIFY, str(error))

    def _static(self, workflow):
        files = (workflow.target_file,) if workflow.target_file else ()
        report = self.validator.validate(workflow.location, files=files)
        workflow.validation = report

        if workflow.validation.status == "failed":
            workflow.warn("A static check failed. Read the report.")

        return report.status

    def _discover(self, workflow):
        files = (workflow.target_file,) if workflow.target_file else ()
        plan = discover_tests(workflow.location, files)
        workflow.test_plan = plan

        if not plan.command:
            return plan.note or "no runnable tests"

        return f"{plan.framework}: {len(plan.files)} test files"

    def _explanation_text(self, workflow):
        lines = [
            f"I looked at {workflow.project} ({workflow.language})."
        ]

        if workflow.inspected_files:
            lines.append(
                "Related files: " + ", ".join(workflow.inspected_files)
            )

        if workflow.existing_symbols:
            lines.append(
                "Existing code: " + ", ".join(workflow.existing_symbols)
            )

        lines.append(
            "No change was proposed, so nothing was written. Tell me the "
            "change you want if you want a proposal."
        )

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # state helpers
    # ------------------------------------------------------------------

    def continue_task(self, task_id=None):
        """Start a fresh workflow for an unfinished saved task.

        The old proposal is never reused: a new plan and a new proposal are
        made from the current files, and approval is needed again.
        """

        if self.history is None:
            raise WorkflowError(
                "I have no development history, so I cannot continue a task."
            )

        task = self._saved_task(task_id)

        if task.status in ("completed", "cancelled"):
            raise WorkflowError(
                f"Task {task.id} is already {task.status}. Ask for a new "
                "workflow instead."
            )

        location = Path(task.location)

        if not location.is_dir():
            raise WorkflowError(
                f"The project folder for task {task.id} is gone: {location}"
            )

        workflow = self.start(task.request, str(location))
        self._note(workflow, "continued", f"from task {task.id}")
        self._remember(workflow)

        return workflow

    def _saved_task(self, task_id=None):
        try:
            if task_id:
                task = self.history.get_task(task_id)

                if task is None:
                    raise WorkflowError(f"I found no task called {task_id}.")

                return task

            unfinished = self.history.tasks(unfinished=True, limit=1)

            if unfinished:
                return unfinished[0]

            recent = self.history.tasks(limit=1)

            if recent:
                return recent[0]
        except HistoryError as error:
            raise WorkflowError(str(error)) from error

        raise WorkflowError(
            "I have no saved development task to continue."
        )

    def _note(self, workflow, kind, detail=""):
        if self.history is None:
            return

        try:
            self.history.add_event(workflow.id, kind, detail)
        except HistoryError:
            pass

    def _remember(self, workflow, kind=None, detail=""):
        if self.history is None:
            return

        try:
            self.history.record_workflow(workflow)

            if kind:
                self.history.add_event(workflow.id, kind, detail)
        except HistoryError as error:
            if not any("history" in warning for warning in workflow.warnings):
                workflow.warn(
                    f"I could not save this task to the history: {error}"
                )

    def _select(self, workflow_id=None):
        if workflow_id:
            wanted = str(workflow_id).strip().lower()

            if wanted in self.workflows:
                return self.workflows[wanted]

            for key, workflow in self.workflows.items():
                if key.startswith(wanted):
                    return workflow

            raise WorkflowError(f"I found no workflow called '{workflow_id}'.")

        if self.current_id is None:
            return None

        return self.workflows.get(self.current_id)

    def _drop_proposal(self, workflow):
        if workflow.proposal is not None:
            self.modifier.proposals.pop(workflow.proposal_id, None)

        workflow.proposal = None
        workflow.proposal_id = ""

    def _revalidate(self, workflow):
        proposal = workflow.proposal

        if proposal is None:
            raise WorkflowError(
                f"Workflow {workflow.id} has no proposal to check."
            )

        root = Path(proposal.location).resolve()
        target = (root / proposal.relative_path).resolve()

        if proposal.creation:
            if target.exists():
                self._drop_proposal(workflow)
                raise WorkflowError(
                    f"'{proposal.relative_path}' exists now, so the "
                    "proposal is stale. Start a new workflow."
                )

            return

        try:
            current = read_text_file(target)
        except ProjectError:
            current = None

        if current is None or proposal.stale(current):
            self._drop_proposal(workflow)
            raise WorkflowError(
                f"'{proposal.relative_path}' changed after the proposal "
                "was made. Start a new workflow to get a fresh proposal."
            )

    @staticmethod
    def _new_id():
        return secrets.token_hex(3)


__all__ = ["WorkflowEngine"]

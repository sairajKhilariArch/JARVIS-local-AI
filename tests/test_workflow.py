"""
Development workflow tests.

Every test uses a temporary project, a temporary backup folder and a fake
model. The real JARVIS files are never changed.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS
from config.settings import Settings
from development.errors import ProjectError, WorkflowError
from development.file_edit import BackupStore
from development.generator import CodeGenerator
from development.modifier import ApplyResult, CodeModifier
from development.paths import ProjectPaths
from development.service import ProjectService
from development.workflow import (
    ANALYSIS_STAGES,
    APPLY,
    AWAITING_APPROVAL,
    CANCELLED,
    COMPLETED,
    CREATE_STAGES,
    FAILED,
    GENERATE,
    MODIFY_STAGES,
    PRESENT,
    PROPOSE,
    REJECTED,
    VERIFY,
)
from development.workflow_commands import (
    WorkflowController,
    parse_workflow_command,
)
from development.workflow_engine import WorkflowEngine
from development.workflow_plan import WorkflowPlanner


CALCULATOR = '''"""Calculator helpers."""


def add(first, second):
    """Return the sum."""
    return first + second
'''

BETTER_CALCULATOR = CALCULATOR + '''

def multiply(first, second):
    """Return the product."""
    return first * second
'''

LOGIN_CODE = '''"""Login helpers."""


def check_login(user, password):
    """Return True when both values are present."""
    return bool(user and password)
'''


def code_answer():
    return json.dumps({
        "code": LOGIN_CODE,
        "language": "Python",
        "filename": "login.py",
        "destination": ".",
        "explanation": "A small login check.",
        "dependencies": [],
        "assumptions": ["No database is used yet."],
    })


def modify_answer():
    return json.dumps({
        "proposed_code": BETTER_CALCULATOR,
        "reason": "The user asked for a multiply function.",
        "explanation": "One function was added.",
        "impact": "Existing code is unchanged.",
        "risks": ["The new function is not tested."],
    })


def make_project(folder):
    root = Path(folder) / "demo"
    (root / "app").mkdir(parents=True)

    (root / "app" / "calculator.py").write_text(CALCULATOR, encoding="utf-8")
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / "requirements.txt").write_text("requests\n", encoding="utf-8")

    return root


class FakeLLM:
    def __init__(self, error=None):
        self.error = error
        self.messages = None
        self.calls = 0
        self.code = code_answer()
        self.modification = modify_answer()

    def generate(self, messages, temperature=None):
        self.calls += 1
        self.messages = messages

        if self.error is not None:
            raise self.error

        system = messages[0]["content"]

        if "You write one small source file" in system:
            return self.code

        return self.modification


class FakeGenerator:
    def __init__(self):
        self.calls = []

    def generate(self, instruction, path=None):
        from development.generator import CodeResult

        self.calls.append((instruction, path))

        return CodeResult(
            code=LOGIN_CODE,
            language="Python",
            filename="login.py",
            destination=".",
            explanation="A small login check.",
            project="demo",
        )


class FakeModifier:
    def __init__(self):
        self.propose_calls = []
        self.prepare_calls = []
        self.apply_calls = []
        self.proposals = {}

    def propose(self, instruction, project_path=None, file_name=None):
        from development.proposals import ModificationProposal

        self.propose_calls.append((instruction, project_path, file_name))

        proposal = ModificationProposal(
            id="abc12345",
            project="demo",
            location=str(project_path),
            relative_path=file_name or "app/calculator.py",
            instruction=instruction,
            original=CALCULATOR,
            proposed=BETTER_CALCULATOR,
        )
        self.proposals[proposal.id] = proposal

        return proposal

    def prepare(self, instruction, project_path, file_name, code, **extra):
        from development.proposals import ModificationProposal

        self.prepare_calls.append((instruction, file_name, code))

        proposal = ModificationProposal(
            id="def67890",
            project="demo",
            location=str(project_path),
            relative_path=file_name,
            instruction=instruction,
            original="",
            proposed=code,
            creation=True,
        )
        self.proposals[proposal.id] = proposal

        return proposal

    def apply(self, proposal, allow_critical=False):
        self.apply_calls.append(proposal.id)

        return ApplyResult(
            proposal_id=proposal.id,
            project="demo",
            relative_path=proposal.relative_path,
            backup_id="backup0001",
            applied_sha256="0" * 64,
        )


class WorkflowFixture(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.base = Path(self._folder.name)
        self.root = make_project(self.base)
        self.backups = self.base / "backups"

        for name, value in (
            ("PROJECT_ALLOWED_DIRECTORIES", (self.base,)),
            ("MODIFICATION_BACKUP_DIR", self.backups),
            ("DEVELOPMENT_MEMORY_ENABLED", False),
        ):
            patcher = patch.object(Settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.addCleanup(self._folder.cleanup)

        self.paths = ProjectPaths(roots=(self.base,), default=self.root)
        self.llm = FakeLLM()
        self.service = ProjectService(llm=self.llm, paths=self.paths)
        self.generator = CodeGenerator(llm=self.llm, service=self.service)
        self.modifier = CodeModifier(
            llm=self.llm,
            service=self.service,
            backups=BackupStore(self.backups),
        )
        self.planner = WorkflowPlanner(self.service)
        self.engine = WorkflowEngine(
            service=self.service,
            generator=self.generator,
            modifier=self.modifier,
            planner=self.planner,
        )
        self.controller = WorkflowController(engine=self.engine)

    def text(self, name="app/calculator.py"):
        return (self.root / name).read_text(encoding="utf-8")

    def start(self, goal="create a login system"):
        return self.controller.handle("start a workflow to " + goal)


class PlanningTests(WorkflowFixture):

    def test_create_plan(self):
        plan = self.planner.plan("create a login system")

        self.assertEqual(plan.intent, "create")
        self.assertEqual(plan.stages, CREATE_STAGES)
        self.assertEqual(plan.project, "demo")
        self.assertEqual(plan.language, "Python")
        self.assertEqual(len(plan.plan_steps), len(plan.stages))

    def test_related_files_are_selected(self):
        plan = self.planner.plan("create a calculator helper")

        self.assertIn("app/calculator.py", plan.inspected_files)
        self.assertIn("add", plan.symbols)

    def test_modify_plan_names_the_file(self):
        plan = self.planner.plan("fix a bug in app/calculator.py")

        self.assertEqual(plan.intent, "modify")
        self.assertEqual(plan.stages, MODIFY_STAGES)
        self.assertEqual(plan.target_file, "app/calculator.py")
        self.assertIn("app/calculator.py", plan.inspected_files)

    def test_modify_plan_finds_a_related_file(self):
        plan = self.planner.plan("fix the calculator bug")

        self.assertEqual(plan.intent, "modify")
        self.assertEqual(plan.target_file, "app/calculator.py")
        self.assertTrue(plan.warnings)

    def test_explain_plan_has_no_change_stages(self):
        plan = self.planner.plan("explain how authentication works")

        self.assertEqual(plan.intent, "explain")
        self.assertEqual(plan.stages, ANALYSIS_STAGES)
        self.assertNotIn(PROPOSE, plan.stages)

    def test_short_request(self):
        with self.assertRaises(WorkflowError):
            self.planner.plan("create login")

    def test_unsupported_language(self):
        with self.assertRaises(WorkflowError) as raised:
            self.planner.plan("create a COBOL login system")

        self.assertIn("COBOL", str(raised.exception))

    def test_missing_project(self):
        with self.assertRaises(ProjectError):
            self.planner.plan(
                "create a login system", str(self.base / "missing")
            )

    def test_modify_without_a_file(self):
        (self.root / "README.md").write_text("# Demo\n", encoding="utf-8")

        with self.assertRaises((WorkflowError, ProjectError)):
            self.planner.plan("fix the bug in my project")

    def test_plan_steps_are_ordered(self):
        plan = self.planner.plan("create a login system")
        titles = [title for title, _detail in plan.plan_steps]

        self.assertEqual(titles[0], "understand the project")
        self.assertIn("generate the code", titles)
        self.assertLess(
            titles.index("generate the code"),
            titles.index("apply the approved change"),
        )


class EngineTests(WorkflowFixture):

    def test_create_workflow_stops_for_approval(self):
        workflow = self.engine.start("create a login system")

        self.assertEqual(workflow.status, AWAITING_APPROVAL)
        self.assertEqual(workflow.intent, "create")
        self.assertIsNotNone(workflow.proposal)
        self.assertFalse((self.root / "login.py").exists())
        self.assertIn(APPLY, workflow.pending_stages)
        self.assertNotIn(PRESENT, workflow.pending_stages)
        self.assertIn(GENERATE, workflow.completed)

    def test_state_is_tracked(self):
        workflow = self.engine.start("create a login system")

        stop = workflow.stages.index(APPLY)

        for stage in workflow.stages[:stop]:
            self.assertIn(stage, workflow.completed, stage)

        for stage in workflow.stages[stop:]:
            self.assertNotIn(stage, workflow.completed, stage)

        self.assertEqual(workflow.current, "")
        self.assertEqual(workflow.stages, CREATE_STAGES)
        self.assertEqual(workflow.language, "Python")

    def test_modify_workflow_proposal(self):
        workflow = self.engine.start(
            "add a multiply function in app/calculator.py"
        )

        self.assertEqual(workflow.status, AWAITING_APPROVAL)
        self.assertEqual(workflow.target_file, "app/calculator.py")
        self.assertEqual(workflow.proposal.relative_path, "app/calculator.py")
        self.assertEqual(self.text(), CALCULATOR)

    def test_approve_writes_the_file(self):
        workflow = self.engine.start(
            "add a multiply function in app/calculator.py"
        )

        result = self.engine.approve(workflow.id)

        self.assertEqual(result.status, COMPLETED)
        self.assertTrue(result.written)
        self.assertIn(APPLY, result.completed)
        self.assertIn(VERIFY, result.completed)
        self.assertIn("multiply", self.text())
        self.assertIsNotNone(self.backups.exists())
        self.assertIn("I changed", result.result)

    def test_approve_creates_the_new_file(self):
        workflow = self.engine.start("create a login system")

        result = self.engine.approve(workflow.id)

        self.assertTrue((self.root / "login.py").exists())
        self.assertIn("check_login", self.text("login.py"))
        self.assertEqual(result.status, COMPLETED)

    def test_reject_changes_nothing(self):
        workflow = self.engine.start(
            "add a multiply function in app/calculator.py"
        )

        result = self.engine.reject(workflow.id)

        self.assertEqual(result.status, REJECTED)
        self.assertFalse(result.written)
        self.assertEqual(self.text(), CALCULATOR)
        self.assertIn("No file was changed", result.result)

    def test_cancel_changes_nothing(self):
        workflow = self.engine.start("create a login system")

        result = self.engine.cancel(workflow.id)

        self.assertEqual(result.status, CANCELLED)
        self.assertFalse((self.root / "login.py").exists())
        self.assertFalse(result.written)

    def test_cannot_approve_without_a_waiting_proposal(self):
        workflow = self.engine.start("create a login system")
        self.engine.reject(workflow.id)

        with self.assertRaises(WorkflowError):
            self.engine.approve(workflow.id)

    def test_engine_needs_a_workflow(self):
        with self.assertRaises(WorkflowError):
            self.engine.status()
        with self.assertRaises(WorkflowError):
            self.engine.approve()
        with self.assertRaises(WorkflowError):
            self.engine.resume()

    def test_stale_proposal_stops_the_approval(self):
        workflow = self.engine.start(
            "add a multiply function in app/calculator.py"
        )

        with open(self.root / "app" / "calculator.py", "a",
                  encoding="utf-8") as handle:
            handle.write("\n# newer work\n")

        changed = self.text()

        with self.assertRaises(WorkflowError) as raised:
            self.engine.approve(workflow.id)

        self.assertIn("stale", str(raised.exception).lower())
        self.assertEqual(self.text(), changed)
        self.assertEqual(self.engine.status(workflow.id).status, FAILED)
        self.assertIsNone(workflow.proposal)

    def test_stale_proposal_is_not_resumed(self):
        workflow = self.engine.start(
            "add a multiply function in app/calculator.py"
        )
        self.engine.proposal_file = None

        current = self.root / "app" / "calculator.py"
        current.write_text(CALCULATOR + "\n# edit\n", encoding="utf-8")

        with self.assertRaises(WorkflowError) as raised:
            self.engine.approve(workflow.id)

        self.assertIn("stale", str(raised.exception).lower())

    def test_resume_after_a_valid_proposal(self):
        workflow = self.engine.start("create a login system")

        result = self.engine.resume(workflow.id)

        self.assertEqual(result.status, AWAITING_APPROVAL)
        self.assertTrue(result.warnings)

    def test_resume_after_a_model_failure(self):
        self.llm.error = RuntimeError("LM Studio is off")
        workflow = self.engine.start("create a login system")

        self.assertEqual(workflow.status, FAILED)
        self.assertIn("LM Studio is off", workflow.errors[0])

        self.llm.error = None
        result = self.engine.resume(workflow.id)

        self.assertEqual(result.status, AWAITING_APPROVAL)

    def test_resume_after_write_is_refused(self):
        workflow = self.engine.start("create a login system")
        self.engine.approve(workflow.id)

        with self.assertRaises(WorkflowError):
            self.engine.resume(workflow.id)

    def test_cancel_after_write_is_refused(self):
        workflow = self.engine.start("create a login system")
        self.engine.approve(workflow.id)

        with self.assertRaises(WorkflowError):
            self.engine.cancel(workflow.id)

    def test_missing_file_is_reported(self):
        text = self.controller.handle(
            "start a workflow to fix a bug in missing.py"
        )

        self.assertIn("could not find", text)
        self.assertIn("failed", text)

    def test_explain_workflow_writes_nothing(self):
        text = self.controller.handle(
            "start a workflow to explain how authentication works"
        )

        self.assertIn("No change was proposed", text)
        self.assertFalse((self.root / "login.py").exists())

    def test_two_workflows_are_tracked(self):
        first = self.engine.start("create a login system")
        second = self.engine.start("add a multiply function in app/calculator.py")

        self.assertNotEqual(first.id, second.id)
        self.engine.status(first.id)
        self.assertEqual(
            self.engine.status(first.id).goal, "create a login system"
        )

    def test_unknown_workflow_id(self):
        self.engine.start("create a login system")

        with self.assertRaises(WorkflowError):
            self.engine.status("ffffff")

    def test_plan_is_shown_before_changes(self):
        text = self.start()

        self.assertIn("Plan:", text)
        self.assertIn("Nothing has been written", text)
        self.assertIn("waiting for your approval", text)
        self.assertFalse((self.root / "login.py").exists())

    def test_approval_reply_shows_the_result(self):
        self.start()
        text = self.controller.handle("approve the workflow")

        self.assertIn("I created", text)
        self.assertIn("completed", text)


class ComponentTests(WorkflowFixture):

    def test_generation_then_proposal(self):
        generator = FakeGenerator()
        modifier = FakeModifier()
        engine = WorkflowEngine(
            service=self.service,
            generator=generator,
            modifier=modifier,
            planner=self.planner,
        )

        workflow = engine.start("create a login system")

        self.assertEqual(len(generator.calls), 1)
        self.assertEqual(len(modifier.prepare_calls), 1)
        self.assertEqual(modifier.prepare_calls[0][1], "login.py")
        self.assertEqual(workflow.proposal_id, "def67890")

    def test_modification_uses_the_modifier_only(self):
        generator = FakeGenerator()
        modifier = FakeModifier()
        engine = WorkflowEngine(
            service=self.service,
            generator=generator,
            modifier=modifier,
            planner=self.planner,
        )

        engine.start("add a multiply function in app/calculator.py")

        self.assertEqual(generator.calls, [])
        self.assertEqual(len(modifier.propose_calls), 1)

    def test_nothing_is_applied_before_approval(self):
        modifier = FakeModifier()
        engine = WorkflowEngine(
            service=self.service,
            generator=FakeGenerator(),
            modifier=modifier,
            planner=self.planner,
        )

        workflow = engine.start("create a login system")

        self.assertEqual(modifier.apply_calls, [])
        self.assertFalse((self.root / "login.py").exists())

        engine.approve(workflow.id)

        self.assertEqual(modifier.apply_calls, ["def67890"])

    def test_explain_uses_no_generator_or_modifier(self):
        generator = FakeGenerator()
        modifier = FakeModifier()
        engine = WorkflowEngine(
            service=self.service,
            generator=generator,
            modifier=modifier,
            planner=self.planner,
        )

        engine.start("explain how authentication works")

        self.assertEqual(generator.calls, [])
        self.assertEqual(modifier.propose_calls, [])
        self.assertEqual(modifier.prepare_calls, [])

    def test_workflow_never_runs_code(self):
        for name in (
            "workflow.py", "workflow_plan.py", "workflow_engine.py",
            "workflow_commands.py",
        ):
            source = (ROOT / "development" / name).read_text(
                encoding="utf-8"
            )

            for word in (
                "subprocess", "os.system", "eval(", "exec(", "importlib",
                "__import__", "runpy",
            ):
                self.assertNotIn(word, source, f"{name}: {word}")


class CommandTests(unittest.TestCase):

    def test_start_commands(self):
        for text in (
            "start a workflow to add a login system",
            "start a development workflow to fix a bug",
            "run a development task: create a new API endpoint",
            "begin a coding job to refactor a module",
        ):
            command = parse_workflow_command(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], "start", text)
            self.assertTrue(command["goal"], text)

    def test_control_commands(self):
        for text, action in (
            ("workflow status", "status"),
            ("show workflow status", "status"),
            ("approve the workflow", "approve"),
            ("reject the workflow", "reject"),
            ("cancel the workflow", "cancel"),
            ("resume the workflow", "resume"),
        ):
            command = parse_workflow_command(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], action, text)

    def test_confirm_approval(self):
        command = parse_workflow_command("confirm approve the workflow")

        self.assertTrue(command["confirm"])

    def test_other_sentences_are_not_workflow_commands(self):
        for text in (
            "create a python calculator",
            "apply",
            "add a function in helper.py",
            "workflow",
            "",
        ):
            self.assertIsNone(parse_workflow_command(text), text)


class AssistantTests(WorkflowFixture):

    def make_jarvis(self):
        jarvis = JARVIS(workflows=self.controller)
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "A normal answer."

        return jarvis

    def test_workflow_request_is_answered_by_the_engine(self):
        jarvis = self.make_jarvis()

        text = jarvis.ask("start a workflow to create a login system")

        self.assertIn("Plan:", text)
        self.assertIn("Nothing has been written", text)
        jarvis.llm.generate.assert_not_called()
        self.assertFalse((self.root / "login.py").exists())

    def test_workflow_approval(self):
        jarvis = self.make_jarvis()

        jarvis.ask("start a workflow to create a login system")
        text = jarvis.ask("approve the workflow")

        self.assertIn("I created", text)
        self.assertTrue((self.root / "login.py").exists())

    def test_normal_question_reaches_the_model(self):
        jarvis = self.make_jarvis()

        self.assertEqual(jarvis.ask("What is Python?"), "A normal answer.")

    def test_settings_block(self):
        self.assertIsInstance(Settings.WORKFLOW_ENABLED, bool)


if __name__ == "__main__":
    unittest.main()

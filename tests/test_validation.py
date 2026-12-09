"""
Testing and validation tests.

Every test uses a temporary project. Test code is never run on the host: the
workflow tests use a fake runner, and the runner tests mock subprocess.
"""

import json
import subprocess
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
from development.errors import SandboxUnavailable, ValidationError, WorkflowError
from development.generator import CodeGenerator
from development.modifier import CodeModifier
from development.paths import ProjectPaths
from development.sandbox import (
    SandboxInfo,
    command_is_allowed,
    detect_sandbox,
    docker_command,
    minimal_env,
)
from development.service import ProjectService
from development.test_discovery import TestPlan, count_tests, discover_tests
from development.test_runner import TestRunner, parse_output
from development.validation import StaticValidator
from development.validation_report import (
    STATUS_BLOCKED,
    STATUS_FAILED,
    STATUS_NOT_TESTED,
    STATUS_PARTIAL,
    STATUS_PASSED,
    TestResult,
    ValidationReport,
    overall_status,
)
from development.workflow import (
    AWAITING_TESTS,
    COMPLETED,
    REPORT,
    RUN_TESTS,
    VALIDATE,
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


def subtract(first, second):
    """Return the difference."""
    return first - second
'''

BROKEN = '''def broken(:
    return 1
'''

SECRET = 'API_KEY = "abcdef1234567890"\n'

TEST_FILE = '''import unittest

from app.calculator import add


class CalculatorTests(unittest.TestCase):

    def test_add(self):
        self.assertEqual(add(2, 3), 5)
'''


def make_project(folder, with_tests=False, with_pytest=False):
    root = Path(folder) / "demo"
    (root / "app").mkdir(parents=True)

    (root / "app" / "calculator.py").write_text(CALCULATOR, encoding="utf-8")
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / "requirements.txt").write_text("requests\n", encoding="utf-8")

    if with_tests:
        (root / "tests").mkdir()
        (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (root / "tests" / "test_calculator.py").write_text(
            TEST_FILE, encoding="utf-8"
        )

    if with_pytest:
        (root / "pytest.ini").write_text(
            "[pytest]\ntestpaths = tests\n", encoding="utf-8"
        )

    return root


class FakeLLM:
    def generate(self, messages, temperature=None):
        return json.dumps({
            "proposed_code": CALCULATOR + "\n\ndef multiply(a, b):\n"
            "    return a * b\n",
            "reason": "Add a function.",
            "explanation": "One function added.",
            "impact": "No other change.",
            "risks": [],
        })


def snapshot(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*") if path.is_file()
    }


class LocalFixture(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.base = Path(self._folder.name)
        self.addCleanup(self._folder.cleanup)

        for name, value in (
            ("PROJECT_ALLOWED_DIRECTORIES", (self.base,)),
            ("DEVELOPMENT_MEMORY_ENABLED", False),
        ):
            patcher = patch.object(Settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def project(self, **options):
        return make_project(self.base, **options)

    def paths(self, root):
        return ProjectPaths(roots=(self.base,), default=root)

    def service(self, root):
        return ProjectService(llm=FakeLLM(), paths=self.paths(root))

    def validate(self, root, files):
        return StaticValidator(self.service(root)).validate(
            root, files=files
        )


class StaticValidationTests(LocalFixture):

    def test_valid_file_passes(self):
        root = self.project()
        report = self.validate(root, ("app/calculator.py",))

        self.assertEqual(report.status, STATUS_PARTIAL)
        names = [check.name for check in report.checks]
        self.assertIn("app/calculator.py: syntax", names)
        self.assertFalse(report.failed_checks())
        self.assertIn("python syntax check", report.methods)

    def test_syntax_error_fails(self):
        root = self.project()
        (root / "app" / "broken.py").write_text(BROKEN, encoding="utf-8")

        report = self.validate(root, ("app/broken.py",))
        failed = report.failed_checks()

        self.assertEqual(report.status, STATUS_FAILED)
        self.assertTrue(failed)
        self.assertIn("syntax", failed[0].name)
        self.assertIn("line 1", failed[0].detail)

    def test_empty_file_fails(self):
        root = self.project()
        (root / "app" / "empty.py").write_text("", encoding="utf-8")

        report = self.validate(root, ("app/empty.py",))

        self.assertEqual(report.status, STATUS_FAILED)

    def test_secret_is_failed(self):
        root = self.project()
        (root / "app" / "secret.py").write_text(SECRET, encoding="utf-8")

        report = self.validate(root, ("app/secret.py",))

        self.assertEqual(report.status, STATUS_FAILED)
        self.assertTrue(
            any("secret" in check.name for check in report.failed_checks())
        )

    def test_risky_call_is_a_warning(self):
        root = self.project()
        (root / "app" / "risky.py").write_text(
            "def run(text):\n    return eval(text)\n", encoding="utf-8"
        )

        report = self.validate(root, ("app/risky.py",))
        warnings = report.warnings()

        self.assertTrue(any("risky" in check.name for check in warnings))
        self.assertEqual(report.status, STATUS_PARTIAL)

    def test_unknown_import_is_a_warning(self):
        root = self.project()
        (root / "app" / "dep.py").write_text(
            "import unknown_package\n", encoding="utf-8"
        )

        report = self.validate(root, ("app/dep.py",))
        warnings = report.warnings()

        self.assertTrue(any("import" in check.name for check in warnings))
        self.assertIn("unknown_package", warnings[0].detail)

    def test_known_imports_pass(self):
        report = self.validate(make_project(self.base), ("app/calculator.py",))

        self.assertFalse(
            [check for check in report.checks if "import" in check.name
             and check.status == "warning"]
        )

    def test_non_python_basic_check(self):
        root = self.project()
        (root / "app" / "page.js").write_text(
            "function start() { return 1; }\n", encoding="utf-8"
        )

        report = self.validate(root, ("app/page.js",))

        self.assertTrue(
            any("basic" in check.detail for check in report.checks)
        )

    def test_lint_is_skipped(self):
        report = self.validate(make_project(self.base), ("app/calculator.py",))

        lint = [check for check in report.checks if check.name == "lint"]

        self.assertEqual(lint[0].status, "skipped")

    def test_binary_file_is_reported(self):
        root = self.project()
        (root / "app" / "blob.py").write_bytes(b"\x00\x01")

        report = self.validate(root, ("app/blob.py",))

        self.assertEqual(report.status, STATUS_FAILED)

    def test_missing_file_is_reported(self):
        report = self.validate(make_project(self.base), ("app/missing.py",))

        self.assertEqual(report.status, STATUS_FAILED)

    def test_no_files(self):
        report = self.validate(make_project(self.base), ())

        self.assertEqual(report.status, STATUS_PARTIAL)
        self.assertTrue(
            any(check.name == "files" for check in report.checks)
        )


class ReportTests(LocalFixture):

    def test_text_is_beginner_friendly(self):
        report = self.validate(make_project(self.base), ("app/calculator.py",))
        text = report.to_text()

        self.assertIn("Validation report for demo", text)
        self.assertIn("Status:", text)
        self.assertIn("Environment:", text)
        self.assertIn("do not run the code", text)

    def test_failed_text_says_what_to_do(self):
        root = self.project()
        (root / "app" / "broken.py").write_text(BROKEN, encoding="utf-8")

        text = self.validate(root, ("app/broken.py",)).to_text()

        self.assertIn("FAILED", text)
        self.assertIn("I will not change a file", text)

    def test_status_helper(self):
        from development.validation_report import Check, PASSED

        self.assertEqual(
            overall_status([Check("a", PASSED)]), STATUS_PARTIAL
        )
        self.assertEqual(
            overall_status([Check("a", "failed")]), STATUS_FAILED
        )
        self.assertEqual(
            overall_status([], blocked=True), STATUS_BLOCKED
        )

        result = TestResult(
            command=("python", "-m", "unittest"), passed=3, exit_code=0
        )
        self.assertEqual(
            overall_status([], result), STATUS_PASSED
        )

        result = TestResult(
            command=("python", "-m", "unittest"), failed=1, exit_code=1
        )
        self.assertEqual(
            overall_status([], result), STATUS_FAILED
        )

    def test_dict(self):
        report = self.validate(make_project(self.base), ("app/calculator.py",))
        data = report.to_dict()

        self.assertEqual(data["project"], "demo")
        self.assertIn("app/calculator.py", data["files"])
        self.assertEqual(data["status"], STATUS_PARTIAL)


class DiscoveryTests(LocalFixture):

    def test_unittest_tests(self):
        root = self.project(with_tests=True)
        plan = discover_tests(root, ("app/calculator.py",))

        self.assertEqual(plan.framework, "unittest")
        self.assertTrue(plan.supported)
        self.assertEqual(plan.command[:4], ("python", "-m", "unittest", "discover"))
        self.assertIn("tests/test_calculator.py", plan.files)
        self.assertIn("tests/test_calculator.py", plan.relevant)

    def test_pytest_configuration(self):
        root = self.project(with_tests=True, with_pytest=True)
        plan = discover_tests(root)

        self.assertEqual(plan.framework, "pytest")
        self.assertEqual(plan.command, ("python", "-m", "pytest", "-q"))
        self.assertIn("pytest", plan.note)

    def test_no_tests(self):
        plan = discover_tests(self.project())

        self.assertFalse(plan.command)
        self.assertIn("no tests", plan.note.lower())

    def test_npm_tests_are_not_run(self):
        root = self.project()
        (root / "package.json").write_text(
            json.dumps({"scripts": {"test": "jest"}}), encoding="utf-8"
        )

        plan = discover_tests(root)

        self.assertEqual(plan.framework, "npm")
        self.assertFalse(plan.supported)
        self.assertIn("only Python tests", plan.note)

    def test_rust_and_go(self):
        root = self.project()
        (root / "go.mod").write_text("module demo\n", encoding="utf-8")

        plan = discover_tests(root)

        self.assertEqual(plan.framework, "go")
        self.assertFalse(plan.supported)

    def test_count(self):
        self.assertEqual(count_tests(self.project(with_tests=True)), 1)

    def test_plan_text(self):
        text = discover_tests(self.project(with_tests=True)).to_text()

        self.assertIn("Test framework: unittest", text)
        self.assertIn("Command: python -m unittest discover -v", text)


class SandboxTests(unittest.TestCase):

    def test_allowed_commands(self):
        self.assertTrue(
            command_is_allowed(("python", "-m", "unittest", "discover"))
        )
        self.assertTrue(
            command_is_allowed(("python", "-m", "pytest", "-q"))
        )

    def test_blocked_commands(self):
        for command in (
            ("bash", "-c", "rm -rf /"),
            ("python", "evil.py"),
            ("pip", "install", "requests"),
            (),
        ):
            self.assertFalse(command_is_allowed(command), command)

    def test_environment_is_stripped(self):
        with patch.dict(
            "os.environ",
            {"PATH": "C:\\x", "SECRET_TOKEN": "top-secret",
             "OPENAI_API_KEY": "sk-123"},
            clear=True,
        ):
            env = minimal_env()

        self.assertIn("PATH", env)
        self.assertNotIn("SECRET_TOKEN", env)
        self.assertNotIn("OPENAI_API_KEY", env)

    def test_no_sandbox_configured(self):
        with patch.object(Settings, "VALIDATION_SANDBOX", "none"):
            info = detect_sandbox()

        self.assertFalse(info.available)
        self.assertIn("No sandbox", info.detail)

    def test_docker_available(self):
        completed = subprocess.CompletedProcess(
            args=(), returncode=0, stdout="24.0.7\n", stderr=""
        )

        with patch.object(Settings, "VALIDATION_SANDBOX", "docker"):
            with patch(
                "development.sandbox.subprocess.run", return_value=completed
            ):
                info = detect_sandbox()

        self.assertTrue(info.available)
        self.assertIn("Docker", info.detail)

    def test_docker_missing(self):
        with patch.object(Settings, "VALIDATION_SANDBOX", "docker"):
            with patch(
                "development.sandbox.subprocess.run",
                side_effect=FileNotFoundError("docker"),
            ):
                info = detect_sandbox()

        self.assertFalse(info.available)
        self.assertIn("not available", info.detail)

    def test_docker_command_has_limits(self):
        command = docker_command("C:/tmp/ws/project", ("python", "-m", "pytest"))

        self.assertEqual(command[:3], ["docker", "run", "--rm"])
        self.assertIn("--network", command)
        self.assertIn("none", command)
        self.assertIn("--memory", command)
        self.assertIn("512m", command)
        self.assertIn("--pids-limit", command)
        self.assertEqual(command[-3:], ["python", "-m", "pytest"])


class RunnerTests(LocalFixture):

    def setUp(self):
        super().setUp()
        self.root = self.project(with_tests=True)
        self.sandbox = SandboxInfo(
            True, "docker", "Docker 24", "python:3.12-slim"
        )
        self.plan = discover_tests(self.root, ("app/calculator.py",))
        self.workspace = self.base / "ws"

    def runner(self):
        return TestRunner(sandbox=self.sandbox, workspace_root=self.workspace)

    def test_approval_is_required(self):
        with self.assertRaises(ValidationError) as raised:
            self.runner().run(self.root, self.plan)

        self.assertIn("approval", str(raised.exception))

    def test_sandbox_is_required(self):
        runner = TestRunner(
            sandbox=SandboxInfo(False, "none", "no sandbox"),
            workspace_root=self.workspace,
        )

        with self.assertRaises(SandboxUnavailable):
            runner.run(self.root, self.plan, approved=True)

    def test_unsafe_command_is_blocked(self):
        plan = TestPlan(
            framework="bash",
            command=("bash", "-c", "curl example.com"),
            supported=True,
        )

        with self.assertRaises(ValidationError) as raised:
            self.runner().run(self.root, plan, approved=True)

        self.assertIn("will not run", str(raised.exception))

    def test_unsupported_plan_raises(self):
        plan = TestPlan(
            framework="npm",
            command=("npm", "test"),
            note="npm is not supported",
        )

        with self.assertRaises(ValidationError):
            self.runner().run(self.root, plan, approved=True)

    def test_no_command_returns_a_note(self):
        result = self.runner().run(
            self.root, TestPlan(note="no tests"), approved=True
        )

        self.assertEqual(result.command, ())
        self.assertIn("no tests", result.note)

    def test_test_result_is_parsed(self):
        completed = subprocess.CompletedProcess(
            args=(), returncode=0,
            stdout="Ran 3 tests in 0.010s\n\nOK\n",
            stderr="",
        )

        with patch(
            "development.test_runner.subprocess.run", return_value=completed
        ) as run:
            result = self.runner().run(
                self.root, self.plan, approved=True
            )

        self.assertEqual(result.passed, 3)
        self.assertEqual(result.failed, 0)
        self.assertEqual(result.exit_code, 0)

        command = run.call_args.args[0]

        self.assertEqual(command[0], "docker")
        self.assertNotIn("SECRET", " ".join(command))

        self.assertFalse(self.workspace.exists())

    def test_timeout_is_handled(self):
        with patch(
            "development.test_runner.subprocess.run",
            side_effect=subprocess.TimeoutExpired("docker", 120),
        ):
            result = self.runner().run(
                self.root, self.plan, approved=True, timeout=5
            )

        self.assertTrue(result.timed_out)
        self.assertEqual(result.exit_code, -1)
        self.assertIn("stopped after 5 seconds", result.note)
        self.assertFalse(self.workspace.exists())

    def test_project_is_unchanged(self):
        before = snapshot(self.root)
        completed = subprocess.CompletedProcess(
            args=(), returncode=0, stdout="Ran 1 test\nOK\n", stderr=""
        )

        with patch(
            "development.test_runner.subprocess.run", return_value=completed
        ):
            self.runner().run(self.root, self.plan, approved=True)

        self.assertEqual(before, snapshot(self.root))

    def test_environment_has_no_secrets(self):
        completed = subprocess.CompletedProcess(
            args=(), returncode=0, stdout="OK\n", stderr=""
        )

        with patch.dict(
            "os.environ", {"PATH": "C:\\x", "API_KEY": "sk-secret"}, clear=True
        ):
            with patch(
                "development.test_runner.subprocess.run",
                return_value=completed,
            ) as run:
                self.runner().run(self.root, self.plan, approved=True)

        env = run.call_args.kwargs["env"]

        self.assertNotIn("API_KEY", env)
        self.assertNotIn("sk-secret", str(env))

    def test_parse_unittest_output(self):
        result = parse_output(
            "unittest",
            "Ran 5 tests in 1.2s\n\nFAILED (failures=1, errors=1)\n",
            1,
        )

        self.assertEqual(result.passed, 3)
        self.assertEqual(result.failed, 1)
        self.assertEqual(result.errors, 1)

    def test_parse_pytest_output(self):
        result = parse_output(
            "pytest", "3 passed, 1 failed, 1 skipped in 0.4s\n", 1
        )

        self.assertEqual(result.passed, 3)
        self.assertEqual(result.failed, 1)
        self.assertEqual(result.skipped, 1)


class FakeRunner:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def run(self, project_path, plan, approved=False, timeout=None):
        self.calls.append((project_path, approved))

        if self.error is not None:
            raise self.error

        if self.result is not None:
            return self.result

        return TestResult(
            framework="unittest",
            command=("python", "-m", "unittest", "discover", "-v"),
            passed=3,
            exit_code=0,
            output="Ran 3 tests in 0.01s\n\nOK\n",
        )


class WorkflowIntegrationTests(LocalFixture):

    def setUp(self):
        super().setUp()
        self.root = self.project(with_tests=True)
        self.backups = self.base / "backups"

        patcher = patch.object(
            Settings, "MODIFICATION_BACKUP_DIR", self.backups
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.service = self.service(self.root)
        self.modifier = CodeModifier(
            llm=FakeLLM(),
            service=self.service,
            backups=__import__(
                "development.file_edit", fromlist=["BackupStore"]
            ).BackupStore(self.backups),
        )

    def engine(self, runner=None):
        return WorkflowEngine(
            service=self.service,
            generator=CodeGenerator(llm=FakeLLM(), service=self.service),
            modifier=self.modifier,
            planner=WorkflowPlanner(self.service),
            runner=runner if runner is not None else FakeRunner(),
        )

    def approved_workflow(self, engine):
        workflow = engine.start(
            "add a multiply function in app/calculator.py"
        )
        return engine.approve(workflow.id)

    def test_validation_follows_approval(self):
        engine = self.engine()
        workflow = self.approved_workflow(engine)

        self.assertIn(VALIDATE, workflow.completed)
        self.assertEqual(workflow.status, AWAITING_TESTS)
        self.assertIsNotNone(workflow.validation)
        self.assertIn("syntax", " ".join(
            check.name for check in workflow.validation.checks
        ))

    def test_test_approval_is_needed(self):
        runner = FakeRunner()
        engine = self.engine(runner)
        workflow = self.approved_workflow(engine)

        self.assertEqual(runner.calls, [])
        self.assertIn("run the tests", workflow.to_text())

    def test_tests_run_after_approval(self):
        runner = FakeRunner()
        engine = self.engine(runner)
        self.approved_workflow(engine)

        workflow = engine.approve_tests()

        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(workflow.status, COMPLETED)
        self.assertEqual(workflow.validation.status, STATUS_PASSED)
        self.assertIn(RUN_TESTS, workflow.completed)
        self.assertIn(REPORT, workflow.completed)
        self.assertEqual(workflow.validation.test_result.passed, 3)

    def test_failed_tests_are_reported(self):
        runner = FakeRunner(result=TestResult(
            framework="unittest",
            command=("python", "-m", "unittest", "discover"),
            failed=2,
            exit_code=1,
            output="FAILED (failures=2)",
        ))
        engine = self.engine(runner)
        self.approved_workflow(engine)

        workflow = engine.approve_tests()

        self.assertEqual(workflow.validation.status, STATUS_FAILED)
        self.assertIn("2 failed", workflow.to_text())

    def test_blocked_sandbox_is_reported(self):
        runner = FakeRunner(error=SandboxUnavailable("no sandbox here"))
        engine = self.engine(runner)
        self.approved_workflow(engine)

        workflow = engine.approve_tests()

        self.assertEqual(workflow.validation.status, STATUS_BLOCKED)
        self.assertTrue(workflow.warnings)
        self.assertIn("sandbox", workflow.to_text().lower())

    def test_skip_tests(self):
        engine = self.engine()
        self.approved_workflow(engine)

        workflow = engine.skip_tests()

        self.assertEqual(workflow.status, COMPLETED)
        self.assertEqual(workflow.validation.status, STATUS_NOT_TESTED)
        self.assertIn("did not run the tests", workflow.result)

    def test_test_approval_needs_the_right_state(self):
        engine = self.engine()
        workflow = engine.start("create a login system")

        with self.assertRaises(WorkflowError):
            engine.approve_tests(workflow.id)

        with self.assertRaises(WorkflowError):
            engine.skip_tests(workflow.id)

    def test_no_tests_finishes_the_workflow(self):
        (self.root / "tests" / "test_calculator.py").unlink()
        (self.root / "tests" / "__init__.py").unlink()
        (self.root / "tests").rmdir()

        engine = self.engine()
        self.approved_workflow(engine)
        workflow = engine.status()

        self.assertEqual(workflow.status, COMPLETED)
        self.assertIn("no tests to run", workflow.result)

    def test_validation_warning_does_not_block_the_report(self):
        engine = self.engine()

        workflow = engine.start(
            "add a multiply function in app/calculator.py"
        )

        # A secret in another file must not stop the workflow.
        (self.root / "app" / "secret.py").write_text(
            SECRET, encoding="utf-8"
        )

        workflow = engine.approve(workflow.id)

        self.assertEqual(workflow.status, AWAITING_TESTS)
        self.assertEqual(workflow.validation.status, STATUS_PARTIAL)

    def test_cancellation_after_write_is_refused(self):
        engine = self.engine()
        self.approved_workflow(engine)

        with self.assertRaises(WorkflowError):
            engine.cancel()

    def test_text_shows_tests_and_report(self):
        engine = self.engine()
        self.approved_workflow(engine)

        text = engine.to_text()

        self.assertIn("Validation report", text)
        self.assertIn("Test framework: unittest", text)

    def test_runner_receives_approved_flag(self):
        runner = FakeRunner()
        engine = self.engine(runner)
        self.approved_workflow(engine)
        engine.approve_tests()

        self.assertTrue(runner.calls[0][1])


class CommandTests(unittest.TestCase):

    def test_test_commands(self):
        for text, action in (
            ("run the tests", "run_tests"),
            ("approve the tests", "run_tests"),
            ("skip the tests", "skip_tests"),
            ("do not run the tests", "skip_tests"),
        ):
            command = parse_workflow_command(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], action, text)

    def test_other_sentences(self):
        for text in ("run the workflow", "tests", "start the tests soon"):
            self.assertIsNone(parse_workflow_command(text), text)


class AssistantTests(LocalFixture):

    def test_tests_approval_reaches_the_workflow(self):
        root = self.project(with_tests=True)
        backups = self.base / "backups"

        with patch.object(Settings, "MODIFICATION_BACKUP_DIR", backups):
            service = self.service(root)
            modifier = CodeModifier(
                llm=FakeLLM(),
                service=service,
                backups=__import__(
                    "development.file_edit", fromlist=["BackupStore"]
                ).BackupStore(backups),
            )
            engine = WorkflowEngine(
                service=service,
                generator=CodeGenerator(llm=FakeLLM(), service=service),
                modifier=modifier,
                planner=WorkflowPlanner(service),
                runner=FakeRunner(),
            )
            jarvis = JARVIS(
                workflows=WorkflowController(engine=engine)
            )
            jarvis.llm = MagicMock()

            jarvis.ask(
                "start a workflow to add a multiply function in "
                "app/calculator.py"
            )
            text = jarvis.ask("approve the workflow")
            self.assertIn("run the tests", text)

            text = jarvis.ask("run the tests")
            self.assertIn("Validation report", text)
            jarvis.llm.generate.assert_not_called()

    def test_settings(self):
        self.assertIsInstance(Settings.VALIDATION_ENABLED, bool)
        self.assertTrue(Settings.VALIDATION_DOCKER_IMAGE)


class NeverExecutesTests(unittest.TestCase):

    def test_validation_modules_do_not_run_code(self):
        for name in ("validation.py", "test_discovery.py",
                     "validation_report.py"):
            source = (ROOT / "development" / name).read_text(encoding="utf-8")

            for word in ("eval(", "exec(", "os.system", "importlib"):
                self.assertNotIn(word, source, f"{name}: {word}")

    def test_runner_only_uses_docker(self):
        source = (ROOT / "development" / "test_runner.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("docker_command", source)
        self.assertNotIn("os.system", source)
        self.assertNotIn("shell=True", source)


if __name__ == "__main__":
    unittest.main()

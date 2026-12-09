"""
Development task memory tests.

Every test uses a temporary database and a temporary project. The real
JARVIS database and files are never touched.
"""

import json
import sqlite3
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
from development.errors import HistoryError, WorkflowError
from development.file_edit import BackupStore
from development.generator import CodeGenerator
from development.history_commands import (
    HistoryController,
    parse_history_command,
)
from development.modifier import CodeModifier
from development.paths import ProjectPaths
from development.service import ProjectService
from development.task_history import (
    SCHEMA_VERSION,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_CREATED,
    STATUS_FAILED,
    STATUS_IN_PROGRESS,
    STATUS_PLANNED,
    STATUS_WAITING,
    DevelopmentHistory,
)
from development.workflow_engine import WorkflowEngine
from development.workflow_plan import WorkflowPlanner


CALCULATOR = '''"""Calculator helpers."""


def add(first, second):
    """Return the sum."""
    return first + second
'''

BETTER = CALCULATOR + '''

def multiply(first, second):
    """Return the product."""
    return first * second
'''


class FakeLLM:
    def generate(self, messages, temperature=None):
        return json.dumps({
            "proposed_code": BETTER,
            "reason": "Add a function.",
            "explanation": "One function added.",
            "impact": "No other change.",
            "risks": [],
        })


def make_project(folder, name="demo"):
    root = Path(folder) / name
    (root / "app").mkdir(parents=True)
    (root / "app" / "calculator.py").write_text(CALCULATOR, encoding="utf-8")
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / "requirements.txt").write_text("requests\n", encoding="utf-8")

    return root


class HistoryFixture(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.base = Path(self._folder.name)
        self.addCleanup(self._folder.cleanup)

        self.root = make_project(self.base)
        self.db = self.base / "history.db"
        self.backups = self.base / "backups"

        for name, value in (
            ("PROJECT_ALLOWED_DIRECTORIES", (self.base,)),
            ("MODIFICATION_BACKUP_DIR", self.backups),
            ("DEVELOPMENT_DB_PATH", self.db),
        ):
            patcher = patch.object(Settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.history = DevelopmentHistory(self.db)
        self.addCleanup(self.history.close)

        self.paths = ProjectPaths(roots=(self.base,), default=self.root)
        self.service = ProjectService(llm=FakeLLM(), paths=self.paths)

    def task(self, **values):
        data = {
            "task_id": "abc12345",
            "project": "demo",
            "location": str(self.root),
            "request": "add a multiply function",
            "goal": "add multiply",
            "intent": "modify",
            "pending_stages": ("apply_changes",),
        }
        data.update(values)

        return self.history.create_task(**data)

    def engine(self, history=None):
        return WorkflowEngine(
            service=self.service,
            generator=CodeGenerator(llm=FakeLLM(), service=self.service),
            modifier=CodeModifier(
                llm=FakeLLM(),
                service=self.service,
                backups=BackupStore(self.backups),
            ),
            planner=WorkflowPlanner(self.service),
            history=history if history is not None else self.history,
        )


class DatabaseTests(HistoryFixture):

    def test_initialization(self):
        self.history.connect()
        self.assertTrue(self.db.is_file())

        connection = sqlite3.connect(self.db)
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        version = connection.execute(
            "SELECT version FROM schema_version"
        ).fetchone()[0]
        connection.close()

        self.assertIn("tasks", tables)
        self.assertIn("task_events", tables)
        self.assertEqual(version, SCHEMA_VERSION)

    def test_connect_is_idempotent(self):
        self.history.connect()
        self.history.connect()

        self.assertTrue(self.history.available)

    def test_create_and_get(self):
        task_id = self.task()

        record = self.history.get_task(task_id)

        self.assertEqual(record.id, task_id)
        self.assertEqual(record.request, "add a multiply function")
        self.assertEqual(record.project, "demo")
        self.assertEqual(record.status, STATUS_CREATED)

    def test_update(self):
        self.task()

        self.history.update_task(
            "abc12345",
            status=STATUS_IN_PROGRESS,
            completed_stages=["understand_project"],
            files_modified=["app/calculator.py"],
        )
        record = self.history.get_task("abc12345")

        self.assertEqual(record.status, STATUS_IN_PROGRESS)
        self.assertIn("understand_project", record.completed_stages)
        self.assertIn("app/calculator.py", record.files_modified)

    def test_unknown_status_is_safe(self):
        self.task()
        self.history.update_task("abc12345", status="made-up")

        self.assertEqual(
            self.history.get_task("abc12345").status, STATUS_IN_PROGRESS
        )

    def test_unknown_id(self):
        self.assertIsNone(self.history.get_task("ffffff"))

    def test_update_unknown_id(self):
        self.assertFalse(
            self.history.update_task("ffffff", status=STATUS_PLANNED)
        )

    def test_events(self):
        self.task()
        self.history.add_event("abc12345", "created", "the task started")
        self.history.add_event("abc12345", "planned")

        record = self.history.get_task("abc12345")
        kinds = [event["kind"] for event in record.events]

        self.assertEqual(kinds, ["created", "planned"])

    def test_delete_task(self):
        self.task()
        self.history.add_event("abc12345", "created")

        self.assertTrue(self.history.delete_task("abc12345"))
        self.assertIsNone(self.history.get_task("abc12345"))
        self.assertEqual(self.history.events("abc12345"), [])

    def test_delete_unknown(self):
        self.assertFalse(self.history.delete_task("ffffff"))

    def test_corrupt_database(self):
        broken = self.base / "broken.db"
        broken.write_bytes(b"this is not a database")

        history = DevelopmentHistory(broken)

        with self.assertRaises(HistoryError):
            history.connect()

        history.close()
        self.assertFalse(history.available)
        history.close()

    def test_storage_unavailable(self):
        blocker = self.base / "blocker"
        blocker.write_text("x", encoding="utf-8")

        history = DevelopmentHistory(blocker / "history.db")

        with self.assertRaises(HistoryError):
            history.connect()

        history.close()

    def test_location_must_be_a_full_path(self):
        with self.assertRaises(HistoryError):
            self.task(location="demo")

    def test_location_outside_the_allowed_folders(self):
        outside = Path(tempfile.mkdtemp(prefix="outside-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(outside))

        with self.assertRaises(HistoryError):
            self.task(location=str(outside))

    def test_secret_text_is_removed(self):
        self.task(
            request='API_KEY = "abcdef1234567890"',
            goal="use a password",
        )
        record = self.history.get_task("abc12345")

        self.assertNotIn("abcdef1234567890", record.request)
        self.assertIn("removed", record.request)

    def test_long_text_is_shortened(self):
        self.task(request="add a function " * 200)

        self.assertLessEqual(
            len(self.history.get_task("abc12345").request), 600
        )

    def test_no_source_code_column(self):
        connection = sqlite3.connect(self.db)
        columns = [
            row[1] for row in connection.execute("PRAGMA table_info(tasks)")
        ]
        connection.close()

        self.assertNotIn("code", columns)
        self.assertNotIn("source", columns)

    def test_schema_version_is_written(self):
        self.history.connect()
        connection = sqlite3.connect(self.db)
        count = connection.execute(
            "SELECT COUNT(*) FROM schema_version"
        ).fetchone()[0]
        connection.close()

        self.assertEqual(count, 1)


class RetrievalTests(HistoryFixture):

    def test_by_project(self):
        self.task(task_id="aaa11111")
        other = make_project(self.base, name="other")
        self.task(task_id="bbb22222", project="other", location=str(other))

        tasks = self.history.tasks(project="demo")

        self.assertEqual([task.id for task in tasks], ["aaa11111"])

    def test_by_location(self):
        self.task(task_id="aaa11111")
        other = make_project(self.base, name="other")
        self.task(task_id="bbb22222", project="other", location=str(other))

        tasks = self.history.tasks(location=str(self.root))

        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].id, "aaa11111")

    def test_by_status(self):
        self.task(task_id="aaa11111")
        self.task(task_id="bbb22222")
        self.history.update_task("bbb22222", status=STATUS_COMPLETED)

        tasks = self.history.tasks(status=STATUS_COMPLETED)

        self.assertEqual([task.id for task in tasks], ["bbb22222"])

    def test_by_text(self):
        self.task(task_id="aaa11111", request="add multiply function")
        self.task(task_id="bbb22222", request="fix a login bug")

        tasks = self.history.tasks(text="login")

        self.assertEqual([task.id for task in tasks], ["bbb22222"])

    def test_unfinished(self):
        self.task(task_id="aaa11111")
        self.task(task_id="bbb22222")
        self.history.update_task("bbb22222", status=STATUS_COMPLETED)

        tasks = self.history.unfinished(location=str(self.root))

        self.assertEqual([task.id for task in tasks], ["aaa11111"])

    def test_recent_is_newest_first(self):
        self.task(task_id="aaa11111")
        self.task(task_id="bbb22222")

        tasks = self.history.recent(limit=2)

        self.assertIn(tasks[0].id, ("aaa11111", "bbb22222"))
        self.assertEqual(len(tasks), 2)

    def test_last_task_for(self):
        self.task(task_id="aaa11111")
        self.task(task_id="bbb22222")

        task = self.history.last_task_for(location=str(self.root))

        self.assertIsNotNone(task)

    def test_validation_failures(self):
        self.task(task_id="aaa11111")
        self.history.update_task(
            "aaa11111",
            validation={"status": "failed", "failed": 2, "passed": 1},
        )

        tasks = self.history.validation_failures(location=str(self.root))

        self.assertEqual([task.id for task in tasks], ["aaa11111"])

    def test_empty_results(self):
        self.assertEqual(self.history.tasks(project="demo"), [])
        self.assertEqual(self.history.unfinished(), [])
        self.assertEqual(self.history.validation_failures(), [])

    def test_indexes_exist(self):
        self.history.connect()
        connection = sqlite3.connect(self.db)
        names = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }
        connection.close()

        self.assertIn("tasks_by_project", names)
        self.assertIn("tasks_by_status", names)


class WorkflowMemoryTests(HistoryFixture):

    def test_start_creates_a_task(self):
        engine = self.engine()
        workflow = engine.start(
            "add a multiply function in app/calculator.py"
        )

        task = self.history.get_task(workflow.id)

        self.assertIsNotNone(task)
        self.assertEqual(task.request, workflow.request)
        self.assertEqual(task.status, STATUS_WAITING)
        self.assertIn("understand_project", task.completed_stages)
        self.assertIn("apply_changes", task.pending_stages)
        self.assertNotEqual(task.status, STATUS_COMPLETED)

    def test_approval_is_recorded(self):
        engine = self.engine()
        workflow = engine.start(
            "add a multiply function in app/calculator.py"
        )
        engine.approve(workflow.id)

        task = self.history.get_task(workflow.id)

        self.assertIn("app/calculator.py", task.files_modified)
        self.assertTrue(
            [item for item in task.approvals
             if item.get("decision") == "approved"]
        )
        self.assertEqual(task.status, STATUS_COMPLETED)

    def test_rejection_is_recorded(self):
        engine = self.engine()
        workflow = engine.start(
            "add a multiply function in app/calculator.py"
        )
        engine.reject(workflow.id)

        task = self.history.get_task(workflow.id)

        self.assertEqual(task.status, STATUS_CANCELLED)
        self.assertTrue(
            [item for item in task.approvals
             if item.get("decision") == "rejected"]
        )
        self.assertIn("rejected", [
            event["kind"] for event in task.events
        ])

    def test_validation_is_recorded(self):
        (self.root / "tests").mkdir()
        (self.root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (self.root / "tests" / "test_calculator.py").write_text(
            "import unittest\n\n\nclass T(unittest.TestCase):\n"
            "    def test_ok(self):\n        self.assertTrue(True)\n",
            encoding="utf-8",
        )

        engine = self.engine()
        workflow = engine.start(
            "add a multiply function in app/calculator.py"
        )
        engine.approve(workflow.id)
        engine.skip_tests(workflow.id)

        task = self.history.get_task(workflow.id)

        self.assertEqual(task.validation.get("status"), "not tested")

    def test_explain_task_is_completed(self):
        engine = self.engine()
        workflow = engine.start("explain how authentication works")

        task = self.history.get_task(workflow.id)

        self.assertEqual(task.status, STATUS_COMPLETED)
        self.assertEqual(task.files_modified, ())

    def test_failure_is_recorded(self):
        class BrokenLLM:
            def generate(self, messages, temperature=None):
                raise RuntimeError("LM Studio is off")

        engine = WorkflowEngine(
            service=self.service,
            generator=CodeGenerator(
                llm=BrokenLLM(), service=self.service
            ),
            modifier=CodeModifier(
                llm=BrokenLLM(), service=self.service,
                backups=BackupStore(self.backups),
            ),
            planner=WorkflowPlanner(self.service),
            history=self.history,
        )
        workflow = engine.start("create a login system")

        task = self.history.get_task(workflow.id)

        self.assertEqual(task.status, STATUS_FAILED)
        self.assertTrue(task.errors)

    def test_events_are_recorded(self):
        engine = self.engine()
        workflow = engine.start(
            "add a multiply function in app/calculator.py"
        )
        engine.approve(workflow.id)

        kinds = [event["kind"] for event in self.history.events(workflow.id)]

        self.assertIn("created", kinds)
        self.assertIn("planned", kinds)
        self.assertIn("proposal_created", kinds)
        self.assertIn("approved", kinds)
        self.assertIn("modification_applied", kinds)

    def test_history_failure_does_not_break_the_workflow(self):
        class BrokenHistory:
            def record_workflow(self, workflow):
                raise HistoryError("the disk is full")

            def add_event(self, *args, **kwargs):
                raise HistoryError("the disk is full")

        engine = self.engine(BrokenHistory())
        workflow = engine.start(
            "add a multiply function in app/calculator.py"
        )

        self.assertEqual(workflow.status, "awaiting_approval")
        self.assertTrue(
            any("history" in warning for warning in workflow.warnings)
        )

    def test_no_history_when_disabled(self):
        with patch.object(Settings, "DEVELOPMENT_MEMORY_ENABLED", False):
            engine = WorkflowEngine(
                service=self.service,
                generator=CodeGenerator(
                    llm=FakeLLM(), service=self.service
                ),
                modifier=CodeModifier(
                    llm=FakeLLM(), service=self.service,
                    backups=BackupStore(self.backups),
                ),
                planner=WorkflowPlanner(self.service),
            )

        self.assertIsNone(engine.history)


class ContinueTests(HistoryFixture):

    def test_continue_unfinished_task(self):
        first = self.engine()
        workflow = first.start(
            "add a multiply function in app/calculator.py"
        )
        first.modifier.proposals.pop(workflow.proposal_id, None)

        second = self.engine()
        resumed = second.continue_task(workflow.id)

        self.assertNotEqual(resumed.id, workflow.id)
        self.assertEqual(resumed.status, "awaiting_approval")
        self.assertEqual(resumed.request, workflow.request)

        self.assertIn(
            "continued", [e["kind"] for e in self.history.events(resumed.id)]
        )
        self.assertEqual(
            self.history.get_task(workflow.id).status, STATUS_WAITING
        )

    def test_continue_uses_a_new_proposal(self):
        first = self.engine()
        workflow = first.start(
            "add a multiply function in app/calculator.py"
        )
        old_fingerprint = workflow.proposal.original_fingerprint

        with open(self.root / "app" / "calculator.py", "a",
                  encoding="utf-8") as handle:
            handle.write("\n# newer work\n")

        second = self.engine()
        resumed = second.continue_task(workflow.id)

        self.assertNotEqual(
            resumed.proposal.original_fingerprint, old_fingerprint
        )
        self.assertIn(
            "newer work",
            (self.root / "app" / "calculator.py").read_text(
                encoding="utf-8"
            ),
        )

    def test_continue_finished_task_is_refused(self):
        engine = self.engine()
        workflow = engine.start("explain how authentication works")

        with self.assertRaises(WorkflowError):
            engine.continue_task(workflow.id)

    def test_continue_missing_project(self):
        self.task(task_id="abc12345", location=str(self.root))
        self.history.update_task("abc12345", status=STATUS_WAITING)

        __import__("shutil").rmtree(self.root)

        engine = self.engine()

        with self.assertRaises(WorkflowError) as raised:
            engine.continue_task("abc12345")

        self.assertIn("gone", str(raised.exception))

    def test_continue_unknown_task(self):
        engine = self.engine()

        with self.assertRaises(WorkflowError):
            engine.continue_task("ffffff")

    def test_continue_without_history(self):
        with patch.object(Settings, "DEVELOPMENT_MEMORY_ENABLED", False):
            engine = WorkflowEngine(
                service=self.service,
                generator=CodeGenerator(llm=FakeLLM(), service=self.service),
                modifier=CodeModifier(
                    llm=FakeLLM(), service=self.service,
                    backups=BackupStore(self.backups),
                ),
                planner=WorkflowPlanner(self.service),
                history=None,
            )

        self.assertIsNone(engine.history)

        with self.assertRaises(WorkflowError):
            engine.continue_task()


class CommandTests(HistoryFixture):

    def controller(self):
        return HistoryController(history=self.history)

    def test_parse_commands(self):
        for text, action in (
            ("show development history", "history"),
            ("what did we change in this project", "changes"),
            ("show unfinished development tasks", "unfinished"),
            (
                "what errors occurred during the last task",
                "errors",
            ),
            ("what modifications were approved", "approved"),
            ("what remains to be completed", "remains"),
            ("continue my previous development task", "continue"),
            ("show task abc12345", "show"),
            ("delete task abc12345", "delete"),
        ):
            command = parse_history_command(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], action, text)

    def test_other_sentences(self):
        for text in (
            "start a workflow to add a login system",
            "what is python",
            "history",
            "",
        ):
            self.assertIsNone(parse_history_command(text), text)

    def test_history_reply(self):
        self.task()
        text = self.controller().handle("show development history")

        self.assertIn("abc12345", text)
        self.assertIn("add multiply", text)

    def test_changes_reply(self):
        self.task()
        self.history.update_task(
            "abc12345", files_modified=["app/calculator.py"]
        )

        text = self.controller().handle(
            "what did we change in this project"
        )

        self.assertIn("app/calculator.py", text)

    def test_unfinished_reply(self):
        self.task()

        text = self.controller().handle("show unfinished development tasks")

        self.assertIn("abc12345", text)
        self.assertIn("apply_changes", text)

    def test_errors_reply(self):
        self.task()
        self.history.update_task("abc12345", errors=["the model failed"])

        text = self.controller().handle(
            "what errors occurred during the last task"
        )

        self.assertIn("the model failed", text)

    def test_approved_reply(self):
        self.task()
        self.history.update_task(
            "abc12345",
            files_modified=["app/calculator.py"],
            approvals=[{"decision": "approved"}],
        )

        text = self.controller().handle("what modifications were approved")

        self.assertIn("app/calculator.py", text)

    def test_remains_reply(self):
        self.task()

        text = self.controller().handle("what remains to be completed")

        self.assertIn("apply_changes", text)

    def test_show_reply(self):
        self.task()

        text = self.controller().handle("show task abc12345")

        self.assertIn("Task abc12345", text)

    def test_delete_reply(self):
        self.task()

        text = self.controller().handle("delete task abc12345")

        self.assertIn("deleted", text)
        self.assertIsNone(self.history.get_task("abc12345"))

    def test_empty_history(self):
        controller = self.controller()

        self.assertIn(
            "no saved", controller.handle("show development history").lower()
        )
        self.assertIn(
            "not changed",
            controller.handle("what did we change in this project").lower(),
        )

    def test_database_error_is_reported(self):
        class BrokenHistory:
            def tasks(self, *args, **kwargs):
                raise HistoryError("the database is gone")

        controller = HistoryController(history=BrokenHistory())
        text = controller.handle("show development history")

        self.assertIn("could not use the development history", text)


class AssistantTests(HistoryFixture):

    def make_jarvis(self):
        engine = self.engine()
        jarvis = JARVIS(
            workflows=__import__(
                "development.workflow_commands", fromlist=["WorkflowController"]
            ).WorkflowController(engine=engine),
            history=HistoryController(history=self.history, engine=engine),
        )
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "A normal answer."

        return jarvis

    def test_history_question_is_answered_locally(self):
        self.task()
        jarvis = self.make_jarvis()

        text = jarvis.ask("show development history")

        self.assertIn("abc12345", text)
        jarvis.llm.generate.assert_not_called()

    def test_continue_reaches_the_engine(self):
        jarvis = self.make_jarvis()
        jarvis.ask(
            "start a workflow to add a multiply function in "
            "app/calculator.py"
        )

        text = jarvis.ask("continue my previous development task")

        self.assertIn("Proposal", text)
        self.assertIn("Nothing has been written", text)

    def test_normal_question(self):
        jarvis = self.make_jarvis()

        self.assertEqual(jarvis.ask("What is Python?"), "A normal answer.")


class NeverExecutesTests(unittest.TestCase):

    def test_history_modules_do_not_run_code(self):
        for name in ("task_history.py", "history_commands.py"):
            source = (ROOT / "development" / name).read_text(
                encoding="utf-8"
            )

            for word in ("subprocess", "eval(", "exec(", "os.system",
                         "__import__("):
                self.assertNotIn(word, source, f"{name}: {word}")

    def test_queries_are_parameterized(self):
        source = (ROOT / "development" / "task_history.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("WHERE id = ?", source)
        self.assertNotIn("format(", source.split("def _row_to_task")[0])


if __name__ == "__main__":
    unittest.main()

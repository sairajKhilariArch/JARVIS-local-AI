"""
Code modification tests.

Every test uses a temporary project, a temporary backup folder and a fake
model. The real JARVIS files are never touched.
"""

import json
import os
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
from development.errors import ModificationError, ProjectError
from development.file_edit import BackupStore, read_text_file, text_hash
from development.modification_commands import (
    ModificationController,
    parse_modification_command,
)
from development.modifier import CodeModifier
from development.paths import ProjectPaths
from development.proposals import ModificationProposal
from development.service import ProjectService


CALCULATOR = '''"""Calculator helpers."""


def add(first, second):
    """Return the sum."""
    return first + second
'''

MAIN = '''"""Entry point."""

from app.calculator import add


def main():
    print(add(1, 2))


if __name__ == "__main__":
    main()
'''

CONFIG = '''class Settings:
    TIMEOUT = 5
'''

NEW_CALCULATOR = CALCULATOR + '''

def subtract(first, second):
    """Return the difference."""
    return first - second
'''


def make_project(folder):
    root = Path(folder) / "demo"
    (root / "app").mkdir(parents=True)
    (root / "config").mkdir()

    (root / "app" / "calculator.py").write_text(CALCULATOR, encoding="utf-8")
    (root / "app" / "main.py").write_text(MAIN, encoding="utf-8")
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "config" / "settings.py").write_text(CONFIG, encoding="utf-8")
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / "requirements.txt").write_text("requests\n", encoding="utf-8")
    (root / ".env").write_text("TOKEN=secret-value", encoding="utf-8")

    return root


def norm(text):
    """Compare text without caring about Windows line endings."""

    return str(text).replace("\r\n", "\n")


def reply(code, **extra):
    data = {
        "proposed_code": code,
        "reason": "The user asked for a new function.",
        "explanation": "A subtract function was added.",
        "impact": "One new function; existing code is unchanged.",
        "risks": ["The function is not tested."],
    }
    data.update(extra)

    return json.dumps(data)


class FakeLLM:
    def __init__(self, answer=None, error=None):
        self.answer = reply(NEW_CALCULATOR) if answer is None else answer
        self.error = error
        self.messages = None
        self.temperature = None
        self.calls = 0

    def generate(self, messages, temperature=None):
        self.calls += 1
        self.messages = messages
        self.temperature = temperature

        if self.error is not None:
            raise self.error

        return self.answer

    @property
    def prompt(self):
        return "\n".join(message["content"] for message in self.messages)


class ModificationFixture(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.base = Path(self._folder.name)
        self.root = make_project(self.base)
        self.backups = self.base / "backups"

        patcher = patch.object(
            Settings, "PROJECT_ALLOWED_DIRECTORIES", (self.base,)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        patcher = patch.object(
            Settings, "MODIFICATION_BACKUP_DIR", self.backups
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._folder.cleanup)

        self.paths = ProjectPaths(roots=(self.base,), default=self.root)
        self.llm = FakeLLM()
        self.service = ProjectService(llm=FakeLLM(), paths=self.paths)
        self.store = BackupStore(self.backups)
        self.modifier = CodeModifier(
            llm=self.llm, service=self.service, backups=self.store
        )
        self.controller = ModificationController(modifier=self.modifier)
        self.initial_text = self.text()

    def file(self, name="app/calculator.py"):
        return self.root / name

    def text(self, name="app/calculator.py"):
        return self.file(name).read_text(encoding="utf-8")


class ProposalTests(ModificationFixture):

    def test_proposal_fields(self):
        proposal = self.modifier.propose(
            "add a subtract function in calculator.py"
        )

        self.assertEqual(proposal.relative_path, "app/calculator.py")
        self.assertEqual(proposal.project, "demo")
        self.assertEqual(norm(proposal.original), norm(CALCULATOR))
        self.assertEqual(norm(proposal.proposed), norm(NEW_CALCULATOR))
        self.assertIn("subtract", proposal.explanation)
        self.assertEqual(len(proposal.risks), 1)
        self.assertEqual(len(proposal.id), 8)
        self.assertFalse(proposal.critical)
        self.assertEqual(self.llm.temperature, 0.2)

    def test_proposal_changes_no_file(self):
        self.modifier.propose("add a subtract function in calculator.py")

        self.assertEqual(norm(self.text()), norm(CALCULATOR))

    def test_diff_shows_before_and_after(self):
        proposal = self.modifier.propose(
            "add a subtract function in calculator.py"
        )
        diff = proposal.diff()

        self.assertIn("--- a/app/calculator.py", diff)
        self.assertIn("+++ b/app/calculator.py", diff)
        self.assertIn("+def subtract(first, second):", diff)
        self.assertIn("    return first + second", diff)

    def test_text_form_has_the_approval_hint(self):
        text = self.modifier.propose(
            "add a subtract function in calculator.py"
        ).to_text()

        self.assertIn("Reason:", text)
        self.assertIn("Expected impact:", text)
        self.assertIn("Risks:", text)
        self.assertIn("Nothing has been written.", text)
        self.assertIn("'apply'", text)

    def test_new_file_proposal(self):
        proposal = self.modifier.propose(
            "create a new file utils.py with a helper function"
        )

        self.assertTrue(proposal.creation)
        self.assertEqual(proposal.relative_path, "utils.py")
        self.assertEqual(proposal.original, "")
        self.assertIn("subtract", proposal.proposed)
        self.assertFalse((self.root / "utils.py").exists())

    def test_model_error(self):
        self.llm.error = RuntimeError("LM Studio is off")

        with self.assertRaises(ModificationError) as raised:
            self.modifier.propose("add a subtract function in calculator.py")

        self.assertIn("LM Studio is off", str(raised.exception))

    def test_malformed_answer(self):
        self.llm.answer = "Here you go."

        with self.assertRaises(ModificationError):
            self.modifier.propose("add a subtract function in calculator.py")

    def test_same_code_is_refused(self):
        self.llm.answer = reply(CALCULATOR)

        with self.assertRaises(ModificationError) as raised:
            self.modifier.propose("add a subtract function in calculator.py")

        self.assertIn("nothing to apply", str(raised.exception))

    def test_secret_in_change_is_refused(self):
        self.llm.answer = reply(CALCULATOR + '\nAPI_KEY = "abcdef123456789"\n')

        with self.assertRaises(ModificationError) as raised:
            self.modifier.propose("add a subtract function in calculator.py")

        self.assertIn("secret", str(raised.exception))

    def test_unclear_request(self):
        with self.assertRaises(ModificationError):
            self.modifier.propose("change it")


class ApprovalTests(ModificationFixture):

    def propose(self, text="add a subtract function in calculator.py"):
        return self.controller.handle(text)

    def test_approval_applies_the_change(self):
        self.propose()
        reply_text = self.controller.handle("apply")

        self.assertIn("I changed demo/app/calculator.py", reply_text)
        self.assertIn("def subtract", self.text())
        self.assertEqual(norm(self.text()), norm(NEW_CALCULATOR))

    def test_reject_changes_nothing(self):
        self.propose()
        reply_text = self.controller.handle("reject")

        self.assertIn("No file was changed", reply_text)
        self.assertEqual(self.text(), CALCULATOR)
        self.assertIsNone(self.controller.pending)

    def test_apply_without_a_proposal(self):
        reply_text = self.controller.handle("apply")

        self.assertIn("no change waiting", reply_text.lower())
        self.assertEqual(self.text(), CALCULATOR)

    def test_apply_with_the_wrong_id(self):
        self.propose()

        reply_text = self.controller.handle("apply 12345678")

        self.assertIn("is not the proposal", reply_text)
        self.assertEqual(self.text(), CALCULATOR)
        self.assertIsNotNone(self.controller.pending)

    def test_silence_is_not_approval(self):
        self.propose()

        for text in ("yes", "ok", "maybe later", "thanks"):
            self.assertIsNone(self.controller.handle(text), text)

        self.assertEqual(self.text(), CALCULATOR)

    def test_stale_proposal_is_rejected(self):
        self.propose()

        with open(self.file(), "a", encoding="utf-8") as handle:
            handle.write("\n# a later edit\n")

        changed = self.text()
        reply_text = self.controller.handle("apply")

        self.assertIn("stale", reply_text)
        self.assertEqual(self.text(), changed)
        self.assertIsNotNone(self.controller.pending)

    def test_revision_replaces_the_proposal(self):
        first = self.propose()

        reply_text = self.controller.handle(
            "revise: add a multiply function in calculator.py"
        )

        self.assertIn("discarded", reply_text)
        self.assertIn("Proposal", reply_text)
        self.assertNotEqual(self.controller.pending.id, self._id(first))
        self.assertEqual(self.text(), CALCULATOR)

    def test_second_apply_cannot_run(self):
        self.propose()
        self.controller.handle("apply")

        reply_text = self.controller.handle("apply")

        self.assertIn("no change waiting", reply_text.lower())

    def test_apply_reports_backup_and_rollback_hint(self):
        self.propose()
        reply_text = self.controller.handle("apply")

        self.assertIn("backup", reply_text)
        self.assertIn("rollback app/calculator.py", reply_text)

    @staticmethod
    def _id(text):
        marker = "Proposal "

        start = text.find(marker)

        return text[start + len(marker): start + len(marker) + 8]


class BackupAndRollbackTests(ModificationFixture):

    def apply_change(self):
        proposal = self.modifier.propose(
            "add a subtract function in calculator.py"
        )

        return self.modifier.apply(proposal)

    def test_backup_holds_the_earlier_version(self):
        result = self.apply_change()
        record = self.store.get(result.backup_id)

        self.assertEqual(norm(record.original_text()), norm(CALCULATOR))
        self.assertEqual(record.relative_path, "app/calculator.py")

        current = read_text_file(self.file())

        self.assertEqual(record.original_sha256, text_hash(
            record.original_text()
        ))
        self.assertEqual(record.applied_sha256, text_hash(current))
        self.assertTrue(record.folder.is_dir())

    def test_history_has_the_change(self):
        self.apply_change()

        entries = self.store.history()

        self.assertEqual(entries[0]["action"], "apply")
        self.assertEqual(entries[0]["relative_path"], "app/calculator.py")

    def test_rollback_restores_the_original(self):
        self.apply_change()
        expected = self.initial_text

        result = self.modifier.rollback(file_name="app/calculator.py")

        self.assertIn("restored", result.to_text())
        self.assertEqual(self.text(), expected)
        self.assertEqual(self.store.history()[0]["action"], "rollback")

    def test_rollback_refuses_a_newer_version(self):
        self.apply_change()

        with open(self.file(), "a", encoding="utf-8") as handle:
            handle.write("\n# newer work\n")

        newer = self.text()

        with self.assertRaises(ModificationError) as raised:
            self.modifier.rollback(file_name="app/calculator.py")

        self.assertIn("newer version", str(raised.exception))
        self.assertEqual(self.text(), newer)

    def test_rollback_without_a_backup(self):
        with self.assertRaises(ModificationError) as raised:
            self.modifier.rollback(file_name="app/calculator.py")

        self.assertIn("no backup", str(raised.exception))

    def test_history_text_is_readable(self):
        self.apply_change()

        text = self.modifier.history_text()

        self.assertIn("app/calculator.py", text)
        self.assertIn("backup", text)

    def test_failed_write_keeps_the_file(self):
        proposal = self.modifier.propose(
            "add a subtract function in calculator.py"
        )

        with patch(
            "development.modifier.write_text_atomic",
            side_effect=ModificationError("disk full"),
        ):
            with self.assertRaises(ModificationError):
                self.modifier.apply(proposal)

        self.assertEqual(self.text(), CALCULATOR)

    def test_creation_then_rollback_note(self):
        proposal = self.modifier.propose(
            "create a new file utils.py with a helper function"
        )
        result = self.modifier.apply(proposal)

        self.assertTrue((self.root / "utils.py").exists())
        self.assertEqual(result.backup_id, "")
        self.assertIn("I created", result.to_text())


class SafetyTests(ModificationFixture):

    def test_path_traversal_is_refused(self):
        with self.assertRaises((ModificationError, ProjectError)) as raised:
            self.modifier.propose(
                "add a function in ../outside.py"
            )

        self.assertIn("..", str(raised.exception))

    def test_file_outside_the_project_is_refused(self):
        outside = self.base / "outside.py"
        outside.write_text("x = 1\n", encoding="utf-8")

        with self.assertRaises((ModificationError, ProjectError)) as raised:
            self.modifier.propose(
                "add a function in " + str(outside)
            )

        self.assertTrue(
            "outside" in str(raised.exception)
            or "file name" in str(raised.exception).lower()
        )

    def test_sensitive_file_is_refused(self):
        (self.root / "credentials.txt").write_text(
            "TOKEN=1\n", encoding="utf-8"
        )

        with self.assertRaises(ModificationError) as raised:
            self.modifier.propose(
                "add a function in credentials.txt"
            )

        self.assertIn("sensitive", str(raised.exception))

        with self.assertRaises(ModificationError) as raised:
            self.modifier.propose(
                "add a function in the environment file", file_name=".env"
            )

        self.assertIn("sensitive", str(raised.exception))

    def test_critical_file_needs_confirmation(self):
        proposal = self.modifier.propose(
            "modify the timeout in config/settings.py"
        )

        self.assertTrue(proposal.critical)

        with self.assertRaises(ModificationError) as raised:
            self.modifier.apply(proposal)

        self.assertIn("confirm", str(raised.exception))
        self.assertEqual(
            self.text("config/settings.py"), CONFIG
        )

    def test_critical_file_is_applied_with_confirmation(self):
        self.controller.handle("modify the timeout in config/settings.py")
        reply_text = self.controller.handle("confirm apply")

        self.assertIn("I changed demo/config/settings.py", reply_text)

    def test_symbolic_link_escape_is_refused(self):
        outside = self.base / "outside.py"
        outside.write_text("x = 1\n", encoding="utf-8")
        link = self.root / "linked.py"

        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available here")

        with self.assertRaises((ModificationError, ProjectError)) as raised:
            self.modifier.propose("add a function in linked.py")

        message = str(raised.exception).lower()

        self.assertTrue("outside" in message or "symbolic" in message)

    def test_existing_file_is_not_overwritten_by_creation(self):
        proposal = self.modifier.propose(
            "create a new file utils.py with a helper function"
        )

        (self.root / "utils.py").write_text("x = 1\n", encoding="utf-8")

        with self.assertRaises(ModificationError) as raised:
            self.modifier.apply(proposal)

        self.assertIn("exists now", str(raised.exception))
        self.assertEqual(
            (self.root / "utils.py").read_text(encoding="utf-8"), "x = 1\n"
        )

    def test_no_file_name(self):
        with self.assertRaises(ModificationError) as raised:
            self.modifier.propose("add a subtract function to the calculator")

        self.assertIn("file name", str(raised.exception).lower())

    def test_missing_file(self):
        with self.assertRaises(ModificationError) as raised:
            self.modifier.propose("add a function in missing.py")

        self.assertIn("could not find", str(raised.exception))

    def test_engine_never_runs_code(self):
        for name in (
            "modifier.py", "file_edit.py", "proposals.py",
            "modification_commands.py",
        ):
            source = (ROOT / "development" / name).read_text(
                encoding="utf-8"
            )

            for word in (
                "subprocess", "os.system", "eval(", "exec(", "importlib",
                "__import__", "runpy",
            ):
                self.assertNotIn(word, source, f"{name}: {word}")

    def test_file_operations_are_separate(self):
        modifier = (ROOT / "development" / "modifier.py").read_text(
            encoding="utf-8"
        )

        self.assertNotIn("write_text(", modifier)
        self.assertIn("write_text_atomic", modifier)

    def test_read_text_file_rejects_binary(self):
        binary = self.root / "blob.bin"
        binary.write_bytes(b"\x00\x01")

        with self.assertRaises(ModificationError):
            read_text_file(binary)

    def test_large_file_is_refused(self):
        big = self.root / "big.py"
        big.write_text("x = 1\n" * 5000, encoding="utf-8")

        with patch.object(Settings, "PROJECT_MAX_FILE_BYTES", 100):
            with self.assertRaises(ModificationError):
                read_text_file(big)


class CommandTests(unittest.TestCase):

    def test_propose_commands(self):
        for text, expected_file in (
            ("add a function that splits a list in helper.py", "helper.py"),
            ("add a class for students to models.py", "models.py"),
            ("fix the bug in calculator.py", "calculator.py"),
            ("fix a bug in app/main.py", "app/main.py"),
            ("rename the function add in calculator.py", "calculator.py"),
            ("improve error handling in reader.py", "reader.py"),
            ("refactor the parse section in parser.py", "parser.py"),
            ("modify the greeting in main.py", "main.py"),
        ):
            command = parse_modification_command(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], "propose", text)
            self.assertEqual(command["file"], expected_file, text)

    def test_project_path_is_split_off(self):
        command = parse_modification_command(
            "add a function to helper.py in the project at C:\\work\\demo"
        )

        self.assertEqual(command["path"], "C:\\work\\demo")
        self.assertNotIn("C:\\", command["instruction"])

    def test_apply_commands(self):
        for text in (
            "apply", "Apply it", "yes, apply", "approve",
            "apply the change", "confirm apply", "apply 1a2b3c4d",
        ):
            command = parse_modification_command(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], "apply", text)

    def test_reject_commands(self):
        for text in ("reject", "no, cancel", "discard it", "deny"):
            command = parse_modification_command(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["action"], "reject", text)

    def test_rollback_commands(self):
        command = parse_modification_command("rollback calculator.py")

        self.assertEqual(command["action"], "rollback")
        self.assertEqual(command["file"], "calculator.py")

        command = parse_modification_command(
            "restore app/calculator.py from backup 20261209-101010-abc123"
        )

        self.assertEqual(command["backup"], "20261209-101010-abc123")

    def test_history_command(self):
        command = parse_modification_command("show modification history")

        self.assertEqual(command["action"], "history")

    def test_other_sentences_are_not_modification_commands(self):
        for text in (
            "create a python calculator",
            "what is python",
            "open notepad",
            "delete my notes folder",
            "apply for a job",
            "",
        ):
            self.assertIsNone(parse_modification_command(text), text)


class AssistantTests(ModificationFixture):

    def make_jarvis(self):
        jarvis = JARVIS(modifications=self.controller)
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "A normal answer."

        return jarvis

    def test_change_request_goes_to_the_modifier(self):
        jarvis = self.make_jarvis()

        text = jarvis.ask("add a subtract function in calculator.py")

        self.assertIn("Proposal", text)
        self.assertIn("Nothing has been written", text)
        jarvis.llm.generate.assert_not_called()
        self.assertEqual(self.text(), CALCULATOR)

    def test_approval_goes_to_the_modifier(self):
        jarvis = self.make_jarvis()

        jarvis.ask("add a subtract function in calculator.py")
        text = jarvis.ask("apply")

        self.assertIn("I changed", text)
        self.assertEqual(norm(self.text()), norm(NEW_CALCULATOR))

    def test_normal_question_reaches_the_model(self):
        jarvis = self.make_jarvis()

        self.assertEqual(jarvis.ask("What is Python?"), "A normal answer.")

    def test_settings_block(self):
        self.assertIsInstance(Settings.MODIFICATION_ENABLED, bool)
        self.assertTrue(str(Settings.MODIFICATION_BACKUP_DIR))


if __name__ == "__main__":
    unittest.main()

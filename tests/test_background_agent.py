"""Tests for the background file agent and shell-style commands."""

import queue
import tempfile
import time
import unittest
import uuid
from pathlib import Path

from app.ui.services import DesktopService
from app.ui.store import ConversationStore
from computer_control.background_agent import BackgroundAgent
from computer_control.file_commands import FileController
from computer_control.shell_commands import parse_shell_command
from computer_control.files import FileManager


class BackgroundAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.files = FileManager(allowed_directories=[self.root])
        self.controller = FileController(manager=self.files)
        self.agent = BackgroundAgent(manager=self.files)
        self.agent.start()
        self.addCleanup(self.agent.stop)

    def run_job(self, message, timeout=5):
        job = self.controller.make_job(message)
        self.assertIsNotNone(job, message)

        task = self.agent.submit(**job)
        result = self.agent.wait(task, timeout=timeout)
        self.assertIsNotNone(result, message)
        return result

    def test_echo_write_and_append(self):
        target = self.root / "note.txt"

        self.assertEqual(self.run_job(f"echo one > {target}")["status"], "ok")
        self.assertEqual(self.run_job(f"echo two >> {target}")["status"], "ok")

        self.assertEqual(target.read_text(), "one\ntwo\n")

    def test_sed_in_place(self):
        target = self.root / "code.txt"
        target.write_text("old one\nold two\n")

        self.assertEqual(
            self.run_job(f"sed -i 's/old/new/g' {target}")["status"], "ok"
        )
        self.assertEqual(target.read_text(), "new one\nnew two\n")

        self.assertEqual(
            self.run_job(f"sed -i 's/one/first/' {target}")["status"], "ok"
        )
        self.assertEqual(target.read_text(), "new first\nnew two\n")

    def test_overwrite_is_refused(self):
        target = self.root / "keep.txt"
        target.write_text("original\n")

        result = self.run_job(f"echo replacement > {target}")

        self.assertEqual(result["status"], "error")
        self.assertEqual(target.read_text(), "original\n")

    def test_outside_allowed_folder_is_refused(self):
        outside = Path(self.temp.name).parent / f"jarvis_outside_{uuid.uuid4().hex}.txt"

        result = self.run_job(f"echo nope > {outside}")

        self.assertEqual(result["status"], "error")
        self.assertFalse(outside.exists())

    def test_heredoc_mkdir_and_touch(self):
        target = self.root / "heredoc.txt"
        message = (
            f'cat > "{target}" <<\'EOF\'\n'
            "line one\n"
            "line two\n"
            "EOF"
        )

        self.assertEqual(self.run_job(message)["status"], "ok")
        self.assertEqual(target.read_text(), "line one\nline two\n")

        folder = self.root / "deep" / "nest"
        self.assertEqual(self.run_job(f"mkdir -p {folder}")["status"], "ok")
        self.assertTrue(folder.is_dir())

        empty = self.root / "empty.txt"
        self.assertEqual(self.run_job(f"touch {empty}")["status"], "ok")
        self.assertTrue(empty.exists())
        self.assertEqual(empty.read_text(), "")

    def test_relative_path_uses_default_folder(self):
        target = self.root / "relative.txt"
        target.write_text("a\n")

        result = self.run_job("sed -i 's/a/b/' relative.txt")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(target.read_text(), "b\n")

    def test_submit_returns_before_completion(self):
        target = self.root / "slow.txt"
        target.write_text("a\n")
        original_write = self.agent._atomic_write

        def slow(target, text):
            time.sleep(0.2)
            return original_write(target, text)

        self.agent._atomic_write = slow

        try:
            job = self.controller.make_job(f"sed -i 's/a/b/' {target}")
            task = self.agent.submit(**job)

            self.assertIsNone(self.agent.wait(task, timeout=0.05))

            result = self.agent.wait(task, timeout=5)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(target.read_text(), "b\n")
        finally:
            self.agent._atomic_write = original_write


class ShellParsingTests(unittest.TestCase):
    def test_write_append_and_mkdir(self):
        write = parse_shell_command("echo hello > file.txt")
        self.assertEqual(write["action"], "write")
        self.assertEqual(write["content"], "hello\n")

        append = parse_shell_command("echo hello >> file.txt")
        self.assertEqual(append["action"], "append")

        mkdir = parse_shell_command("mkdir -p a/b")
        self.assertEqual(mkdir["action"], "mkdir")
        self.assertTrue(mkdir["parents"])

        touch = parse_shell_command("touch file.txt")
        self.assertEqual(touch["action"], "write")
        self.assertEqual(touch["content"], "")

    def test_home_expansion(self):
        job = parse_shell_command(r'echo hi > "$HOME\Documents\hi.txt"')
        self.assertEqual(job["path"], str(Path.home() / "Documents" / "hi.txt"))

    def test_sed_job(self):
        job = parse_shell_command("sed -i 's/old/new/g' file.txt")
        self.assertEqual(job["action"], "sed")
        self.assertEqual(job["sed_expressions"], ["s/old/new/g"])

    def test_non_shell_text_is_not_a_job(self):
        self.assertIsNone(parse_shell_command("make a x o game"))
        self.assertIsNone(parse_shell_command("open the browser"))


class DesktopServiceBackgroundTests(unittest.TestCase):
    def test_shell_command_runs_without_llm(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            files = FileController(
                manager=FileManager(allowed_directories=[root])
            )

            class FakeAssistant:
                def __init__(self):
                    self.files = files
                    self.conversation = []
                    self.calls = 0

                def reset(self):
                    pass

                def ask(self, message):
                    self.calls += 1
                    return "SHOULD NOT BE CALLED"

            store = ConversationStore(path=root / "conversations.json")
            service = DesktopService(
                assistant=FakeAssistant(),
                store=store,
                events=queue.Queue(),
            )
            self.addCleanup(
                lambda: service.background.stop()
                if service.background is not None
                else None
            )
            service.new_conversation()

            reply = service.send(f"echo from desktop > {root / 'desktop.txt'}")

            self.assertIn("background", reply.lower())
            self.assertEqual(service.assistant.calls, 0)

            deadline = time.time() + 5
            messages = []

            while time.time() < deadline:
                messages = service.messages()
                if any("Saved" in message["text"] for message in messages):
                    break
                time.sleep(0.02)

            self.assertTrue((root / "desktop.txt").exists())
            self.assertEqual((root / "desktop.txt").read_text(), "from desktop\n")
            self.assertTrue(
                any("Saved" in message["text"] for message in service.messages())
            )


if __name__ == "__main__":
    unittest.main()
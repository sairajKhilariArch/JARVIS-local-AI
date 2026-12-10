"""Tests for the agents package: base class, file agent, registry."""

import tempfile
import unittest
from pathlib import Path

from agents import AGENT_CLASSES, Agent, FileAgent, build_agents, get_agent
from computer_control.background_agent import BackgroundAgent
from computer_control.files import FileManager


class AgentsPackageTests(unittest.TestCase):
    def test_base_agent_defaults(self):
        agent = Agent()

        self.assertEqual(agent.name, "agent")
        self.assertEqual(agent.description, "")
        self.assertFalse(agent.running)

    def test_registry_lists_file_agent(self):
        self.assertIn("file", AGENT_CLASSES)
        self.assertIs(AGENT_CLASSES["file"], FileAgent)

    def test_build_and_get_agents(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = FileManager(allowed_directories=[Path(tmp)])

            agents = build_agents(manager=manager)
            self.assertIsInstance(agents["file"], FileAgent)
            self.assertIsInstance(get_agent("file", manager=manager), FileAgent)

            with self.assertRaises(KeyError):
                get_agent("missing", manager=manager)

    def test_file_agent_parses_shell_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = FileAgent(
                manager=FileManager(allowed_directories=[Path(tmp)])
            )

            job = agent.make_job(f"echo hi > {Path(tmp) / 'a.txt'}")

            self.assertEqual(job["action"], "write")
            self.assertEqual(job["content"], "hi\n")

    def test_file_agent_runs_a_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agent = FileAgent(
                manager=FileManager(allowed_directories=[root])
            )
            agent.start()
            self.addCleanup(agent.stop)

            job = agent.make_job(f"echo from agent > {root / 'a.txt'}")
            task = agent.submit(**job)
            result = agent.wait(task, timeout=5)

            self.assertEqual(result["status"], "ok")
            self.assertEqual((root / "a.txt").read_text(), "from agent\n")

    def test_old_import_path_is_the_file_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = BackgroundAgent(
                manager=FileManager(allowed_directories=[Path(tmp)])
            )

            self.assertIsInstance(agent, FileAgent)
            self.assertEqual(agent.name, "file")


if __name__ == "__main__":
    unittest.main()
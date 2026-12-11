import tempfile
import unittest
from pathlib import Path

from app.assistant import JARVIS
from agents.location_agent import LocationAgent


class LocationAgentTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.agent = LocationAgent(roots=[self.tmp])

    def make_folder(self, name="programming"):
        folder = self.tmp / name
        folder.mkdir()
        return folder

    def test_asks_before_searching(self):
        target = self.make_folder()

        reply = self.agent.handle("find programming")

        self.assertIn("May I search", reply)
        self.assertNotIn(str(target), reply)

    def test_yes_authorises_the_search(self):
        target = self.make_folder()

        self.agent.handle("find programming")
        reply = self.agent.handle("yes")

        self.assertIn(str(target), reply)
        self.assertIn("Found it", reply)

    def test_no_denies_the_search(self):
        target = self.make_folder()

        self.agent.handle("find programming")
        reply = self.agent.handle("no")

        self.assertIn("won't search", reply)
        self.assertNotIn(str(target), reply)

    def test_yes_with_comma_authorises_the_search(self):
        target = self.make_folder()

        self.agent.handle("find programming")
        reply = self.agent.handle("yes, please")

        self.assertIn(str(target), reply)

    def test_negative_with_comma_denies_the_search(self):
        target = self.make_folder()

        self.agent.handle("find programming")
        reply = self.agent.handle("no, not that one")

        self.assertIn("won't search", reply)
        self.assertNotIn(str(target), reply)

    def test_go_ahead_authorises_the_search(self):
        target = self.make_folder()

        self.agent.handle("find programming")
        reply = self.agent.handle("go ahead and search")

        self.assertIn(str(target), reply)

    def test_cancel_denies_the_search(self):
        target = self.make_folder()

        self.agent.handle("find programming")
        reply = self.agent.handle("cancel that")

        self.assertIn("won't search", reply)
        self.assertNotIn(str(target), reply)

    def test_existing_folder_asks_then_lists(self):
        folder = self.make_folder()
        (folder / "notes.txt").write_text("hello")

        reply = self.agent.handle(f"see {folder}")

        self.assertIn("May I search", reply)
        reply = self.agent.handle("yes")
        self.assertIn(str(folder), reply)
        self.assertIn("notes.txt", reply)

    def test_multiple_matches_ask_which_one(self):
        first_root = self.tmp / "first"
        second_root = self.tmp / "second"
        first_root.mkdir()
        second_root.mkdir()
        first = first_root / "programming"
        second = second_root / "programming"
        first.mkdir()
        second.mkdir()
        agent = LocationAgent(roots=[first_root, second_root])

        agent.handle("find programming")
        reply = agent.handle("yes")

        self.assertIn("Which one", reply)
        self.assertIn(str(first), reply)
        self.assertIn(str(second), reply)

        chosen = agent.handle("2")
        self.assertIn(str(second), chosen)

    def test_exact_root_folder_comes_before_fuzzy_matches(self):
        exact = self.make_folder()
        other = self.tmp / "other"
        other.mkdir()
        (other / "WindowsProgramming").mkdir()

        self.agent.handle("find programming")
        reply = self.agent.handle("yes")

        self.assertIn(str(exact), reply)
        self.assertNotIn("WindowsProgramming", reply)
        self.assertNotIn("Which one", reply)

    def test_choice_accepts_an_exact_path(self):
        first_root = self.tmp / "first"
        second_root = self.tmp / "second"
        first_root.mkdir()
        second_root.mkdir()
        (first_root / "programming").mkdir()
        (second_root / "programming").mkdir()
        agent = LocationAgent(roots=[first_root, second_root])

        agent.handle("find programming")
        agent.handle("yes")

        direct = self.tmp / "chosen-by-path"
        direct.mkdir()
        (direct / "main.rs").write_text("fn main() {}", encoding="utf-8")

        reply = agent.handle(str(direct))

        self.assertIn("Found it:", reply)
        self.assertIn(str(direct), reply)
        self.assertNotIn("Which one", reply)

    def test_choice_keeps_open_after_a_missing_path(self):
        first_root = self.tmp / "first"
        second_root = self.tmp / "second"
        first_root.mkdir()
        second_root.mkdir()
        (first_root / "programming").mkdir()
        (second_root / "programming").mkdir()
        agent = LocationAgent(roots=[first_root, second_root])

        agent.handle("find programming")
        agent.handle("yes")

        missing = agent.handle(r"C:\definitely-not-here\programming")
        self.assertIn("couldn't find", missing)
        self.assertIn("number from the list", missing)

        chosen = agent.handle("1")
        self.assertIn("programming", chosen)

    def test_missing_path_falls_back_to_name_search(self):
        target = self.make_folder()

        reply = self.agent.handle(r"C:\definitely-not-here\programming")

        self.assertIn("May I search", reply)
        reply = self.agent.handle("yes")
        self.assertIn(str(target), reply)

    def test_root_folder_can_be_found_by_name(self):
        root = self.tmp / "programming"
        root.mkdir()

        agent = LocationAgent(roots=[root])
        agent.handle("find programming")
        reply = agent.handle("yes")

        self.assertIn(str(root), reply)

    def test_find_existing_path_returns_path_only(self):
        folder = self.make_folder()
        (folder / "notes.txt").write_text("hello")

        agent = LocationAgent(roots=[self.tmp])
        agent.handle(f"find {folder}")
        reply = agent.handle("yes")

        self.assertIn(str(folder), reply)
        self.assertNotIn("notes.txt", reply)

    def test_path_with_trailing_access_verb(self):
        folder = self.make_folder()
        (folder / "notes.txt").write_text("hello")

        agent = LocationAgent(roots=[self.tmp])
        reply = agent.handle(f"{folder} now can you access it")

        self.assertIn("May I search", reply)
        reply = agent.handle("yes")
        self.assertIn(str(folder), reply)
        self.assertIn("notes.txt", reply)

    def test_which_folder_phrasing(self):
        target = self.make_folder()

        agent = LocationAgent(roots=[self.tmp])
        reply = agent.handle("which folder is programming")

        self.assertIn("May I search", reply)
        reply = agent.handle("yes")
        self.assertIn(str(target), reply)

    def test_empty_target_passes_through(self):
        self.assertIsNone(self.agent.handle("find the"))
        self.assertIsNone(self.agent.handle("where is"))

    def test_non_location_topics_pass_through(self):
        self.assertIsNone(self.agent.handle("where is the weather"))
        self.assertIsNone(self.agent.handle("where is chrome"))
        self.assertIsNone(self.agent.handle("see the screen"))

    def test_non_location_messages_pass_through(self):
        self.assertIsNone(self.agent.handle("hello there"))
        self.assertIsNone(self.agent.handle("open chrome"))

    def test_file_search_requests_defer_to_the_file_manager(self):
        self.assertIsNone(self.agent.handle("find my Python files"))
        self.assertIsNone(self.agent.handle("find notes.txt"))


class AssistantLocationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.folder = self.tmp / "programming"
        self.folder.mkdir()
        (self.folder / "notes.txt").write_text("hello")

        self.agent = LocationAgent(roots=[self.tmp])
        self.jarvis = JARVIS(
            locations=self.agent,
            files=None,
            clipboard=None,
            windows=None,
            system=None,
            web=None,
            weather=None,
            news=None,
            monitoring=None,
            tasks=None,
            launch=None,
            projects=None,
            code=None,
            modifications=None,
            workflows=None,
            history=None,
            control=None,
            tools=None,
            model_info=None,
        )

    def test_assistant_asks_before_listing(self):
        reply = self.jarvis.ask("see programming")

        self.assertIn("May I search", reply)

        reply = self.jarvis.ask("yes")

        self.assertIn(str(self.folder), reply)
        self.assertIn("notes.txt", reply)


if __name__ == "__main__":
    unittest.main()

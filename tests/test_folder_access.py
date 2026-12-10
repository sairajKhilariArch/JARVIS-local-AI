import tempfile
import unittest
from pathlib import Path

from agents.location_agent import LocationAgent
from app.ui.settings_dialog import PAGES, SettingsDialog
from app.ui.services import DesktopService
from app.ui.store import ConversationStore
from computer_control.file_commands import FileController
from computer_control.files import FileAccessError, FileManager
from computer_control.folder_access import FolderAccessStore


class FolderAccessStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

        self.read_only = self.tmp / "ReadOnly"
        self.read_write = self.tmp / "ReadWrite"
        self.read_only.mkdir()
        self.read_write.mkdir()

        self.store = FolderAccessStore(self.tmp / "access.db", seed=False)
        self.store.add(self.read_only, can_read=True, can_modify=False)
        self.store.add(self.read_write, can_read=True, can_modify=True)

    def test_read_and_write_roots(self):
        self.assertEqual(self.store.read_roots(), (self.read_only, self.read_write))
        self.assertEqual(self.store.write_roots(), (self.read_write,))

    def test_permissions_are_persisted(self):
        reopened = FolderAccessStore(self.store.path, seed=False)
        entries = {entry.name: entry for entry in reopened.entries()}

        self.assertFalse(entries["ReadOnly"].can_modify)
        self.assertTrue(entries["ReadOnly"].can_read)
        self.assertTrue(entries["ReadWrite"].can_modify)

    def test_moved_folder_is_repaired(self):
        moved = self.tmp / "Moved"
        moved.mkdir()
        self.read_only.rename(moved / "ReadOnly")

        repaired = self.store.repair_all()

        self.assertEqual(len(repaired), 1)
        self.assertEqual(repaired[0].path, moved / "ReadOnly")
        self.assertEqual(self.store.find(str(self.read_only))[0].path, moved / "ReadOnly")

    def test_update_path_keeps_previous_paths_and_aliases(self):
        renamed = self.tmp / "Renamed"
        renamed.mkdir()
        entry = self.store.update_path(self.read_only, renamed, aliases=["legacy"])

        self.assertEqual(entry.path, renamed)
        self.assertEqual(entry.name, "Renamed")
        self.assertIn(str(self.read_only), entry.previous_paths)
        self.assertIn("legacy", entry.aliases)
        self.assertEqual(self.store.find("legacy")[0].path, renamed)

    def test_remove(self):
        self.assertTrue(self.store.remove(self.read_only))
        self.assertEqual(self.store.find(str(self.read_only)), [])


class FileManagerPermissionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

        self.read_only = self.tmp / "ReadOnly"
        self.read_write = self.tmp / "ReadWrite"
        self.read_only.mkdir()
        self.read_write.mkdir()

        self.store = FolderAccessStore(self.tmp / "access.db", seed=False)
        self.store.add(self.read_only, can_read=True, can_modify=False)
        self.store.add(self.read_write, can_read=True, can_modify=True)

        self.manager = FileManager(access_store=self.store)
        (self.read_only / "note.txt").write_text("hello")
        (self.read_write / "note.txt").write_text("hello")

    def test_read_only_is_readable_but_not_writable(self):
        self.assertEqual(self.manager.find("note.txt"), self.read_only / "note.txt")

        with self.assertRaises(FileAccessError):
            self.manager.save_text(self.read_only / "new.txt", "nope")

        with self.assertRaises(FileAccessError):
            self.manager.create_folder("blocked", self.read_only)

        with self.assertRaises(FileAccessError):
            self.manager.rename(self.read_only / "note.txt", "renamed.txt")

    def test_read_write_can_create_and_rename(self):
        saved = self.manager.save_text(self.read_write / "new.txt", "ok")
        self.assertTrue(saved.exists())

        renamed = self.manager.rename(saved, "renamed.txt")
        self.assertTrue(renamed.exists())
        self.assertEqual(renamed.name, "renamed.txt")

        created = self.manager.create_folder("new", self.read_write)
        self.assertTrue(created.is_dir())

    def test_outside_access_is_blocked(self):
        outside = self.tmp.parent / f"outside-{self.tmp.name}"
        outside.mkdir()
        self.addCleanup(lambda: None)

        with self.assertRaises(FileAccessError):
            self.manager.ensure_allowed(outside)

        with self.assertRaises(FileAccessError):
            self.manager.save_text(outside / "new.txt", "nope")

    def test_file_controller_uses_the_store(self):
        controller = FileController(access_store=self.store)
        self.assertIsInstance(controller.files, FileManager)
        self.assertEqual(controller.files.write_roots, (self.read_write,))


class LocationAgentGrantTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

        self.store = FolderAccessStore(self.tmp / "access.db", seed=False)
        self.agent = LocationAgent(roots=[self.tmp], folder_access=self.store)

    def make_folder(self, name, parent=None):
        folder = (parent or self.tmp) / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def test_granted_folder_needs_no_prompt(self):
        folder = self.make_folder("known")
        self.store.add(folder, can_read=True, can_modify=True)

        reply = self.agent.handle(f"see {folder}")

        self.assertIn(str(folder), reply)
        self.assertNotIn("May I search", reply)

    def test_yes_saves_and_needs_no_prompt_again(self):
        folder = self.make_folder("new")

        reply = self.agent.handle(f"find {folder.name}")
        self.assertIn("May I search", reply)

        reply = self.agent.handle("yes")
        self.assertIn("Found it", reply)
        self.assertTrue(self.store.find(str(folder)))

        reply = self.agent.handle(f"see {folder}")
        self.assertNotIn("May I search", reply)
        self.assertIn(str(folder), reply)

    def test_no_does_not_save(self):
        folder = self.make_folder("blocked")

        self.agent.handle(f"find {folder.name}")
        reply = self.agent.handle("no")

        self.assertIn("won't search", reply)
        self.assertEqual(self.store.find(str(folder)), [])

    def test_multiple_choice_saves_the_selected_folder(self):
        first = self.make_folder("programming", self.tmp / "a")
        second = self.make_folder("programming", self.tmp / "b")
        self.assertNotEqual(first, second)

        self.agent.handle("find programming")
        reply = self.agent.handle("yes")
        self.assertIn("Which one", reply)

        reply = self.agent.handle("2")
        self.assertIn(str(second), reply)
        self.assertTrue(self.store.find(str(second)))

        reply = self.agent.handle("find programming")
        self.assertIn(str(second), reply)
        self.assertNotIn("Which one", reply)

    def test_subfolder_of_granted_folder_needs_no_prompt(self):
        parent = self.make_folder("parent")
        child = parent / "child"
        child.mkdir()
        self.store.add(parent, can_read=True, can_modify=True)

        reply = self.agent.handle(f"see {child}")

        self.assertIn(str(child), reply)
        self.assertNotIn("May I search", reply)

    def test_moved_folder_is_repaired_without_prompt(self):
        folder = self.make_folder("old")
        self.store.add(folder, can_read=True, can_modify=True)

        moved = self.tmp / "moved"
        moved.mkdir()
        folder.rename(moved / "old")

        reply = self.agent.handle(f"see {folder}")

        self.assertIn(str(moved / "old"), reply)
        self.assertNotIn("May I search", reply)
        self.assertEqual(self.store.find(str(folder))[0].path, moved / "old")


class WiringTests(unittest.TestCase):
    def test_desktop_service_shares_the_store(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        store = FolderAccessStore(Path(self._tmp.name) / "access.db", seed=False)
        conversations = ConversationStore(Path(self._tmp.name) / "conversations.json")

        service = DesktopService(
            folder_access=store,
            store=conversations,
        )

        self.assertIs(service.folder_access, store)
        self.assertIs(getattr(service.assistant.locations, "access", None), store)
        self.assertIs(
            getattr(getattr(service.assistant.files, "files", None), "access_store", None),
            store,
        )

    def test_settings_has_an_access_page(self):
        keys = [key for key, _label, _icon in PAGES]

        self.assertIn("access", keys)
        self.assertTrue(hasattr(SettingsDialog, "_build_access"))
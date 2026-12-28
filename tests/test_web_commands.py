"""
Website, search and browser command tests.

No program is started and no real browser tab is opened: every launcher and
opener is a fake, and every executable is a temporary file. The Windows
App Paths registry is faked too, so these tests never read or change the
real registry.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config.applications as applications
from app.assistant import JARVIS
from computer_control.app_launcher import (
    BAD_ADDRESS,
    BrowserLauncher,
    WebsiteOpener,
    resolve_website,
    search_url,
)
from computer_control.launch_commands import LaunchController
from computer_control.web_commands import (
    WebsiteController,
    parse_web_command,
)
from config.applications import (
    BROWSER_KEYS,
    Application,
    ApplicationRegistry,
    resolve_app_path,
    resolve_executable,
)


YOUTUBE = "https://www.youtube.com/"
GOOGLE = "https://www.google.com/"
GITHUB = "https://github.com/"


class ParsingTests(unittest.TestCase):

    def parse(self, text):
        return parse_web_command(text)

    def test_open_website_default_browser(self):
        for text in (
            "open youtube",
            "Open YouTube.",
            "open the youtube website",
            "open youtube video browser",
            "open youtube in default browser",
            "can you open youtube",
            "Can you open YouTube?",
        ):
            command = self.parse(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["intent"], "open_website", text)
            self.assertEqual(command["site"], "youtube", text)
            self.assertEqual(command["url"], YOUTUBE, text)
            self.assertEqual(command["browser"], "", text)

    def test_open_website_in_named_browser(self):
        for text, site, url, browser in (
            ("Open YouTube in Brave", "youtube", YOUTUBE, "brave"),
            ("Open YouTube in Brave Browser", "youtube", YOUTUBE, "brave"),
            ("Open GitHub in Chrome", "github", GITHUB, "chrome"),
            ("open google in microsoft edge", "google", GOOGLE, "edge"),
            ("open youtube in brave browser.", "youtube", YOUTUBE, "brave"),
        ):
            command = self.parse(text)

            self.assertIsNotNone(command, text)
            self.assertEqual(command["intent"], "open_website", text)
            self.assertEqual(command["site"], site, text)
            self.assertEqual(command["url"], url, text)
            self.assertEqual(command["browser"], browser, text)

    def test_unknown_browser_is_kept_for_the_reply(self):
        command = self.parse("open youtube in firefox")

        self.assertIsNotNone(command)
        self.assertEqual(command["browser"], "firefox")

    def test_compound_browser_task_is_left_for_the_model(self):
        self.assertIsNone(
            self.parse("open youtube in brave and search for marathi songs")
        )

    def test_explicit_addresses(self):
        self.assertEqual(
            self.parse("open youtube.com")["url"], "https://youtube.com"
        )
        self.assertEqual(
            self.parse("open https://example.org/page in chrome")["url"],
            "https://example.org/page",
        )
        self.assertEqual(
            self.parse("open https://example.org/page in chrome")["browser"],
            "chrome",
        )

    def test_search_commands(self):
        command = self.parse("Search Python tutorials on YouTube")

        self.assertEqual(command["intent"], "search_website")
        self.assertEqual(command["provider"], "youtube")
        self.assertEqual(command["query"], "Python tutorials")
        self.assertEqual(
            command["url"],
            "https://www.youtube.com/results?search_query=Python+tutorials",
        )

        command = self.parse("Search Python documentation on Google")

        self.assertEqual(command["provider"], "google")
        self.assertEqual(command["query"], "Python documentation")
        self.assertEqual(
            command["url"],
            "https://www.google.com/search?q=Python+documentation",
        )

        command = self.parse("search github for open issues")

        self.assertEqual(command["provider"], "github")
        self.assertEqual(command["query"], "open issues")

    def test_search_query_is_url_encoded(self):
        self.assertEqual(
            search_url("google", "C++ & Python docs"),
            "https://www.google.com/search?q=C%2B%2B+%26+Python+docs",
        )
        self.assertIsNone(search_url("google", "   "))
        self.assertIsNone(search_url("unknown", "cats"))

    def test_applications_are_not_websites(self):
        for text in (
            "open Brave",
            "open Brave Browser",
            "Open Chrome",
            "Open Google Chrome",
            "Open Edge",
            "Open Notepad",
            "launch calculator",
            "open an unknown application",
        ):
            self.assertIsNone(self.parse(text), text)

    def test_files_and_ordinary_chat_are_not_websites(self):
        for text in (
            "open my Downloads folder",
            "open report.pdf",
            "What is Python?",
            "I open the door every morning",
            "tell me how to open a bank account",
            "Can you see my screen?",
            "open two words",
            "open ftp://example.com",
            "open file:///C:/Windows/System32",
            "open javascript:alert(1)",
        ):
            self.assertIsNone(self.parse(text), text)


class BraveRegistryTests(unittest.TestCase):

    def test_brave_is_a_registered_browser(self):
        registry = ApplicationRegistry()
        entry = registry.get("brave")

        self.assertIsNotNone(entry)
        self.assertEqual(entry.key, "brave")
        self.assertEqual(entry.name, "Brave Browser")
        self.assertEqual(registry.get("Brave Browser").key, "brave")
        self.assertEqual(registry.get("brave browser").key, "brave")
        self.assertIn("brave", BROWSER_KEYS)
        self.assertEqual(BROWSER_KEYS, {"brave", "chrome", "edge"})

    def test_brave_has_per_user_and_machine_paths(self):
        entry = applications.APPLICATIONS["brave"]
        joined = " ".join(entry.paths).lower()

        self.assertIn("%localappdata%", joined)
        self.assertIn("%programfiles%", joined)
        self.assertIn("bravesoftware", joined)


class FakeKey:
    def __init__(self, key):
        self.key = key

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_READ = 1
    KEY_WOW64_32KEY = 2
    KEY_WOW64_64KEY = 4

    def __init__(self, entries):
        self.entries = entries
        self.opened = []

    def OpenKey(self, root, path, reserved, access):
        self.opened.append((root, path))
        name = path.rsplit("\\", 1)[-1]
        if (root, name) in self.entries:
            return FakeKey((root, name))
        raise FileNotFoundError(path)

    def QueryValueEx(self, key, name):
        return self.entries[key.key], 1


class AppPathsTests(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.addCleanup(applications.clear_app_path_cache)
        self.folder = Path(self._folder.name)

    def make_exe(self, name="brave.exe"):
        path = self.folder / name
        path.write_bytes(b"MZ")
        return path

    def test_per_user_entry_is_found(self):
        program = self.make_exe()
        fake = FakeWinreg({
            ("HKCU", "brave.exe"): f'"{program}"',
        })

        with patch.dict(sys.modules, {"winreg": fake}):
            raw = applications._read_app_path("brave.exe")

        self.assertEqual(raw, str(program))
        self.assertEqual(fake.opened[0][0], "HKCU")

    def test_machine_wide_entry_is_found(self):
        program = self.make_exe()
        fake = FakeWinreg({
            ("HKLM", "brave.exe"): str(program),
        })

        with patch.dict(sys.modules, {"winreg": fake}):
            raw = applications._read_app_path("brave.exe")

        self.assertEqual(raw, str(program))
        self.assertIn(("HKLM", applications.APP_PATHS_KEY + "\\brave.exe"),
                      fake.opened)

    def test_registry_errors_return_empty_text(self):
        class BrokenWinreg(FakeWinreg):
            def OpenKey(self, *args):
                raise PermissionError("access denied")

        with patch.dict(sys.modules, {"winreg": BrokenWinreg({})}):
            self.assertEqual(applications._read_app_path("brave.exe"), "")

        with patch.dict(sys.modules, {"winreg": None}):
            self.assertEqual(applications._read_app_path("brave.exe"), "")

    def test_resolve_app_path_validates_the_file(self):
        program = self.make_exe()
        found, reason = resolve_app_path("brave.exe", reader=lambda _n: str(program))

        self.assertEqual(found, program)
        self.assertEqual(reason, "")

        script = self.folder / "brave.py"
        script.write_text("print('no')", encoding="utf-8")
        applications.clear_app_path_cache()
        found, _reason = resolve_app_path(
            "brave.exe", reader=lambda _n: str(script)
        )
        self.assertIsNone(found)

        found, _reason = resolve_app_path(
            "brave.exe", reader=lambda _n: str(self.folder / "gone.exe")
        )
        self.assertIsNone(found)

    def test_stale_cache_entry_is_discovered_again(self):
        first = self.make_exe("first.exe")
        second = self.make_exe("second.exe")
        values = [str(first), str(second)]
        reads = []

        def reader(_name):
            reads.append(1)
            return values.pop(0) if values else ""

        found, _reason = resolve_app_path("brave.exe", reader=reader)
        self.assertEqual(found, first)

        # The cached path is checked again every time; nothing is re-read.
        found, _reason = resolve_app_path("brave.exe", reader=reader)
        self.assertEqual(found, first)
        self.assertEqual(len(reads), 1)

        first.unlink()

        found, _reason = resolve_app_path("brave.exe", reader=reader)
        self.assertEqual(found, second)
        self.assertEqual(len(reads), 2)

        second.unlink()

        found, _reason = resolve_app_path("brave.exe", reader=reader)
        self.assertIsNone(found)

    def test_resolve_executable_uses_app_paths_as_fallback(self):
        program = self.make_exe()
        application = Application(
            key="brave", name="Brave Browser", executable="brave.exe"
        )

        with patch.object(applications.shutil, "which", return_value=None), \
                patch.object(
                    applications, "_read_app_path", return_value=str(program)
                ):
            found, reason = resolve_executable(application)

        self.assertEqual(found, program)
        self.assertEqual(reason, "")

    def test_edge_and_chrome_use_app_paths_discovery(self):
        for name, executable in (
            ("msedge.exe", "msedge.exe"),
            ("chrome.exe", "chrome.exe"),
        ):
            program = self.make_exe(name)
            application = Application(
                key=name,
                name=name,
                executable=executable,
                aliases=(name,),
            )

            with patch.object(
                applications.shutil, "which", return_value=None
            ), patch.object(
                applications, "_read_app_path", return_value=str(program)
            ):
                found, reason = resolve_executable(application)

            self.assertEqual(found, program, name)
            self.assertEqual(reason, "", name)

    def test_missing_browser_has_a_controlled_failure(self):
        application = Application(
            key="brave", name="Brave Browser", executable="brave.exe"
        )

        with patch.object(applications.shutil, "which", return_value=None), \
                patch.object(applications, "_read_app_path", return_value=""):
            found, reason = resolve_executable(application)

        self.assertIsNone(found)
        self.assertIn("could not find Brave Browser", reason)


class BrowserLauncherTests(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.folder = Path(self._folder.name)
        self.brave = self.make_exe("brave.exe")
        self.chrome = self.make_exe("chrome.exe")
        self.edge = self.make_exe("msedge.exe")
        self.notepad = self.make_exe("notepad.exe")
        self.registry = ApplicationRegistry({
            "brave": Application(
                key="brave", name="Brave Browser", executable=str(self.brave)
            ),
            "chrome": Application(
                key="chrome", name="Google Chrome", executable=str(self.chrome),
                aliases=("google chrome", "chrome browser"),
            ),
            "edge": Application(
                key="edge", name="Microsoft Edge", executable=str(self.edge)
            ),
            "notepad": Application(
                key="notepad", name="Notepad", executable=str(self.notepad)
            ),
        })
        self.started = []
        self.opened = []
        self.launcher = BrowserLauncher(
            registry=self.registry,
            starter=self.started.append,
            website_opener=WebsiteOpener(
                opener=lambda url: self.opened.append(url) or True
            ),
        )

    def make_exe(self, name):
        path = self.folder / name
        path.write_bytes(b"MZ")
        return path

    def test_default_browser_opens_known_website(self):
        result = self.launcher.open("youtube")

        self.assertTrue(result.success)
        self.assertEqual(self.opened, [YOUTUBE])
        self.assertEqual(self.started, [])
        self.assertEqual(result.url, YOUTUBE)
        self.assertIn("default browser", result.message)

    def test_named_browser_gets_the_url_as_one_argument(self):
        result = self.launcher.open("youtube", browser="brave browser")

        self.assertTrue(result.success)
        self.assertEqual(self.started, [[str(self.brave), YOUTUBE]])
        self.assertEqual(self.opened, [])
        self.assertEqual(result.application, "brave")
        self.assertIn("Brave Browser", result.message)
        self.assertNotIn("loaded", result.message.lower())

    def test_chrome_and_edge_are_supported(self):
        result = self.launcher.open("github", browser="Google Chrome")
        self.assertTrue(result.success)
        self.assertEqual(self.started[-1], [str(self.chrome), GITHUB])

        result = self.launcher.open("google", browser="edge")
        self.assertTrue(result.success)
        self.assertEqual(self.started[-1], [str(self.edge), GOOGLE])

    def test_unknown_browser_lists_supported_browsers(self):
        result = self.launcher.open("youtube", browser="firefox")

        self.assertFalse(result.success)
        self.assertIn("do not have 'firefox' in my browser list", result.message)
        self.assertIn("Brave Browser", result.message)
        self.assertEqual(self.started, [])

    def test_non_browser_application_is_refused(self):
        result = self.launcher.open("youtube", browser="notepad")

        self.assertFalse(result.success)
        self.assertIn("not a browser", result.message)
        self.assertEqual(self.started, [])
        self.assertEqual(self.opened, [])

    def test_missing_browser_program_is_reported(self):
        registry = ApplicationRegistry({
            "brave": Application(
                key="brave", name="Brave Browser",
                executable=str(self.folder / "gone.exe"),
            ),
        })
        launcher = BrowserLauncher(registry=registry, starter=self.started.append)

        result = launcher.open("youtube", browser="brave")

        self.assertFalse(result.success)
        self.assertIn("could not find Brave Browser", result.message)
        self.assertEqual(self.started, [])

    def test_launch_exception_is_reported(self):
        def broken(_argv):
            raise OSError("access denied")

        launcher = BrowserLauncher(
            registry=self.registry, starter=broken,
            website_opener=WebsiteOpener(opener=lambda url: True),
        )
        result = launcher.open("youtube", browser="brave")

        self.assertFalse(result.success)
        self.assertIn("could not start Brave Browser", result.message)

    def test_invalid_url_is_refused(self):
        result = self.launcher.open("two words", browser="brave")

        self.assertFalse(result.success)
        self.assertEqual(result.message, BAD_ADDRESS)
        self.assertEqual(self.started, [])

        for bad in ("file:///C:/Windows", "javascript:alert(1)", "ftp://x.com"):
            result = self.launcher.open(bad)

            self.assertFalse(result.success, bad)
            self.assertEqual(self.opened, [], bad)

    def test_search_opens_encoded_url_in_default_browser(self):
        result = self.launcher.search("youtube", "Python tutorials")

        self.assertTrue(result.success)
        self.assertEqual(
            self.opened,
            ["https://www.youtube.com/results?search_query=Python+tutorials"],
        )

    def test_search_in_named_browser(self):
        result = self.launcher.search("google", "c++ & python", browser="brave")

        self.assertTrue(result.success)
        self.assertEqual(
            self.started,
            [[str(self.brave), "https://www.google.com/search?q=c%2B%2B+%26+python"]],
        )

    def test_website_names_resolve_only_for_known_sites(self):
        self.assertEqual(resolve_website("YouTube"), ("youtube", YOUTUBE))
        self.assertEqual(resolve_website("github.com"), ("", "https://github.com"))
        self.assertEqual(resolve_website("unknown thing"), (None, None))


class ControllerTests(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        folder = Path(self._folder.name)
        self.brave = folder / "brave.exe"
        self.brave.write_bytes(b"MZ")
        self.chrome = folder / "chrome.exe"
        self.chrome.write_bytes(b"MZ")
        self.registry = ApplicationRegistry({
            "brave": Application(
                key="brave", name="Brave Browser", executable=str(self.brave),
                aliases=("brave browser",),
            ),
            "chrome": Application(
                key="chrome", name="Google Chrome", executable=str(self.chrome),
                aliases=("google chrome",),
            ),
            "notepad": Application(
                key="notepad", name="Notepad", executable=str(folder / "notepad.exe"),
            ),
        })
        self.started = []
        self.opened = []
        self.controller = WebsiteController(
            launcher=BrowserLauncher(
                registry=self.registry,
                starter=self.started.append,
                website_opener=WebsiteOpener(
                    opener=lambda url: self.opened.append(url) or True
                ),
            ),
            registry=self.registry,
        )

    def test_open_youtube_in_brave(self):
        reply = self.controller.handle("Open YouTube in Brave Browser")

        self.assertEqual(reply, f"Opened {YOUTUBE} in Brave Browser.")
        self.assertEqual(self.started, [[str(self.brave), YOUTUBE]])

    def test_open_youtube_video_browser(self):
        reply = self.controller.handle("open youtube video browser")

        self.assertIn("default browser", reply)
        self.assertEqual(self.opened, [YOUTUBE])
        self.assertEqual(self.started, [])

    def test_search_youtube(self):
        reply = self.controller.handle("Search Python tutorials on YouTube")

        self.assertIn("default browser", reply)
        self.assertEqual(
            self.opened,
            ["https://www.youtube.com/results?search_query=Python+tutorials"],
        )

    def test_non_web_commands_are_not_answered(self):
        for text in (
            "open Brave",
            "open notepad",
            "what is python?",
            "open in chrome",
            "search on youtube",
        ):
            self.assertIsNone(self.controller.handle(text), text)


class AssistantTests(unittest.TestCase):

    def make_jarvis(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        brave = base / "brave.exe"
        brave.write_bytes(b"MZ")
        notepad = base / "notepad.exe"
        notepad.write_bytes(b"MZ")

        registry = ApplicationRegistry({
            "brave": Application(
                key="brave", name="Brave Browser", executable=str(brave),
                aliases=("brave browser",),
            ),
            "notepad": Application(
                key="notepad", name="Notepad", executable=str(notepad),
            ),
        })
        app_started = []
        browser_started = []
        opened = []
        launch = LaunchController(
            launcher=__import__(
                "computer_control.app_launcher", fromlist=["AppLauncher"]
            ).AppLauncher(
                registry=registry, starter=app_started.append,
                uri_opener=lambda uri: None,
            ),
            registry=registry,
        )
        web_commands = WebsiteController(
            launcher=BrowserLauncher(
                registry=registry,
                starter=browser_started.append,
                website_opener=WebsiteOpener(
                    opener=lambda url: opened.append(url) or True
                ),
            ),
            registry=registry,
        )
        jarvis = JARVIS(launch=launch, web_commands=web_commands)
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "The answer."

        return jarvis, app_started, browser_started, opened, brave

    def test_website_command_is_answered_locally(self):
        jarvis, app_started, browser_started, opened, _brave = self.make_jarvis()

        reply = jarvis.ask("Open YouTube in Brave Browser")

        self.assertEqual(reply, f"Opened {YOUTUBE} in Brave Browser.")
        self.assertEqual(browser_started, [[str(_brave), YOUTUBE]])
        self.assertEqual(app_started, [])
        jarvis.llm.generate.assert_not_called()

    def test_open_brave_is_still_an_application_launch(self):
        jarvis, app_started, browser_started, opened, brave = self.make_jarvis()

        reply = jarvis.ask("open brave")

        self.assertIn("Brave Browser", reply)
        self.assertEqual(app_started, [str(brave)])
        self.assertEqual(browser_started, [])
        self.assertEqual(opened, [])
        jarvis.llm.generate.assert_not_called()

    def test_youtube_video_browser_is_not_an_application(self):
        jarvis, app_started, browser_started, opened, _brave = self.make_jarvis()

        reply = jarvis.ask("open youtube video browser")

        self.assertNotIn("do not have", reply)
        self.assertIn("default browser", reply)
        self.assertEqual(opened, [YOUTUBE])
        self.assertEqual(app_started, [])
        jarvis.llm.generate.assert_not_called()


if __name__ == "__main__":
    unittest.main()

"""Mechanical open-app and open-URL tool tests. No app or browser opens."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from computer_control.action_toolset import build_action_registry
from tools.errors import InvalidArguments, ToolFailed
from tools.registry import ToolRegistry


class FakeBrowserLauncher:
    def __init__(self, success=True):
        self.calls = []
        self.success = success

    def open(self, target, browser=None):
        self.calls.append((target, browser))

        from computer_control.app_launcher import LaunchResult

        if not self.success:
            return LaunchResult(False, "I could not open that website.")

        return LaunchResult(
            True,
            f"Opened {target} in Brave Browser.",
            application="brave",
            url=target,
        )


class FakeAppLauncher:
    def __init__(self, success=True):
        self.calls = []
        self.success = success

    def open_app(self, name):
        self.calls.append(name)

        from computer_control.app_launcher import LaunchResult

        if not self.success:
            return LaunchResult(False, "I do not have that app.")

        return LaunchResult(
            True, f"Opened {name}.", application=name.lower()
        )


class ActionToolTests(unittest.TestCase):

    def make_registry(self, browser=None, apps=None):
        browser = browser or FakeBrowserLauncher()
        apps = apps or FakeAppLauncher()
        registry = build_action_registry(
            ToolRegistry(),
            browser_launcher=browser,
            app_launcher=apps,
        )

        return registry, browser, apps

    def test_open_url_builds_a_safe_address_and_browser(self):
        registry, browser, apps = self.make_registry()

        result = registry.get("open_url").handler(
            url=(
                "https://www.youtube.com/results"
                "?search_query=marathi+songs"
            ),
            browser="brave",
        )

        self.assertIn("Opened", result["message"])
        self.assertEqual(browser.calls, [(
            "https://www.youtube.com/results?search_query=marathi+songs",
            "brave",
        )])
        self.assertEqual(apps.calls, [])

    def test_open_url_refuses_a_non_web_address(self):
        registry, browser, _apps = self.make_registry()

        with self.assertRaises(InvalidArguments):
            registry.get("open_url").handler(
                url="C:\\Windows\\System32\\cmd.exe"
            )

        self.assertEqual(browser.calls, [])

    def test_open_url_reports_a_browser_error(self):
        registry, _browser, _apps = self.make_registry(
            browser=FakeBrowserLauncher(success=False)
        )

        with self.assertRaises(ToolFailed):
            registry.get("open_url").handler(
                url="https://www.youtube.com/"
            )

    def test_open_application_uses_the_allowlist(self):
        registry, _browser, apps = self.make_registry()

        result = registry.get("open_application").handler(
            application="notepad"
        )

        self.assertEqual(apps.calls, ["notepad"])
        self.assertIn("Opened", result["message"])

    def test_unknown_app_is_reported(self):
        registry, _browser, _apps = self.make_registry(
            apps=FakeAppLauncher(success=False)
        )

        with self.assertRaises(ToolFailed):
            registry.get("open_application").handler(application="ghost")


if __name__ == "__main__":
    unittest.main()

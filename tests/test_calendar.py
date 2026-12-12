"""
Calendar tests.

No test uses a real account, the internet, or an LM Studio model.
The calendar file lives in a temp folder. The file is deleted after.
"""

import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from localcalendar.commands import CalendarController, parse_calendar_command
from localcalendar.errors import CalendarError
from localcalendar.service import CalendarService
from localcalendar.toolset import TOOL_NAMES, build_calendar_registry, looks_like_calendar_request
from tools.registry import ToolRegistry


class CalendarServiceTests(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "calendar.json"
        self.service = CalendarService(path=self.path)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_empty_calendar_has_no_events(self):
        self.assertEqual(self.service.list_events(), [])
        self.assertFalse(self.path.exists())

    def test_add_and_list_round_trip(self):
        event = self.service.add_event(
            "Dentist", "2026-12-15T10:00", location="Clinic"
        )
        self.assertEqual(event["title"], "Dentist")
        self.assertEqual(event["location"], "Clinic")
        events = self.service.list_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], event["id"])
        # default end is one hour later
        self.assertEqual(events[0]["end"], "2026-12-15T11:00")

    def test_events_on_one_day(self):
        self.service.add_event("A", "2026-12-15T09:00")
        self.service.add_event("B", "2026-12-16T09:00")
        day = self.service.events_on("2026-12-15")
        self.assertEqual([e["title"] for e in day], ["A"])

    def test_bad_date_is_an_error_not_a_guess(self):
        with self.assertRaises(CalendarError):
            self.service.add_event("X", "not a date")

    def test_end_before_start_is_an_error(self):
        with self.assertRaises(CalendarError):
            self.service.add_event(
                "X", "2026-12-15T10:00", end="2026-12-15T09:00"
            )

    def test_delete_by_title(self):
        self.service.add_event("Dentist", "2026-12-15T10:00")
        removed = self.service.delete_event(title="Dentist")
        self.assertEqual(removed["title"], "Dentist")
        self.assertEqual(self.service.list_events(), [])

    def test_delete_missing_title_raises(self):
        with self.assertRaises(CalendarError):
            self.service.delete_event(title="Nope")

    def test_find_by_location(self):
        self.service.add_event("Call", "2026-12-15T10:00", location="Office")
        self.assertEqual(len(self.service.find("office")), 1)
        self.assertEqual(self.service.find("zzz"), [])


class CalendarToolTests(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.service = CalendarService(path=self.tmp / "calendar.json")
        self.registry = ToolRegistry()
        build_calendar_registry(self.registry, service=self.service)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all_tools_registered(self):
        for name in TOOL_NAMES:
            self.assertTrue(self.registry.has(name), name)

    def test_gate_words(self):
        self.assertTrue(looks_like_calendar_request("whats on my calendar"))
        self.assertTrue(looks_like_calendar_request("add a meeting tomorrow"))
        self.assertFalse(looks_like_calendar_request("what is the weather"))

    def test_add_then_list_via_tools(self):
        tool = self.registry.get("add_calendar_event")
        result = tool.handler(
            title="Dentist", start="2026-12-15T10:00", location="Clinic"
        )
        self.assertIn("Added to calendar", result["message"])
        self.assertIn("Dentist", result["message"])

        listing = self.registry.get("list_calendar_events").handler(
            date="2026-12-15"
        )
        self.assertIn("Dentist", listing["message"])
        self.assertEqual(len(listing["data"]["events"]), 1)

    def test_delete_via_tool(self):
        self.service.add_event("Dentist", "2026-12-15T10:00")
        result = self.registry.get("delete_calendar_event").handler(
            title="Dentist"
        )
        self.assertIn("Deleted", result["message"])
        self.assertEqual(self.service.list_events(), [])


class CalendarCommandTests(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.service = CalendarService(path=self.tmp / "calendar.json")
        self.controller = CalendarController(service=self.service)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_list(self):
        cmd = parse_calendar_command("what's on my calendar")
        self.assertIsNotNone(cmd)
        self.assertEqual(cmd["action"], "list")

    def test_parse_add_tomorrow(self):
        cmd = parse_calendar_command("add dentist tomorrow at 10 am")
        self.assertIsNotNone(cmd)
        self.assertEqual(cmd["action"], "add")
        self.assertEqual(cmd["title"].lower(), "dentist")
        expected = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        self.assertTrue(cmd["start"].startswith(expected))
        self.assertIn("T10:00", cmd["start"])

    def test_add_then_list_reply(self):
        reply = self.controller.handle("add dentist tomorrow at 10 am")
        self.assertIn("Added to calendar", reply)
        self.assertIn("dentist", reply.lower())

        reply = self.controller.handle("what's on my calendar")
        self.assertIn("dentist", reply.lower())

    def test_empty_calendar_reply_is_honest(self):
        reply = self.controller.handle("what's on my calendar")
        self.assertIn("no upcoming", reply.lower())

    def test_delete_reply(self):
        self.service.add_event("Dentist", "2026-12-15T10:00")
        reply = self.controller.handle("delete Dentist")
        self.assertIn("Deleted", reply)

    def test_unrelated_sentence_returns_none(self):
        self.assertIsNone(self.controller.handle("what is the weather today"))
        self.assertIsNone(self.controller.handle("hello there"))


if __name__ == "__main__":
    unittest.main()

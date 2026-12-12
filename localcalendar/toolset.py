"""
Calendar tools for the unified tool registry.

Data comes only from the local calendar file via CalendarService.
No date or event is ever invented.
"""

import re
from datetime import datetime

from localcalendar.errors import CalendarError
from localcalendar.service import CalendarService
from config.settings import Settings
from tools.errors import InvalidArguments, ToolFailed
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter


PERMISSION = "calendar"

TOOL_NAMES = (
    "list_calendar_events",
    "add_calendar_event",
    "delete_calendar_event",
)

CALENDAR_WORDS = frozenset((
    "calendar", "appointment", "appointments", "meeting", "meetings",
    "event", "events", "schedule", "scheduled", "reminder",
    "reminders", "agenda",
))


def looks_like_calendar_request(text):
    """True when the sentence is about calendar events."""
    words = set(re.findall(r"[a-z]+", str(text or "").lower()))
    return bool(words & CALENDAR_WORDS)


def _checked(function):
    """Turn a calendar error into a clear, safe tool error."""

    def wrapper(**arguments):
        try:
            return function(**arguments)
        except CalendarError as error:
            raise ToolFailed(str(error)) from error

    wrapper.__name__ = getattr(function, "__name__", "tool")
    return wrapper


def _when_label(iso_text):
    """'2026-12-15T10:00' -> '15 December 2026 at 10:00'."""
    try:
        dt = datetime.fromisoformat(str(iso_text))
    except ValueError:
        return str(iso_text)
    return dt.strftime("%d %B %Y at %H:%M")


def _describe(event):
    line = f"{event['title']} — {_when_label(event['start'])}"
    if event.get("location"):
        line += f", at {event['location']}"
    if event.get("note"):
        line += f" ({event['note']})"
    return line


def build_calendar_registry(registry=None, service=None, permission=PERMISSION):
    """Register list, add and delete calendar tools."""

    registry = registry if registry is not None else ToolRegistry()
    service = service if service is not None else CalendarService()
    max_events = max(1, int(getattr(Settings, "CALENDAR_MAX_LIST", 20)))

    def list_events(start=None, end=None, date=None):
        if date:
            events = service.events_on(date)
        elif start or end:
            events = service.list_events(start=start, end=end)
        else:
            events = service.list_events()
            # default view: next 7 days from now
            now = datetime.now()
            events = [
                e for e in events
                if datetime.fromisoformat(e["start"]) >= now.replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
            ][:max_events]
        if not events:
            return {
                "message": "You have no calendar events for that time.",
                "data": {"events": []},
            }
        lines = ["Calendar events:"]
        for e in events:
            lines.append("- " + _describe(e))
        return {
            "message": "\n".join(lines),
            "data": {"events": events},
        }

    def add_event(title, start, end=None, location="", note=""):
        event = service.add_event(
            title=title, start=start, end=end,
            location=location or "", note=note or "",
        )
        return {
            "message": f"Added to calendar: {_describe(event)}.",
            "data": {"event": event},
        }

    def delete_event(event_id=None, title=None):
        if not event_id and not title:
            raise InvalidArguments(
                "Say which event to delete, by id or title."
            )
        removed = service.delete_event(event_id=event_id, title=title)
        return {
            "message": f"Deleted from calendar: {_describe(removed)}.",
            "data": {"event": removed},
        }

    registry.register(Tool(
        name="list_calendar_events",
        description="List calendar events. Use date (YYYY-MM-DD) for one "
                    "day, or start/end ISO dates for a range. With no "
                    "dates, lists upcoming events.",
        handler=_checked(list_events),
        parameters=(
            Parameter("date", "string", "One day, YYYY-MM-DD",
                      required=False, default=""),
            Parameter("start", "string", "Range start, ISO datetime",
                      required=False, default=""),
            Parameter("end", "string", "Range end, ISO datetime",
                      required=False, default=""),
        ),
        permissions=(permission,),
        category="calendar",
    ))

    registry.register(Tool(
        name="add_calendar_event",
        description="Add an event to the local calendar. start is an "
                    "ISO datetime like 2026-12-15T10:00. end is optional "
                    "(default one hour later).",
        handler=_checked(add_event),
        parameters=(
            Parameter("title", "string", "Event title",
                      min_length=1, max_length=120),
            Parameter("start", "string",
                      "Start datetime, ISO, e.g. 2026-12-15T10:00"),
            Parameter("end", "string", "End datetime, ISO",
                      required=False, default=""),
            Parameter("location", "string", "Place of the event",
                      required=False, default=""),
            Parameter("note", "string", "Short note",
                      required=False, default=""),
        ),
        permissions=(permission,),
        category="calendar",
    ))

    registry.register(Tool(
        name="delete_calendar_event",
        description="Delete one calendar event by id or by exact title "
                    "match. Ask the user when several events match.",
        handler=_checked(delete_event),
        parameters=(
            Parameter("event_id", "string", "Event id from a list",
                      required=False, default=""),
            Parameter("title", "string", "Event title to delete",
                      required=False, default=""),
        ),
        permissions=(permission,),
        category="calendar",
    ))

    return registry

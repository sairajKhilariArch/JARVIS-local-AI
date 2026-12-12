"""
Natural-language calendar commands.

Parsing and replies only. Replies are built from the stored events,
so no date, time or title is ever invented.
"""

import re
from datetime import datetime, timedelta

from localcalendar.errors import CalendarError
from localcalendar.service import CalendarService


# ---- date / time parsing helpers (small, honest) --------------------

_TIME_RE = re.compile(
    r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.IGNORECASE
)
_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def _parse_time(text):
    """'10 am', '10:30', '14:00' -> (hour, minute) or None."""
    m = _TIME_RE.search(str(text or ""))
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ampm = (m.group(3) or "").lower()
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return (hour, minute)


def _parse_day(text, now=None):
    """Today / tomorrow / weekday / ISO date -> date, or None."""
    now = now or datetime.now()
    lowered = str(text or "").lower()
    m = _ISO_DATE_RE.search(lowered)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)),
                            int(m.group(3))).date()
        except ValueError:
            return None
    if "tomorrow" in lowered:
        return (now + timedelta(days=1)).date()
    if "today" in lowered:
        return now.date()
    weekdays = {
        "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
        "friday": 4, "saturday": 5, "sunday": 6,
    }
    for name, idx in weekdays.items():
        if re.search(rf"\b{name}\b", lowered):
            delta = (idx - now.weekday()) % 7
            return (now + timedelta(days=delta)).date()
    return None


def _when_label(iso_text):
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


# ---- command patterns ------------------------------------------------

LIST_PATTERNS = (
    re.compile(r"^(?:what(?:'s| is)|show|tell me|list)(?:\s+me)?\s+(?:my\s+)?calendar(?:\s+events)?(?:\s+(?:for|on)\s+(.+?))?\s*[.!?]*$", re.IGNORECASE),
    re.compile(r"^(?:what(?:'s| is)|show|tell me|list)(?:\s+me)?\s+(?:my\s+)?(?:schedule|agenda|appointments?)(?:\s+(?:for|on)\s+(.+?))?\s*[.!?]*$", re.IGNORECASE),
    re.compile(r"^(?:do i have|what do i have)(?:\s+anything)?(?:\s+(?:scheduled|planned))?(?:\s+(.+?))?\s*[.!?]*$", re.IGNORECASE),
    re.compile(r"^what(?:'s| is) scheduled(?:\s+(?:for|on)\s+(.+?))?\s*[.!?]*$", re.IGNORECASE),
    re.compile(r"^whats on(?:\s+my)?(?:\s+calendar)?(?:\s+(?:for|on)\s+(.+?))?\s*[.!?]*$", re.IGNORECASE),
    re.compile(r"^what(?:'s| is) on(?:\s+my)?(?:\s+calendar)?(?:\s+(?:for|on)\s+(.+?))?\s*[.!?]*$", re.IGNORECASE),
)

ADD_PATTERNS = (
    re.compile(r"^(?:add|schedule|book|put|create)(?:\s+an?\s+|\s+)(?:event|appointment|meeting)?\s*(.+?)\s*(?:on|at|for)\s+(.+)$", re.IGNORECASE),
    re.compile(r"^(?:add|schedule|book|put|create)(?:\s+an?\s+|\s+)(.+?)\s+(today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:\s+at\s+(.+))?\s*[.!?]*$", re.IGNORECASE),
    re.compile(r"^(?:remind me)(?:\s+to)?\s+(.+?)\s*(?:on|at|for)\s+(.+)$", re.IGNORECASE),
)

DELETE_PATTERNS = (
    re.compile(r"^(?:delete|cancel|remove)\s+(?:the\s+)?(?:event|appointment|meeting)?\s*(.+?)\s*[.!?]*$", re.IGNORECASE),
)


def _split_title_when(rest):
    """'Dentist tomorrow at 10 am' -> (title, day_text, time_text)."""
    text = str(rest or "").strip().strip(" .!?")
    time_text = ""
    m = _TIME_RE.search(text)
    if m:
        time_text = m.group(0)
        # keep day words, drop the time chunk
        text = (text[:m.start()] + " " + text[m.end():]).strip()
    day = _parse_day(text)
    title = re.sub(
        r"\b(today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        "", text, flags=re.IGNORECASE,
    )
    title = " ".join(title.split()).strip(" -:,.!?")
    return title, day, time_text


def parse_calendar_command(text):
    """A calendar command description, or None for anything else."""
    message = str(text or "").strip()
    if not message:
        return None

    for pattern in DELETE_PATTERNS:
        m = pattern.match(message)
        if m and ("cancel" in message.lower()
                  or "delete" in message.lower()
                  or "remove" in message.lower()):
            title = m.group(1).strip(" .!?")
            if title and title.lower() not in ("event", "appointment", "meeting"):
                return {"action": "delete", "title": title}

    for pattern in ADD_PATTERNS:
        m = pattern.match(message)
        if m:
            groups = m.groups()
            if len(groups) == 3 and groups[2] is not None and _parse_day(groups[1] or "") is not None and _TIME_RE.search(groups[1] or "") is None and _parse_day(groups[0] or "") is None:
                # weekday pattern: title, day, optional time
                title = " ".join((groups[0] or "").split()).strip(" -:,.!?")
                day = _parse_day(groups[1])
                clock = _parse_time(groups[2]) or (10, 0)
                if title and day is not None:
                    start = datetime.combine(day, datetime.min.time()).replace(
                        hour=clock[0], minute=clock[1]
                    )
                    return {
                        "action": "add",
                        "title": title,
                        "start": start.isoformat(timespec="minutes"),
                    }
                if title:
                    return {"action": "add_needs_date", "title": title}
                continue
            title, day, time_text = _split_title_when(m.group(1))
            when_text = m.group(2)
            if day is None:
                day = _parse_day(when_text)
            clock = _parse_time(time_text) or _parse_time(when_text) or (10, 0)
            if title and day is not None:
                start = datetime.combine(day, datetime.min.time()).replace(
                    hour=clock[0], minute=clock[1]
                )
                return {
                    "action": "add",
                    "title": title,
                    "start": start.isoformat(timespec="minutes"),
                }
            if title:
                return {"action": "add_needs_date", "title": title}

    for pattern in LIST_PATTERNS:
        m = pattern.match(message)
        if m:
            rest = ""
            try:
                rest = m.group(1) or ""
            except IndexError:
                rest = ""
            day = _parse_day(rest or message)
            # "what's on my calendar" with no day word means upcoming.
            if day is None and not rest:
                day = None
            return {"action": "list", "day": day}

    # "what's on tomorrow" style
    lowered = message.lower()
    if re.search(r"\bwhat(?:'s| is) on\b", lowered) and _parse_day(message) is not None:
        return {"action": "list", "day": _parse_day(message)}

    return None


class CalendarController:
    """Direct calendar questions and commands. No model call needed."""

    def __init__(self, service=None, executor=None):
        self.service = service if service is not None else CalendarService()
        self.executor = executor

    def handle(self, text):
        """Reply to a calendar command, or None for every other sentence."""
        message = str(text or "").strip()
        if not message:
            return None
        command = parse_calendar_command(message)
        if command is None:
            return None
        try:
            return self._answer(command)
        except CalendarError as error:
            return str(error)

    def _answer(self, command):
        action = command["action"]

        if action == "add_needs_date":
            return (
                f"When should I add '{command['title']}'? "
                "Say a day and time, like tomorrow at 10 am."
            )

        if action == "add":
            if (self.executor is not None
                    and self.executor.registry.has("add_calendar_event")):
                result = self.executor.run(
                    "add_calendar_event",
                    {"title": command["title"], "start": command["start"]},
                )
                return result.message if hasattr(result, "message") else str(result)
            event = self.service.add_event(
                title=command["title"], start=command["start"]
            )
            return f"Added to calendar: {_describe(event)}."

        if action == "delete":
            if (self.executor is not None
                    and self.executor.registry.has("delete_calendar_event")):
                result = self.executor.run(
                    "delete_calendar_event",
                    {"title": command["title"]},
                )
                return result.message if hasattr(result, "message") else str(result)
            removed = self.service.delete_event(title=command["title"])
            return f"Deleted from calendar: {_describe(removed)}."

        # list
        day = command.get("day")
        if day is not None:
            events = self.service.events_on(day.isoformat())
            if not events:
                return f"You have no calendar events on {day.strftime('%d %B %Y')}."
        else:
            now = datetime.now()
            events = [
                e for e in self.service.list_events()
                if datetime.fromisoformat(e["start"]) >= now.replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
            ][:20]
            if not events:
                return "You have no upcoming calendar events."
        lines = ["Calendar events:"]
        for e in events:
            lines.append("- " + _describe(e))
        return "\n".join(lines)

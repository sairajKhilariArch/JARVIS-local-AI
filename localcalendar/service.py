"""
Local calendar storage.

One JSON file holds all events. The file is created on first use.
Reads never invent data: a missing file means no events.
Writes validate every event before saving.
"""

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from localcalendar.errors import CalendarError, EventNotFound
from config.settings import Settings


def _parse_dt(value):
    """Parse an ISO datetime string. Raise CalendarError on bad input."""
    text = str(value or "").strip()
    if not text:
        raise CalendarError("A date and time are needed.")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        raise CalendarError(
            f"I could not read the date and time '{text}'. "
            "Use a form like 2026-12-15T10:00."
        )
    return dt


def _clean_event(raw):
    """Validate one stored event dict. Return clean dict or raise."""
    if not isinstance(raw, dict):
        raise CalendarError("One saved event is not readable.")
    title = str(raw.get("title") or "").strip()
    if not title:
        raise CalendarError("An event needs a title.")
    start = _parse_dt(raw.get("start"))
    end_raw = raw.get("end")
    end = _parse_dt(end_raw) if end_raw else start + timedelta(hours=1)
    if end < start:
        raise CalendarError("The event end is before its start.")
    return {
        "id": str(raw.get("id") or uuid.uuid4().hex),
        "title": title,
        "start": start.isoformat(timespec="minutes"),
        "end": end.isoformat(timespec="minutes"),
        "location": str(raw.get("location") or "").strip(),
        "note": str(raw.get("note") or "").strip(),
    }


class CalendarService:
    """Add, list, find and delete events in the local calendar file."""

    def __init__(self, path=None):
        if path is not None:
            self.path = Path(path)
        else:
            default = getattr(Settings, "CALENDAR_FILE", "")
            self.path = Path(default) if default else Path("memory/calendar.json")

    # ------------------------------------------------------------------
    # storage

    def _load(self):
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise CalendarError(
                "I could not read the calendar file. It may be damaged."
            ) from error
        if not isinstance(data, list):
            raise CalendarError("The calendar file has a bad form.")
        events = []
        for raw in data:
            try:
                events.append(_clean_event(raw))
            except CalendarError:
                continue
        events.sort(key=lambda e: e["start"])
        return events

    def _save(self, events):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(events, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            tmp.replace(self.path)
        except OSError as error:
            raise CalendarError(
                "I could not save the calendar file."
            ) from error

    # ------------------------------------------------------------------
    # operations

    def add_event(self, title, start, end=None, location="", note=""):
        event = _clean_event({
            "id": uuid.uuid4().hex,
            "title": title,
            "start": start,
            "end": end,
            "location": location,
            "note": note,
        })
        events = self._load()
        events.append(event)
        events.sort(key=lambda e: e["start"])
        self._save(events)
        return event

    def list_events(self, start=None, end=None):
        """Events in [start, end] when given, else all. Sorted by start."""
        events = self._load()
        if start:
            lo = _parse_dt(start)
            events = [e for e in events if _parse_dt(e["start"]) >= lo]
        if end:
            hi = _parse_dt(end)
            events = [e for e in events if _parse_dt(e["start"]) <= hi]
        return events

    def events_on(self, day):
        """Events on one local date (YYYY-MM-DD or datetime)."""
        if "T" in str(day):
            day_date = _parse_dt(day).date()
        else:
            try:
                day_date = datetime.strptime(str(day)[:10], "%Y-%m-%d").date()
            except ValueError as error:
                raise CalendarError(
                    "I need a date like 2026-12-15."
                ) from error
        lo = datetime.combine(day_date, datetime.min.time())
        hi = lo + timedelta(days=1)
        return [
            e for e in self._load()
            if lo <= _parse_dt(e["start"]) < hi
        ]

    def upcoming(self, hours=24, now=None):
        now = now or datetime.now()
        hi = now + timedelta(hours=max(0, int(hours)))
        return [
            e for e in self._load()
            if now <= _parse_dt(e["start"]) <= hi
        ]

    def find(self, query):
        """Events whose title, location or note contains query (folded)."""
        needle = str(query or "").strip().lower()
        if not needle:
            return []
        return [
            e for e in self._load()
            if needle in e["title"].lower()
            or needle in e["location"].lower()
            or needle in e["note"].lower()
        ]

    def delete_event(self, event_id=None, title=None):
        events = self._load()
        target = None
        if event_id:
            for e in events:
                if e["id"] == str(event_id):
                    target = e
                    break
        elif title:
            matches = self.find(title)
            if not matches:
                raise EventNotFound(
                    f"I found no event with '{title}' in the title."
                )
            if len(matches) > 1:
                raise CalendarError(
                    f"Several events match '{title}'. "
                    "Say which one, by date."
                )
            target = matches[0]
        else:
            raise CalendarError("Which event should I delete?")
        if target is None:
            raise EventNotFound("I found no event with that id.")
        self._save([e for e in events if e["id"] != target["id"]])
        return target

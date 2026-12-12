"""Errors that carry a message JARVIS can simply say out loud."""


class CalendarError(Exception):
    """Calendar could not read, save or find an event."""


class EventNotFound(CalendarError):
    """No event matches the given id or title."""

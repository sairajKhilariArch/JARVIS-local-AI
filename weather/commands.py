"""
Natural-language weather commands.

Parsing and replies only. Replies are built from the structured fields the
weather API returned, so no number, date or condition is ever invented.
"""


import re
from datetime import date

from weather.errors import LocationAmbiguous, WeatherError
from weather.service import WeatherService


CURRENT_COMMANDS = (
    re.compile(
        r"^(?:what(?:'s| is)\s+)?(?:the\s+)?(?:current\s+)?weather"
        r"(?:\s+like)?(?:\s+(?:in|at|for)\s+(?P<location>.+?))?"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:how(?:'s| is)\s+)?(?:the\s+)?weather(?:\s+like)?"
        r"(?:\s+(?:in|at|for)\s+(?P<location>.+?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:what(?:'s| is)\s+)?(?:the\s+)?temperature"
        r"(?:\s+(?:in|at|for)\s+(?P<location>.+?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^how\s+(?:hot|cold|warm)\s+is\s+it"
        r"(?:\s+(?:in|at)\s+(?P<location>.+?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

RAIN_COMMANDS = (
    re.compile(
        r"^(?:will|is)\s+it\s+(?:going\s+to\s+|gonna\s+)?rain"
        r"(?:\s+(?:today|tomorrow))?"
        r"(?:\s+(?:in|at|for)\s+(?P<location>.+?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:what(?:'s| is)\s+)?(?:the\s+)?(?:chance|probability|likelihood)"
        r"\s+of\s+rain(?:\s+(?:today|tomorrow))?"
        r"(?:\s+(?:in|at|for)\s+(?P<location>.+?))?"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

FORECAST_COMMANDS = (
    re.compile(
        r"^(?:what(?:'s| is)\s+)?(?:the\s+)?(?:weather\s+)?"
        r"(?P<days>\d+)?\s*(?:day\s+)?forecast"
        r"(?:\s+(?:for|in|at)\s+(?P<location>.+?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:how(?:'s| is)\s+)?(?:the\s+)?weather\s+(?:for\s+)?"
        r"(?:the\s+)?next\s+(?P<days>\d+)\s+days"
        r"(?:\s+(?:in|at|for)\s+(?P<location>.+?))?\s*[.!?]*$",
        re.IGNORECASE,
    ),
)


def clean_location(text):
    """'the city of London' -> 'London'."""

    cleaned = str(text or "").strip().strip(" .!?\"'")
    cleaned = re.sub(
        r"^(?:the\s+)?(?:city\s+of\s+|town\s+of\s+)", "", cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+(?:today|tomorrow|right now|now)$", "", cleaned,
                     flags=re.IGNORECASE)

    return cleaned.strip(" .!?\"'")


def parse_weather_command(text):
    """A weather command description, or None for anything else."""

    message = str(text or "").strip()

    if not message:
        return None

    lowered = message.lower()
    when = "tomorrow" if "tomorrow" in lowered else "today"

    for pattern in RAIN_COMMANDS:
        match = pattern.match(message)

        if match is not None:
            return {
                "action": "rain",
                "location": clean_location(match.group("location")),
                "when": when,
            }

    for pattern in FORECAST_COMMANDS:
        match = pattern.match(message)

        if match is not None:
            days = match.groupdict().get("days")

            return {
                "action": "forecast",
                "location": clean_location(match.group("location")),
                "days": int(days) if days else None,
            }

    for pattern in CURRENT_COMMANDS:
        match = pattern.match(message)

        if match is not None:
            return {
                "action": "current",
                "location": clean_location(match.group("location")),
            }

    return None


class WeatherController:

    def __init__(self, service=None, executor=None):

        self.service = (
            service if service is not None else WeatherService()
        )

        # With the unified executor, a weather question runs the registered
        # weather tool. The tool message is built from the API fields only.
        self.executor = executor

        # The last weather question that asked for a place. A short answer
        # such as "Maharashtra" continues that question.
        self.pending = None

    def handle(self, text):
        """Reply to a weather question, or None for every other sentence."""

        message = str(text or "").strip()

        if not message:
            return None

        command = parse_weather_command(message)

        if command is None and self.pending is not None:
            command = self._follow_up(message)

        if command is None:
            return None

        try:
            reply = self._answer(command)
            self.pending = None

            return reply
        except LocationAmbiguous as error:
            # Keep the question, so the next short message can settle it.
            self.pending = command

            return str(error)
        except WeatherError as error:
            self.pending = None

            return str(error)

    def _answer(self, command):
        """Run one parsed weather command."""

        if (
            self.executor is not None
            and self.executor.registry.has("get_current_weather")
        ):
            return self._tool_reply(command)

        if command["action"] == "rain":
            return self._rain_reply(command)

        if command["action"] == "forecast":
            return self._forecast_reply(command)

        return self._current_reply(command)

    def _follow_up(self, message):
        """The waiting question with the user's place added."""

        answer = " ".join(message.strip().strip(" .!?").split())

        # Only a short place answer continues the question. A new request,
        # a question or a long sentence is handled normally.
        if (
            not answer
            or len(answer) > 60
            or len(answer.split()) > 6
            or answer.lower().startswith(("what", "how", "will", "is"))
        ):
            return None

        previous = self.pending or {}
        asked = str(previous.get("location") or "").strip()
        combined = f"{asked}, {answer}" if asked else answer

        command = dict(previous)
        command["location"] = combined

        return command

    # ------------------------------------------------------------------

    def _tool_reply(self, command):
        """Run the weather tool through the shared executor."""

        action = command.get("action")
        location = command.get("location") or self.service.default_location

        if action == "current":
            return self.executor.execute(
                "get_current_weather", {"location": location}
            ).message

        if action == "forecast":
            days = command.get("days") or self.service.max_days
            days = max(1, min(int(days), int(self.service.max_days)))

            return self.executor.execute(
                "get_weather_forecast",
                {"location": location, "days": days},
            ).message

        result = self.executor.execute(
            "get_weather_forecast", {"location": location, "days": 2}
        )

        if not result.ok:
            return result.message

        return self._rain_from_data(result.data, command.get("when"))

    @staticmethod
    def _rain_from_data(data, when):
        """A rain sentence from the forecast tool data."""

        data = data or {}
        days = data.get("days") or []
        place = (data.get("location") or {}).get("label", "that place")

        if not days:
            return "I do not have a forecast for that day."

        index = 1 if when == "tomorrow" and len(days) > 1 else 0
        day = days[index]
        label = "Tomorrow" if index == 1 else "Today"

        chance = day.get("rain_probability_percent")
        precipitation = day.get("precipitation_mm")

        if chance is None and precipitation is None:
            return f"I do not have rain data for {place} {label.lower()}."

        pieces = []

        if chance is not None:
            pieces.append(f"a {int(round(chance))} percent chance of rain")

        if precipitation is not None:
            pieces.append(
                f"about {float(precipitation):.1f} millimetres expected"
            )

        return (
            f"{label} in {place} there is " + ", with ".join(pieces) + "."
        )

    # ------------------------------------------------------------------

    def _current_reply(self, command):

        report = self.service.report(command.get("location"), days=1)
        current = report.current

        place = report.location.label()

        if current.temperature is None:
            return f"I could not read the temperature for {place}."

        sentence = (
            f"In {place} it is {self._degrees(current.temperature)}"
        )

        if current.feels_like is not None:
            sentence += f", feels like {self._degrees(current.feels_like)}"

        if current.condition:
            sentence += f", with {current.condition}"

        sentence += "."

        details = []

        if current.humidity is not None:
            details.append(
                f"humidity {int(round(current.humidity))} percent"
            )

        if current.wind_speed is not None:
            details.append(
                f"wind {current.wind_speed:.0f} kilometres per hour"
            )

        if details:
            sentence += " " + ", ".join(details).capitalize() + "."

        updated = self._time_of(current.time)

        if updated:
            sentence += f" Updated at {updated} local time."

        return sentence

    def _rain_reply(self, command):

        report = self.service.report(command.get("location"), days=2)
        index = 1 if command.get("when") == "tomorrow" else 0

        if len(report.daily) <= index:
            raise WeatherError(
                "I do not have a forecast for that day."
            )

        day = report.daily[index]
        label = "Tomorrow" if index == 1 else "Today"
        place = report.location.label()

        chance = (
            None
            if day.rain_chance is None
            else int(round(day.rain_chance))
        )

        if chance is None and day.precipitation is None:
            return f"I do not have rain data for {place} {label.lower()}."

        pieces = []

        if chance is not None:
            pieces.append(f"a {chance} percent chance of rain")

        if day.precipitation is not None:
            pieces.append(
                f"about {day.precipitation:.1f} millimetres expected"
            )

        return (
            f"{label} in {place} there is " + ", with ".join(pieces) + "."
        )

    def _forecast_reply(self, command):

        days = command.get("days") or self.service.max_days
        report = self.service.report(command.get("location"), days=days)

        if not report.daily:
            raise WeatherError(
                "I could not get a forecast for that place."
            )

        today = self._today_of(report)
        lines = [f"Forecast for {report.location.label()}:"]

        for day in report.daily:
            lines.append(
                f"{self._date_label(day.day, today)}: "
                + self._day_summary(day)
                + "."
            )

        return "\n".join(lines)

    # ------------------------------------------------------------------

    @staticmethod
    def _degrees(value):
        number = int(round(value))
        unit = "degree" if abs(number) == 1 else "degrees"

        return f"{number} {unit} Celsius"

    @staticmethod
    def _time_of(iso_time):
        parts = str(iso_time or "").split("T")
        return parts[1][:5] if len(parts) == 2 else ""

    @staticmethod
    def _today_of(report):
        try:
            return date.fromisoformat(report.current.time[:10])
        except ValueError:
            return date.today()

    @staticmethod
    def _date_label(day, today):

        delta = (day - today).days

        if delta == 0:
            return f"Today, {day.day} {day.strftime('%B')}"

        if delta == 1:
            return f"Tomorrow, {day.day} {day.strftime('%B')}"

        return f"{day.strftime('%A')} {day.day} {day.strftime('%B')}"

    def _day_summary(self, day):

        parts = []

        if day.min_temperature is not None and day.max_temperature is not None:
            parts.append(
                f"{int(round(day.min_temperature))} to "
                f"{int(round(day.max_temperature))} degrees Celsius"
            )
        elif day.max_temperature is not None:
            parts.append(self._degrees(day.max_temperature))

        if day.condition:
            parts.append(day.condition)

        if day.rain_chance is not None:
            parts.append(
                f"{int(round(day.rain_chance))} percent chance of rain"
            )

        if not parts:
            return "no details available"

        return ", ".join(parts)

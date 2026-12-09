"""
Weather tools for the unified tool registry.

The tools reuse `WeatherService` and the Open-Meteo provider that already
exist in this project. They only add schemas, checked replies and the
structured data that the model sees.

No value is invented: a field that the provider did not return is left out,
and a missing temperature is an error, not a zero.
"""

import re
from datetime import date

from config.settings import Settings
from tools.errors import InvalidArguments, ToolFailed
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter
from weather.errors import LocationAmbiguous, WeatherError
from weather.service import WeatherService


PERMISSION = "weather"

TOOL_NAMES = ("get_current_weather", "get_weather_forecast")

UNITS = {
    "temperature": "celsius",
    "wind_speed": "kilometres per hour",
    "humidity": "percent",
    "rain_probability": "percent",
    "precipitation": "millimetres",
}

WEATHER_WORDS = frozenset((
    "weather", "temperature", "forecast", "rain", "raining", "rainy",
    "humidity", "wind", "windy", "snow", "snowing", "sunny", "cloudy",
    "hot", "cold", "warm", "climate", "storm", "thunderstorm", "fog",
    "umbrella",
))


def looks_like_weather_request(text):
    """True when the sentence is about weather."""

    words = set(re.findall(r"[a-z]+", str(text or "").lower()))

    return bool(words & WEATHER_WORDS)


def _checked(function):
    """Turn a weather error into a clear, safe tool error."""

    def wrapper(**arguments):
        try:
            return function(**arguments)
        except LocationAmbiguous as error:
            # The message asks the user which place is meant.
            raise InvalidArguments(str(error)) from error
        except WeatherError as error:
            raise ToolFailed(str(error)) from error

    wrapper.__name__ = getattr(function, "__name__", "tool")

    return wrapper


def degrees(value):
    number = int(round(value))
    unit = "degree" if abs(number) == 1 else "degrees"

    return f"{number} {unit} Celsius"


def local_time(iso_time):
    """'2026-12-09T14:30' -> '14:30'."""

    parts = str(iso_time or "").split("T")

    return parts[1][:5] if len(parts) == 2 else ""


def date_label(day, today=None):
    today = today or date.today()
    delta = (day - today).days

    if delta == 0:
        return f"Today, {day.day} {day.strftime('%B')}"

    if delta == 1:
        return f"Tomorrow, {day.day} {day.strftime('%B')}"

    return f"{day.strftime('%A')} {day.day} {day.strftime('%B')}"


def report_day(report):
    """The report date as a date, or today when it is not readable."""

    try:
        return date.fromisoformat(str(report.current.time)[:10])
    except ValueError:
        return date.today()


def build_weather_registry(
    registry=None,
    service=None,
    permission=PERMISSION,
):
    """Register the current-weather and forecast tools."""

    registry = registry if registry is not None else ToolRegistry()
    service = service if service is not None else WeatherService()

    max_days = max(1, int(Settings.WEATHER_FORECAST_DAYS))

    # ------------------------------------------------------------------

    def current_weather(location):
        report = service.report(location, days=1)
        current = report.current
        place = report.location.label()

        if current.temperature is None:
            raise WeatherError(
                f"I could not read the current temperature for {place}."
            )

        sentence = f"In {place} it is {degrees(current.temperature)}"

        if current.feels_like is not None:
            sentence += f", feels like {degrees(current.feels_like)}"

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
                "wind "
                f"{int(round(current.wind_speed))} kilometres per hour"
            )

        if details:
            sentence += " " + ", ".join(details).capitalize() + "."

        updated = local_time(current.time)

        if updated:
            sentence += f" Observed at {updated} local time."

        data = {
            "location": {
                "city": report.location.name,
                "admin": report.location.admin1,
                "country": report.location.country,
                "label": place,
                "latitude": report.location.latitude,
                "longitude": report.location.longitude,
            },
            "temperature_c": current.temperature,
            "apparent_temperature_c": current.feels_like,
            "condition": current.condition,
            "humidity_percent": current.humidity,
            "wind_speed_kmh": current.wind_speed,
            "observation_time": current.time,
            "timezone": report.timezone,
            "retrieved_at": report.retrieved_at.isoformat(timespec="seconds"),
            "units": UNITS,
            "source": "open-meteo",
        }

        return {"message": sentence, "data": data}

    def weather_forecast(location, days=None):
        count = int(days or max_days)
        report = service.report(location, days=count)
        place = report.location.label()

        if not report.daily:
            raise WeatherError(
                f"I could not get a forecast for {place}."
            )

        today = report_day(report)
        entries = []
        lines = [f"Forecast for {place}:"]

        for day in report.daily:
            label = date_label(day.day, today)
            parts = []

            if (
                day.min_temperature is not None
                and day.max_temperature is not None
            ):
                parts.append(
                    f"{int(round(day.min_temperature))} to "
                    f"{int(round(day.max_temperature))} degrees Celsius"
                )
            elif day.max_temperature is not None:
                parts.append(degrees(day.max_temperature))
            elif day.min_temperature is not None:
                parts.append(degrees(day.min_temperature))

            if day.condition:
                parts.append(day.condition)

            if day.rain_chance is not None:
                parts.append(
                    f"{int(round(day.rain_chance))} percent chance of rain"
                )

            summary = ", ".join(parts) if parts else "no details available"
            lines.append(f"{label}: {summary}.")

            entries.append({
                "date": day.day.isoformat(),
                "label": label,
                "condition": day.condition,
                "min_c": day.min_temperature,
                "max_c": day.max_temperature,
                "rain_probability_percent": day.rain_chance,
                "precipitation_mm": day.precipitation,
            })

        data = {
            "location": {
                "city": report.location.name,
                "admin": report.location.admin1,
                "country": report.location.country,
                "label": place,
                "latitude": report.location.latitude,
                "longitude": report.location.longitude,
            },
            "days": entries,
            "timezone": report.timezone,
            "retrieved_at": report.retrieved_at.isoformat(timespec="seconds"),
            "units": UNITS,
            "source": "open-meteo",
        }

        return {"message": "\n".join(lines), "data": data}

    # ------------------------------------------------------------------

    registry.register(Tool(
        name="get_current_weather",
        description="Read the current weather for a place: temperature, "
                    "feels-like temperature, condition, humidity, wind and "
                    "the observation time.",
        handler=_checked(current_weather),
        parameters=(
            Parameter(
                "location", "string",
                "The city or place name, for example Vadodara",
                min_length=1, max_length=80,
            ),
        ),
        permissions=(permission,),
        category="weather",
    ))

    registry.register(Tool(
        name="get_weather_forecast",
        description="Read the daily forecast for a place: minimum and "
                    "maximum temperature, condition and rain probability.",
        handler=_checked(weather_forecast),
        parameters=(
            Parameter(
                "location", "string",
                "The city or place name, for example Vadodara",
                min_length=1, max_length=80,
            ),
            Parameter(
                "days", "integer",
                f"How many days, 1 to {max_days}",
                required=False, default=3,
                minimum=1, maximum=max_days,
            ),
        ),
        permissions=(permission,),
        category="weather",
    ))

    return registry

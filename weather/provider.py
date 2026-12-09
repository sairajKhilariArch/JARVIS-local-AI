"""
Open-Meteo weather data.

Open-Meteo needs no API key and no account, and it returns structured JSON
(current conditions plus daily forecasts), so nothing has to be scraped.
Another provider can be added later by writing one WeatherProvider subclass.
"""

from dataclasses import dataclass, field
from datetime import date, datetime

import requests

from config.settings import Settings
from weather.errors import WeatherError


GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


# WMO weather interpretation codes used by Open-Meteo.
WMO_CONDITIONS = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "freezing fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "heavy drizzle",
    56: "light freezing drizzle",
    57: "heavy freezing drizzle",
    61: "light rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "light snow",
    73: "moderate snow",
    75: "heavy snow",
    77: "snow grains",
    80: "light rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "light snow showers",
    86: "heavy snow showers",
    95: "a thunderstorm",
    96: "a thunderstorm with hail",
    99: "a thunderstorm with heavy hail",
}


def condition_text(code):
    """A spoken description of a WMO code."""

    try:
        return WMO_CONDITIONS.get(int(code), "conditions I do not recognise")
    except (TypeError, ValueError):
        return "conditions I do not recognise"


@dataclass
class Location:
    name: str
    country: str = ""
    admin1: str = ""
    latitude: float = 0.0
    longitude: float = 0.0
    population: int = 0

    def label(self):
        """'London, England, United Kingdom'."""

        parts = [self.name]

        if self.admin1 and self.admin1.lower() != self.name.lower():
            parts.append(self.admin1)

        if self.country:
            parts.append(self.country)

        return ", ".join(parts)


@dataclass
class CurrentConditions:
    time: str = ""
    temperature: float | None = None
    feels_like: float | None = None
    humidity: float | None = None
    wind_speed: float | None = None
    precipitation: float | None = None
    condition: str = ""


@dataclass
class DailyForecast:
    day: date
    condition: str = ""
    min_temperature: float | None = None
    max_temperature: float | None = None
    rain_chance: float | None = None
    precipitation: float | None = None


@dataclass
class WeatherReport:
    location: Location
    timezone: str = ""
    current: CurrentConditions = field(default_factory=CurrentConditions)
    daily: list = field(default_factory=list)
    retrieved_at: datetime = field(default_factory=datetime.now)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _whole(value):
    number = _number(value)
    return None if number is None else int(round(number))


def parse_locations(payload):
    """Location objects from an Open-Meteo geocoding response."""

    if not isinstance(payload, dict):
        raise WeatherError("The weather service returned something unreadable.")

    locations = []

    for entry in payload.get("results") or []:

        if not isinstance(entry, dict):
            continue

        name = str(entry.get("name") or "").strip()

        if not name:
            continue

        locations.append(
            Location(
                name=name,
                country=str(entry.get("country") or ""),
                admin1=str(entry.get("admin1") or ""),
                latitude=_number(entry.get("latitude")) or 0.0,
                longitude=_number(entry.get("longitude")) or 0.0,
                population=_whole(entry.get("population")) or 0,
            )
        )

    return locations


def parse_forecast(payload, location):
    """A WeatherReport from an Open-Meteo forecast response."""

    if not isinstance(payload, dict) or "current" not in payload:
        raise WeatherError("The weather service returned something unreadable.")

    current = payload.get("current") or {}
    daily = payload.get("daily") or {}

    conditions = CurrentConditions(
        time=str(current.get("time") or ""),
        temperature=_number(current.get("temperature_2m")),
        feels_like=_number(current.get("apparent_temperature")),
        humidity=_number(current.get("relative_humidity_2m")),
        wind_speed=_number(current.get("wind_speed_10m")),
        precipitation=_number(current.get("precipitation")),
        condition=condition_text(current.get("weather_code")),
    )

    forecasts = []
    dates = daily.get("time") or []

    for index, day_text in enumerate(dates):

        try:
            day = date.fromisoformat(str(day_text))
        except ValueError:
            continue

        def pick(key):
            values = daily.get(key) or []
            return values[index] if index < len(values) else None

        forecasts.append(
            DailyForecast(
                day=day,
                condition=condition_text(pick("weather_code")),
                min_temperature=_number(pick("temperature_2m_min")),
                max_temperature=_number(pick("temperature_2m_max")),
                rain_chance=_number(pick("precipitation_probability_max")),
                precipitation=_number(pick("precipitation_sum")),
            )
        )

    return WeatherReport(
        location=location,
        timezone=str(payload.get("timezone") or ""),
        current=conditions,
        daily=forecasts,
    )


class WeatherProvider:
    """The interface every weather provider must provide."""

    name = "base"

    def find_locations(self, name):
        raise NotImplementedError

    def fetch(self, location, days=None):
        raise NotImplementedError


class OpenMeteoProvider(WeatherProvider):
    name = "open-meteo"

    def __init__(self, session=None, timeout=None):

        self.session = session if session is not None else requests.Session()
        self.timeout = (
            timeout if timeout is not None else Settings.WEATHER_TIMEOUT
        )

    # ------------------------------------------------------------------

    def _get_json(self, url, params):

        try:
            response = self.session.get(
                url,
                params=params,
                headers={"User-Agent": Settings.WEB_SEARCH_USER_AGENT},
                timeout=self.timeout,
            )
        except requests.Timeout as error:
            raise WeatherError(
                "The weather service took too long to answer."
            ) from error
        except requests.RequestException as error:
            raise WeatherError(
                "I could not reach the weather service. "
                "Please check your connection."
            ) from error

        if response.status_code == 429:
            raise WeatherError(
                "The weather service is rate limiting me. "
                "Please try again in a minute."
            )

        if response.status_code >= 400:
            raise WeatherError(
                "The weather service returned an error "
                f"({response.status_code})."
            )

        try:
            return response.json()
        except ValueError as error:
            raise WeatherError(
                "The weather service returned something unreadable."
            ) from error

    # ------------------------------------------------------------------

    def find_locations(self, name):

        payload = self._get_json(
            GEOCODING_URL,
            {
                "name": str(name or "").strip(),
                "count": 5,
                "language": "en",
                "format": "json",
            },
        )

        return parse_locations(payload)

    def fetch(self, location, days=None):

        days = int(days or Settings.WEATHER_FORECAST_DAYS)

        payload = self._get_json(
            FORECAST_URL,
            {
                "latitude": location.latitude,
                "longitude": location.longitude,
                "current": (
                    "temperature_2m,apparent_temperature,"
                    "relative_humidity_2m,wind_speed_10m,"
                    "weather_code,precipitation"
                ),
                "daily": (
                    "weather_code,temperature_2m_max,temperature_2m_min,"
                    "precipitation_probability_max,precipitation_sum"
                ),
                "timezone": "auto",
                "forecast_days": max(1, min(days, 5)),
            },
        )

        return parse_forecast(payload, location)


def create_provider(name=None):
    """The configured weather provider."""

    chosen = (
        name or getattr(Settings, "WEATHER_PROVIDER", "open-meteo") or ""
    ).strip().lower()

    if chosen in ("open-meteo", "openmeteo", "open_meteo"):
        return OpenMeteoProvider()

    raise WeatherError(f"I do not know the weather provider '{chosen}'.")

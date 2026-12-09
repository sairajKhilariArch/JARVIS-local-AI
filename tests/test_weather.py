"""
Weather tests.

All API responses are faked, so the tests never depend on the network or on
live weather data.
"""

import sys
import unittest
from datetime import date, datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS
from weather.commands import WeatherController, parse_weather_command
from weather.errors import LocationAmbiguous, WeatherError
from weather.provider import (
    CurrentConditions,
    DailyForecast,
    Location,
    OpenMeteoProvider,
    WeatherProvider,
    WeatherReport,
    condition_text,
    parse_forecast,
    parse_locations,
)
from weather.service import WeatherService


GEOCODING = {
    "results": [
        {
            "name": "London",
            "admin1": "England",
            "country": "United Kingdom",
            "latitude": 51.50853,
            "longitude": -0.12574,
            "population": 8961989,
        },
        {
            "name": "London",
            "admin1": "Ontario",
            "country": "Canada",
            "latitude": 42.98339,
            "longitude": -81.23304,
            "population": 422324,
        },
    ]
}

FORECAST = {
    "timezone": "Europe/London",
    "current": {
        "time": "2026-12-08T14:45",
        "temperature_2m": 9.3,
        "apparent_temperature": 6.5,
        "relative_humidity_2m": 73,
        "wind_speed_10m": 10.1,
        "weather_code": 3,
        "precipitation": 0.0,
    },
    "daily": {
        "time": ["2026-12-08", "2026-12-09", "2026-12-10"],
        "weather_code": [53, 51, 61],
        "temperature_2m_max": [10.4, 12.1, 13.0],
        "temperature_2m_min": [6.8, 10.4, 9.0],
        "precipitation_probability_max": [67, 24, 80],
        "precipitation_sum": [1.3, 0.3, 4.2],
    },
}


class FakeResponse:
    def __init__(self, payload=None, status_code=200, text=""):
        self.payload = payload
        self.status_code = status_code
        self.text = text

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload

        return self.payload


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))

        if self.error is not None:
            raise self.error

        return self.response


LONDON = Location(
    name="London",
    country="United Kingdom",
    admin1="England",
    latitude=51.50853,
    longitude=-0.12574,
    population=8961989,
)


def make_report():
    return WeatherReport(
        location=LONDON,
        timezone="Europe/London",
        current=CurrentConditions(
            time="2026-12-08T14:45",
            temperature=9.3,
            feels_like=6.5,
            humidity=73,
            wind_speed=10.1,
            precipitation=0.0,
            condition="overcast",
        ),
        daily=[
            DailyForecast(
                day=date(2026, 12, 8),
                condition="moderate drizzle",
                min_temperature=6.8,
                max_temperature=10.4,
                rain_chance=67,
                precipitation=1.3,
            ),
            DailyForecast(
                day=date(2026, 12, 9),
                condition="light drizzle",
                min_temperature=10.4,
                max_temperature=12.1,
                rain_chance=24,
                precipitation=0.3,
            ),
        ],
    )


class ParsingTests(unittest.TestCase):

    def test_location_parsing(self):
        locations = parse_locations(GEOCODING)

        self.assertEqual(len(locations), 2)
        self.assertEqual(
            locations[0].label(), "London, England, United Kingdom"
        )
        self.assertEqual(locations[0].latitude, 51.50853)
        self.assertEqual(locations[1].country, "Canada")

    def test_location_parsing_skips_unnamed_entries(self):
        locations = parse_locations(
            {"results": [{"country": "Nowhere"}, "junk"]}
        )

        self.assertEqual(locations, [])

    def test_forecast_parsing(self):
        report = parse_forecast(FORECAST, LONDON)

        self.assertEqual(report.timezone, "Europe/London")
        self.assertAlmostEqual(report.current.temperature, 9.3)
        self.assertEqual(report.current.condition, "overcast")
        self.assertEqual(report.current.humidity, 73)
        self.assertEqual(len(report.daily), 3)
        self.assertEqual(report.daily[0].day, date(2026, 12, 8))
        self.assertEqual(report.daily[0].condition, "moderate drizzle")
        self.assertEqual(report.daily[0].rain_chance, 67)

    def test_missing_fields_are_not_invented(self):
        report = parse_forecast(
            {"current": {"time": "2026-12-08T09:00"}, "daily": {}},
            LONDON,
        )

        self.assertIsNone(report.current.temperature)
        self.assertIsNone(report.current.humidity)
        self.assertIsNone(report.current.wind_speed)
        self.assertEqual(report.daily, [])

    def test_bad_payload(self):
        with self.assertRaises(WeatherError):
            parse_forecast({"error": True}, LONDON)

        with self.assertRaises(WeatherError):
            parse_locations("not a dict")

    def test_condition_text(self):
        self.assertEqual(condition_text(3), "overcast")
        self.assertEqual(condition_text(61), "light rain")
        self.assertIn("not recognise", condition_text(9999))
        self.assertIn("not recognise", condition_text(None))


class ProviderTests(unittest.TestCase):

    def test_geocoding_request(self):
        session = FakeSession(FakeResponse(GEOCODING))
        provider = OpenMeteoProvider(session=session)

        locations = provider.find_locations("London")

        self.assertEqual(len(locations), 2)
        self.assertIn("geocoding-api.open-meteo.com", session.calls[0][0])
        self.assertEqual(session.calls[0][1]["params"]["name"], "London")

    def test_forecast_request(self):
        session = FakeSession(FakeResponse(FORECAST))
        provider = OpenMeteoProvider(session=session)

        report = provider.fetch(LONDON, days=5)

        self.assertEqual(report.location, LONDON)
        self.assertEqual(session.calls[0][1]["params"]["forecast_days"], 5)
        self.assertEqual(
            session.calls[0][1]["params"]["latitude"], LONDON.latitude
        )

    def test_rate_limit(self):
        provider = OpenMeteoProvider(
            session=FakeSession(FakeResponse({}, 429))
        )

        with self.assertRaises(WeatherError) as raised:
            provider.find_locations("London")

        self.assertIn("rate limiting", str(raised.exception))

    def test_server_error(self):
        provider = OpenMeteoProvider(
            session=FakeSession(FakeResponse({}, 500))
        )

        with self.assertRaises(WeatherError) as raised:
            provider.find_locations("London")

        self.assertIn("500", str(raised.exception))

    def test_timeout(self):
        provider = OpenMeteoProvider(
            session=FakeSession(error=requests.Timeout())
        )

        with self.assertRaises(WeatherError) as raised:
            provider.find_locations("London")

        self.assertIn("took too long", str(raised.exception))

    def test_network_error(self):
        provider = OpenMeteoProvider(
            session=FakeSession(error=requests.ConnectionError())
        )

        with self.assertRaises(WeatherError) as raised:
            provider.find_locations("London")

        self.assertIn("could not reach", str(raised.exception))

    def test_invalid_json(self):
        provider = OpenMeteoProvider(
            session=FakeSession(FakeResponse(ValueError("bad json")))
        )

        with self.assertRaises(WeatherError) as raised:
            provider.find_locations("London")

        self.assertIn("unreadable", str(raised.exception))


class FakeProvider(WeatherProvider):
    def __init__(self, locations=None, report=None, error=None):
        self.locations = locations or []
        self.report_data = report or make_report()
        self.error = error
        self.queries = []
        self.days = []

    def find_locations(self, name):
        self.queries.append(name)

        if self.error is not None:
            raise self.error

        return list(self.locations)

    def fetch(self, location, days=None):
        self.days.append(days)
        return self.report_data


class ServiceTests(unittest.TestCase):

    def test_one_match(self):
        service = WeatherService(
            provider=FakeProvider(locations=[LONDON])
        )

        self.assertIs(service.locate("London"), LONDON)

    def test_clear_winner_is_chosen(self):
        other = Location("London", "Canada", "Ontario", population=422324)
        service = WeatherService(
            provider=FakeProvider(locations=[LONDON, other])
        )

        self.assertIs(service.locate("London"), LONDON)

    def test_ambiguity_asks_for_clarification(self):
        first = Location("Springfield", "United States", "Illinois",
                         population=114394)
        second = Location("Springfield", "United States", "Missouri",
                          population=169176)
        service = WeatherService(
            provider=FakeProvider(locations=[first, second])
        )

        with self.assertRaises(LocationAmbiguous) as raised:
            service.locate("Springfield")

        message = str(raised.exception)
        self.assertIn("several places", message)
        self.assertIn("Springfield", message)
        self.assertIn("Which one", message)

    def test_unknown_place(self):
        service = WeatherService(provider=FakeProvider(locations=[]))

        with self.assertRaises(WeatherError) as raised:
            service.locate("Atlantis")

        self.assertIn("could not find", str(raised.exception))

    def test_no_location_given(self):
        service = WeatherService(
            provider=FakeProvider(locations=[LONDON]),
            default_location="",
        )

        with self.assertRaises(WeatherError) as raised:
            service.locate()

        self.assertIn("Which city", str(raised.exception))

    def test_default_location_is_used(self):
        provider = FakeProvider(locations=[LONDON])
        service = WeatherService(
            provider=provider, default_location="London"
        )

        service.current()

        self.assertEqual(provider.queries, ["London"])

    def test_forecast_days_are_clamped(self):
        provider = FakeProvider(locations=[LONDON])
        service = WeatherService(provider=provider, max_days=5)

        service.report("London", days=10)

        self.assertEqual(provider.days, [5])


class ControllerTests(unittest.TestCase):

    def make_controller(self, report=None):
        return WeatherController(
            service=WeatherService(
                provider=FakeProvider(locations=[LONDON], report=report)
            )
        )

    def test_current_weather_reply(self):
        reply = self.make_controller().handle(
            "what's the weather in London"
        )

        self.assertIn("London, England, United Kingdom", reply)
        self.assertIn("9 degrees Celsius", reply)
        self.assertIn("feels like 6 degrees Celsius", reply)
        self.assertIn("overcast", reply)
        self.assertIn("Humidity 73 percent", reply)
        self.assertIn("wind 10 kilometres per hour", reply)
        self.assertIn("Updated at 14:45 local time", reply)

    def test_current_without_location_uses_the_default(self):
        controller = WeatherController(
            service=WeatherService(
                provider=FakeProvider(locations=[LONDON]),
                default_location="London",
            )
        )

        self.assertIn("London", controller.handle("what is the weather"))

    def test_current_without_any_location_asks(self):
        controller = self.make_controller()

        self.assertIn(
            "Which city", controller.handle("what is the weather")
        )

    def test_forecast_reply_includes_dates(self):
        reply = self.make_controller().handle(
            "forecast for London"
        )

        self.assertIn("Forecast for London, England, United Kingdom", reply)
        self.assertIn("Today, 8 December", reply)
        self.assertIn("Tomorrow, 9 December", reply)
        self.assertIn("7 to 10 degrees Celsius", reply)
        self.assertIn("67 percent chance of rain", reply)

    def test_forecast_number_of_days(self):
        self.make_controller()
        command = parse_weather_command("3 day forecast for London")

        self.assertEqual(command["action"], "forecast")
        self.assertEqual(command["days"], 3)

    def test_rain_today(self):
        reply = self.make_controller().handle("will it rain in London")

        self.assertIn("Today in London", reply)
        self.assertIn("67 percent chance of rain", reply)
        self.assertIn("1.3 millimetres", reply)

    def test_rain_tomorrow(self):
        reply = self.make_controller().handle(
            "will it rain tomorrow in London"
        )

        self.assertIn("Tomorrow in London", reply)
        self.assertIn("24 percent chance of rain", reply)

    def test_missing_rain_data(self):
        report = make_report()
        report.daily[0].rain_chance = None
        report.daily[0].precipitation = None

        reply = self.make_controller(report=report).handle(
            "will it rain in London"
        )

        self.assertIn("do not have rain data", reply)

    def test_temperature_unavailable(self):
        report = make_report()
        report.current.temperature = None

        reply = self.make_controller(report=report).handle(
            "what's the weather in London"
        )

        self.assertIn("could not read the temperature", reply)

    def test_unknown_place_message(self):
        controller = WeatherController(
            service=WeatherService(provider=FakeProvider(locations=[]))
        )

        reply = controller.handle("weather in Atlantis")

        self.assertIn("could not find the place 'Atlantis'", reply)

    def test_ambiguous_place_asks(self):
        first = Location("Springfield", "United States", "Illinois",
                         population=1000)
        second = Location("Springfield", "United States", "Missouri",
                          population=900)
        controller = WeatherController(
            service=WeatherService(
                provider=FakeProvider(locations=[first, second])
            )
        )

        reply = controller.handle("weather in Springfield")

        self.assertIn("several places", reply)
        self.assertIn("Which one", reply)

    def test_network_error_message(self):
        controller = WeatherController(
            service=WeatherService(
                provider=FakeProvider(error=WeatherError("No connection."))
            )
        )

        self.assertEqual(
            controller.handle("weather in London"), "No connection."
        )

    def test_other_sentences_are_not_weather(self):
        controller = self.make_controller()

        for text in (
            "What is Python?",
            "Find my PDF files.",
            "Search the web for weather",
            "Close chrome.",
            "What's the news?",
        ):
            self.assertIsNone(parse_weather_command(text), text)


class AssistantTests(unittest.TestCase):

    def test_weather_commands_skip_the_llm_but_keep_the_history(self):
        jarvis = JARVIS(
            weather=self.make_controller(),
        )
        from unittest.mock import MagicMock

        jarvis.llm = MagicMock()

        reply = jarvis.ask("what's the weather in London")

        self.assertIn("9 degrees Celsius", reply)
        jarvis.llm.generate.assert_not_called()
        # The turn is kept, so "Maharashtra" can continue the question.
        self.assertEqual(len(jarvis.conversation), 3)
        self.assertEqual(
            jarvis.conversation[1]["role"], "user"
        )

    def test_normal_questions_still_reach_the_llm(self):
        from unittest.mock import MagicMock

        jarvis = JARVIS(weather=self.make_controller())
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "The answer."

        self.assertEqual(jarvis.ask("What is Python?"), "The answer.")
        jarvis.llm.generate.assert_called_once()

    def make_controller(self):
        return WeatherController(
            service=WeatherService(
                provider=FakeProvider(locations=[LONDON])
            )
        )


class SettingsTests(unittest.TestCase):

    def test_weather_settings_exist(self):
        from config.settings import Settings

        self.assertIsInstance(Settings.WEATHER_ENABLED, bool)
        self.assertGreater(Settings.WEATHER_FORECAST_DAYS, 0)
        self.assertGreater(Settings.WEATHER_TIMEOUT, 0)
        self.assertGreater(Settings.WEATHER_AMBIGUITY_RATIO, 1)


if __name__ == "__main__":
    unittest.main()

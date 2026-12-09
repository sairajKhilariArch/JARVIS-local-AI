"""
Weather tool tests.

No test uses the internet: the provider and the HTTP session are faked. The
model is faked too, so no LM Studio request is made.
"""

import json
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import requests

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.voice_assistant as voice_assistant
from app.assistant import JARVIS, tools_gate
from app.text_chat import TextChat
from config.settings import Settings
from tools.audit import ToolAuditLog
from tools.executor import ToolExecutor
from tools.permissions import PermissionPolicy
from tools.pipeline import ToolPipeline
from tools.registry import ToolRegistry
from tools.selection import ToolRequest
from weather.commands import WeatherController
from weather.errors import WeatherError
from weather.provider import (
    CurrentConditions,
    DailyForecast,
    Location,
    OpenMeteoProvider,
    WeatherProvider,
    WeatherReport,
)
from weather.service import WeatherService
from weather.toolset import TOOL_NAMES, build_weather_registry


VADODARA = Location(
    name="Vadodara",
    country="India",
    admin1="Gujarat",
    latitude=22.3,
    longitude=73.2,
    population=1_800_000,
)

LONDON_UK = Location(
    name="London", country="United Kingdom", admin1="England",
    latitude=51.5, longitude=-0.1, population=8_900_000,
)

LONDON_CANADA = Location(
    name="London", country="Canada", admin1="Ontario",
    latitude=42.9, longitude=-81.2, population=380_000,
)

TWO_SMALL = (
    Location("Springfield", "United States", "Illinois", 39.8, -89.6, 110_000),
    Location("Springfield", "United States", "Missouri", 37.2, -93.3, 160_000),
)


def make_report(location=None, days=3, temperature=31.4):
    location = location or VADODARA

    daily = []

    for index in range(days):
        daily.append(
            DailyForecast(
                day=date(2026, 12, 9 + index),
                condition="clear sky",
                min_temperature=18.0 + index,
                max_temperature=31.0 + index,
                rain_chance=10.0 * index,
                precipitation=0.4 * index,
            )
        )

    return WeatherReport(
        location=location,
        timezone="Asia/Kolkata",
        current=CurrentConditions(
            time="2026-12-09T14:30",
            temperature=temperature,
            feels_like=33.8,
            humidity=40.0,
            wind_speed=12.3,
            precipitation=0.0,
            condition="clear sky",
        ),
        daily=daily,
    )


class FakeProvider(WeatherProvider):
    name = "fake"

    def __init__(
        self,
        locations=None,
        report=None,
        find_error=None,
        fetch_error=None,
    ):
        self.locations = (
            list(locations) if locations is not None else [VADODARA]
        )
        self.report = report
        self.find_error = find_error
        self.fetch_error = fetch_error
        self.find_calls = []
        self.fetch_calls = []

    def find_locations(self, name):
        self.find_calls.append(name)

        if self.find_error is not None:
            raise self.find_error

        return list(self.locations)

    def fetch(self, location, days=None):
        self.fetch_calls.append((location.name, days))

        if self.fetch_error is not None:
            raise self.fetch_error

        if self.report is not None:
            return self.report

        return make_report(location=location, days=days or 3)


class FakeResponse:
    def __init__(self, status=200, payload=None, bad_json=False):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("not json")

        return self._payload


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.requests = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.requests.append(
            {"url": url, "params": dict(params or {}), "timeout": timeout}
        )

        if self.error is not None:
            raise self.error

        return self.response


class FakeLLM:
    def __init__(self, reply="It is 31 degrees Celsius in Vadodara."):
        self.reply = reply
        self.calls = []
        self.chat_calls = []

    def generate(self, messages, temperature=None):
        self.calls.append([dict(message) for message in messages])

        return self.reply

    def chat(self, messages, temperature=None, tools=None):
        self.chat_calls.append(
            {"messages": [dict(m) for m in messages], "tools": tools}
        )

        if len(self.chat_calls) > 1:
            # After the tool result, the model asks for nothing more.
            return {"role": "assistant", "content": "No more tools."}

        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "type": "function",
                "function": {
                    "name": "get_current_weather",
                    "arguments": json.dumps({"location": "Vadodara"}),
                },
            }],
        }


def make_tools(
    locations=None,
    report=None,
    find_error=None,
    fetch_error=None,
    granted=("weather",),
):
    provider = FakeProvider(
        locations=locations,
        report=report,
        find_error=find_error,
        fetch_error=fetch_error,
    )
    service = WeatherService(provider=provider, max_days=5)

    registry = build_weather_registry(ToolRegistry(), service=service)
    audit = ToolAuditLog(limit=50)
    executor = ToolExecutor(
        registry,
        policy=PermissionPolicy(granted=frozenset(granted)),
        audit=audit,
    )

    return {
        "provider": provider,
        "service": service,
        "registry": registry,
        "audit": audit,
        "executor": executor,
    }


class RegistrationTests(unittest.TestCase):

    def test_tools_registered(self):
        tools = make_tools()

        self.assertEqual(set(tools["registry"].names()), set(TOOL_NAMES))
        self.assertEqual(len(tools["registry"]), 2)
        self.assertEqual(tools["registry"].categories(), ("weather",))

    def test_permissions(self):
        tools = make_tools()

        for tool in tools["registry"].tools():
            self.assertEqual(tool.permissions, ("weather",))

    def test_current_schema(self):
        schema = make_tools()["registry"].get("get_current_weather").schema()

        self.assertEqual(schema["required"], ["location"])
        self.assertEqual(schema["properties"]["location"]["type"], "string")

    def test_forecast_schema(self):
        schema = make_tools()["registry"].get("get_weather_forecast").schema()

        self.assertEqual(schema["required"], ["location"])
        self.assertEqual(schema["properties"]["days"]["minimum"], 1)
        self.assertEqual(schema["properties"]["days"]["maximum"], 5)
        self.assertEqual(schema["properties"]["days"]["default"], 3)


class CurrentWeatherTests(unittest.TestCase):

    def setUp(self):
        self.tools = make_tools()

    def test_current_weather(self):
        result = self.tools["executor"].execute(
            "get_current_weather", {"location": "Vadodara"}
        )

        self.assertTrue(result.ok)
        self.assertIn("In Vadodara, Gujarat, India", result.message)
        self.assertIn("31 degrees Celsius", result.message)
        self.assertIn("feels like 34 degrees Celsius", result.message)
        self.assertIn("clear sky", result.message)
        self.assertIn("40 percent", result.message)
        self.assertIn("12 kilometres per hour", result.message)
        self.assertIn("Observed at 14:30 local time", result.message)

    def test_structured_data(self):
        result = self.tools["executor"].execute(
            "get_current_weather", {"location": "Vadodara"}
        )

        data = result.data

        self.assertEqual(data["location"]["city"], "Vadodara")
        self.assertEqual(data["location"]["country"], "India")
        self.assertEqual(data["temperature_c"], 31.4)
        self.assertEqual(data["apparent_temperature_c"], 33.8)
        self.assertEqual(data["humidity_percent"], 40.0)
        self.assertEqual(data["wind_speed_kmh"], 12.3)
        self.assertEqual(data["condition"], "clear sky")
        self.assertEqual(data["observation_time"], "2026-12-09T14:30")
        self.assertEqual(data["timezone"], "Asia/Kolkata")
        self.assertEqual(data["units"]["temperature"], "celsius")
        self.assertEqual(data["source"], "open-meteo")
        self.assertTrue(data["retrieved_at"])

    def test_missing_temperature_is_not_invented(self):
        tools = make_tools(report=make_report(temperature=None))

        result = tools["executor"].execute(
            "get_current_weather", {"location": "Vadodara"}
        )

        self.assertFalse(result.ok)
        self.assertIn("could not read the current temperature", result.message)
        self.assertNotIn("0 degrees", result.message)

    def test_empty_location(self):
        result = self.tools["executor"].execute(
            "get_current_weather", {"location": "   "}
        )

        self.assertFalse(result.ok)
        self.assertEqual(result.code, "invalid_arguments")
        self.assertEqual(self.tools["provider"].find_calls, [])

    def test_location_required(self):
        result = self.tools["executor"].execute("get_current_weather", {})

        self.assertEqual(result.code, "invalid_arguments")


class ForecastTests(unittest.TestCase):

    def setUp(self):
        self.tools = make_tools()

    def test_forecast(self):
        result = self.tools["executor"].execute(
            "get_weather_forecast",
            {"location": "Vadodara", "days": 3},
        )

        self.assertTrue(result.ok)
        self.assertIn("Forecast for Vadodara, Gujarat, India:", result.message)
        self.assertIn("Today, 9 December", result.message)
        self.assertIn("18 to 31 degrees Celsius", result.message)
        self.assertIn("20 percent chance of rain", result.message)
        self.assertEqual(len(result.data["days"]), 3)

    def test_forecast_data(self):
        result = self.tools["executor"].execute(
            "get_weather_forecast",
            {"location": "Vadodara", "days": 2},
        )

        first = result.data["days"][0]

        self.assertEqual(first["date"], "2026-12-09")
        self.assertEqual(first["min_c"], 18.0)
        self.assertEqual(first["max_c"], 31.0)
        self.assertEqual(first["rain_probability_percent"], 0.0)
        self.assertEqual(first["condition"], "clear sky")
        self.assertEqual(result.data["units"]["rain_probability"], "percent")

    def test_default_days(self):
        result = self.tools["executor"].execute(
            "get_weather_forecast", {"location": "Vadodara"}
        )

        self.assertEqual(len(result.data["days"]), 3)
        self.assertEqual(self.tools["provider"].fetch_calls[-1][1], 3)

    def test_provider_is_asked_for_the_asked_days(self):
        self.tools["executor"].execute(
            "get_weather_forecast",
            {"location": "Vadodara", "days": 5},
        )

        self.assertEqual(self.tools["provider"].fetch_calls[-1][1], 5)

    def test_invalid_days(self):
        for days in (0, 6, 100, "abc", True):
            result = self.tools["executor"].execute(
                "get_weather_forecast",
                {"location": "Vadodara", "days": days},
            )

            self.assertEqual(result.code, "invalid_arguments", repr(days))

        self.assertEqual(self.tools["provider"].fetch_calls, [])


class LocationTests(unittest.TestCase):

    def test_ambiguous_place_asks_the_user(self):
        tools = make_tools(locations=TWO_SMALL)

        result = tools["executor"].execute(
            "get_current_weather", {"location": "Springfield"}
        )

        self.assertFalse(result.ok)
        self.assertIn("several places", result.message)
        self.assertIn("Which one did you mean?", result.message)
        self.assertEqual(tools["provider"].fetch_calls, [])

    def test_large_city_wins(self):
        tools = make_tools(locations=[LONDON_UK, LONDON_CANADA])

        result = tools["executor"].execute(
            "get_current_weather", {"location": "London"}
        )

        self.assertTrue(result.ok)
        self.assertIn("London, England, United Kingdom", result.message)

    def test_unknown_place(self):
        tools = make_tools(locations=[])

        result = tools["executor"].execute(
            "get_current_weather", {"location": "Nowhereville"}
        )

        self.assertFalse(result.ok)
        self.assertIn("could not find the place 'Nowhereville'", result.message)
        self.assertEqual(tools["provider"].fetch_calls, [])


class ProviderFailureTests(unittest.TestCase):

    def test_timeout(self):
        session = FakeSession(error=requests.Timeout("slow"))
        provider = OpenMeteoProvider(session=session, timeout=5)
        service = WeatherService(provider=provider)
        registry = build_weather_registry(ToolRegistry(), service=service)
        executor = ToolExecutor(
            registry, policy=PermissionPolicy(granted=frozenset({"weather"}))
        )

        result = executor.execute(
            "get_current_weather", {"location": "Vadodara"}
        )

        self.assertFalse(result.ok)
        self.assertIn("took too long", result.message)

    def test_network_error(self):
        session = FakeSession(
            error=requests.ConnectionError("no network")
        )
        provider = OpenMeteoProvider(session=session)
        service = WeatherService(provider=provider)
        registry = build_weather_registry(ToolRegistry(), service=service)
        executor = ToolExecutor(
            registry, policy=PermissionPolicy(granted=frozenset({"weather"}))
        )

        result = executor.execute(
            "get_current_weather", {"location": "Vadodara"}
        )

        self.assertFalse(result.ok)
        self.assertIn("check your connection", result.message)

    def test_invalid_response(self):
        session = FakeSession(response=FakeResponse(payload={}, bad_json=True))
        provider = OpenMeteoProvider(session=session)
        service = WeatherService(provider=provider)
        registry = build_weather_registry(ToolRegistry(), service=service)
        executor = ToolExecutor(
            registry, policy=PermissionPolicy(granted=frozenset({"weather"}))
        )

        result = executor.execute(
            "get_current_weather", {"location": "Vadodara"}
        )

        self.assertFalse(result.ok)
        self.assertIn("unreadable", result.message)

    def test_server_error(self):
        session = FakeSession(response=FakeResponse(status=500))
        provider = OpenMeteoProvider(session=session)
        service = WeatherService(provider=provider)
        registry = build_weather_registry(ToolRegistry(), service=service)
        executor = ToolExecutor(
            registry, policy=PermissionPolicy(granted=frozenset({"weather"}))
        )

        result = executor.execute(
            "get_weather_forecast", {"location": "Vadodara"}
        )

        self.assertFalse(result.ok)
        self.assertIn("500", result.message)

    def test_provider_timeout_is_used(self):
        session = FakeSession(response=FakeResponse(payload={"results": []}))
        provider = OpenMeteoProvider(session=session, timeout=7)

        with patch.object(Settings, "WEATHER_TIMEOUT", 99):
            provider.find_locations("London")

        self.assertEqual(session.requests[0]["timeout"], 7)

    def test_geocoding_request_shape(self):
        session = FakeSession(
            response=FakeResponse(payload={"results": []})
        )
        provider = OpenMeteoProvider(session=session)
        provider.find_locations("Vadodara")

        request = session.requests[0]

        self.assertIn("geocoding-api.open-meteo.com", request["url"])
        self.assertEqual(request["params"]["name"], "Vadodara")
        self.assertEqual(request["params"]["count"], 5)

    def test_permission_denied(self):
        tools = make_tools(granted=("read_only",))

        result = tools["executor"].execute(
            "get_current_weather", {"location": "Vadodara"}
        )

        self.assertEqual(result.code, "permission_denied")
        self.assertEqual(tools["provider"].find_calls, [])


class AssistantWeatherTests(unittest.TestCase):

    def make_jarvis(self, tools, llm=None, weather=True):
        llm = llm if llm is not None else FakeLLM()
        pipeline = ToolPipeline(
            llm=llm,
            registry=tools["registry"],
            executor=tools["executor"],
            audit=tools["audit"],
            gate=tools_gate,
        )

        controller = (
            WeatherController(
                service=tools["service"], executor=tools["executor"]
            )
            if weather
            else None
        )

        with patch.object(Settings, "TASK_EXECUTION_ENABLED", False):
            jarvis = JARVIS(
                files=None,
                clipboard=None,
                windows=None,
                system=None,
                web=None,
                weather=controller,
                news=None,
                monitoring=None,
                tasks=None,
                launch=None,
                projects=None,
                code=None,
                modifications=None,
                workflows=None,
                history=None,
                control=None,
                tools=pipeline,
            )
        jarvis.llm = llm

        return jarvis, pipeline, llm

    def test_text_question_uses_the_tool(self):
        tools = make_tools()
        jarvis, pipeline, llm = self.make_jarvis(tools)

        reply = jarvis.ask("what's the temperature in Vadodara?")

        self.assertIn("In Vadodara, Gujarat, India", reply)
        self.assertIn("31 degrees Celsius", reply)
        self.assertEqual(tools["audit"].last().tool, "get_current_weather")
        self.assertEqual(llm.calls, [])

    def test_typed_question(self):
        tools = make_tools()
        jarvis, pipeline, llm = self.make_jarvis(tools)
        chat = TextChat(assistant=jarvis)

        reply = chat.send("what is the weather in Vadodara")

        self.assertIn("Vadodara", reply)
        self.assertEqual(tools["audit"].last().tool, "get_current_weather")

    def test_forecast_question(self):
        tools = make_tools()
        jarvis, pipeline, llm = self.make_jarvis(tools)

        reply = jarvis.ask("what is the 3 day forecast for Vadodara")

        self.assertIn("Forecast for Vadodara", reply)
        self.assertEqual(tools["audit"].last().tool, "get_weather_forecast")

    def test_rain_question(self):
        tools = make_tools()
        jarvis, pipeline, llm = self.make_jarvis(tools)

        reply = jarvis.ask("will it rain tomorrow in Vadodara?")

        self.assertIn("Tomorrow in Vadodara", reply)
        self.assertIn("chance of rain", reply)

    def test_ambiguous_place_reply(self):
        tools = make_tools(locations=TWO_SMALL)
        jarvis, pipeline, llm = self.make_jarvis(tools)

        reply = jarvis.ask("what is the weather in Springfield")

        self.assertIn("Which one did you mean?", reply)
        self.assertEqual(tools["provider"].fetch_calls, [])

    def test_network_failure_reply(self):
        tools = make_tools(
            find_error=WeatherError(
                "I could not reach the weather service. Please check your "
                "connection."
            )
        )
        jarvis, pipeline, llm = self.make_jarvis(tools)

        reply = jarvis.ask("what is the weather in Vadodara")

        self.assertIn("check your connection", reply)

    def test_loose_phrase_uses_the_model_choice(self):
        tools = make_tools()
        llm = FakeLLM("It is 31 degrees and clear in Vadodara.")
        # The control controller is not part of this assistant, so the tool
        # pipeline handles a phrase without a matching rule.
        jarvis, pipeline, llm = self.make_jarvis(tools, llm=llm)

        reply = jarvis.ask("tell me how hot it is in Vadodara")

        self.assertEqual(reply, "It is 31 degrees and clear in Vadodara.")
        # One call asks for the tool, the next one confirms it needs no more.
        self.assertEqual(len(llm.chat_calls), 2)
        self.assertEqual(tools["audit"].last().tool, "get_current_weather")

    def test_weather_words_gate_the_pipeline(self):
        tools = make_tools()
        jarvis, pipeline, llm = self.make_jarvis(tools)

        jarvis.ask("What is a good name for a project?")

        self.assertEqual(llm.chat_calls, [])
        self.assertEqual(llm.calls[0][-1]["content"], "What is a good name for a project?")

    def test_voice_module_is_unchanged(self):
        self.assertIs(voice_assistant.JARVIS, JARVIS)

    def test_weather_tools_are_in_the_default_assistant(self):
        jarvis = JARVIS()

        self.assertIn("get_current_weather", jarvis.tool_system.registry.names())
        self.assertIn("get_weather_forecast", jarvis.tool_system.registry.names())

    def test_weather_tools_are_off_when_weather_is_off(self):
        with patch.object(Settings, "WEATHER_ENABLED", False):
            jarvis = JARVIS()

        names = jarvis.tool_system.registry.names()

        self.assertNotIn("get_current_weather", names)
        self.assertNotIn("get_weather_forecast", names)
        self.assertIsNone(jarvis.weather)


if __name__ == "__main__":
    unittest.main()

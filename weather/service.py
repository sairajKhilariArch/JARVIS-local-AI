"""
Finding a place and fetching its weather.

Ambiguous names are never guessed: when several places share a name and no
one of them clearly wins, JARVIS asks which one the user means.
"""

from config.settings import Settings
from weather.errors import LocationAmbiguous, WeatherError
from weather.provider import create_provider


class WeatherService:

    def __init__(
        self,
        provider=None,
        default_location=None,
        max_days=None,
        ambiguity_ratio=None,
    ):

        self.provider = (
            provider if provider is not None else create_provider()
        )
        self.default_location = (
            default_location
            if default_location is not None
            else getattr(Settings, "WEATHER_DEFAULT_LOCATION", "")
        )
        self.max_days = (
            max_days
            if max_days is not None
            else Settings.WEATHER_FORECAST_DAYS
        )
        self.ambiguity_ratio = (
            ambiguity_ratio
            if ambiguity_ratio is not None
            else Settings.WEATHER_AMBIGUITY_RATIO
        )

    # ------------------------------------------------------------------

    def locate(self, name=None):
        """A single Location, or LocationAmbiguous/WeatherError."""

        query = str(name or self.default_location or "").strip()

        if not query:
            raise WeatherError(
                "Which city should I check the weather for?"
            )

        locations = self.provider.find_locations(query)

        if not locations:
            raise WeatherError(f"I could not find the place '{query}'.")

        if len(locations) == 1:
            return locations[0]

        best = locations[0]
        runner_up = locations[1]

        # A much larger city clearly wins; anything close is ambiguous.
        if best.population > 0 and best.population >= (
            self.ambiguity_ratio * max(runner_up.population, 1)
        ):
            return best

        raise LocationAmbiguous(query, locations)

    # ------------------------------------------------------------------

    def current(self, name=None):
        """Today's conditions for a place name (or the default place)."""

        return self.report(name, days=1)

    def report(self, name=None, days=None):
        """A WeatherReport with up to `days` daily forecasts."""

        location = self.locate(name)
        count = days if days is not None else self.max_days
        count = max(1, min(int(count), max(1, int(self.max_days))))

        return self.provider.fetch(location, days=count)

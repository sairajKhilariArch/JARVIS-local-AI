"""Errors that carry a message JARVIS can simply say out loud."""


class WeatherError(Exception):
    """Weather could not be retrieved, or a place could not be found."""


class LocationAmbiguous(WeatherError):
    """Several places match, so JARVIS must ask which one is meant."""

    def __init__(self, query, candidates):
        self.query = query
        self.candidates = list(candidates)

        labels = ", ".join(
            location.label() for location in self.candidates[:3]
        )

        super().__init__(
            f"I found several places called '{query}': {labels}. "
            "Which one did you mean?"
        )

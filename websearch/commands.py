"""
Natural-language web search commands.

Parsing and replies only. Searching and summarising happen in
websearch.service, and nothing here executes anything found on a webpage.
"""


import re

from websearch.errors import WebSearchError
from websearch.service import WebSearchService


SEARCH_COMMANDS = (
    re.compile(
        r"^(?:search|look)\s+(?:the\s+|on\s+the\s+)?(?:web|internet|online)\s+"
        r"(?:for|about)\s+(?P<query>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:search|look)\s+(?:for\s+)?(?P<query>.+?)\s+(?:on|in)\s+the\s+"
        r"(?:web|internet)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:google|web\s*search)\s+(?P<query>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^look\s+up\s+(?P<query>.+?)\s+online\s*[.!?]*$", re.IGNORECASE
    ),
    re.compile(
        r"^(?:search|look)\s+(?P<query>.+?)\s+online\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^what(?:'s|\s+is)\s+the\s+latest\s+(?:on|about)\s+"
        r"(?P<query>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)


def clean_query(text):

    cleaned = str(text or "").strip().strip(" .!?\"'")
    cleaned = re.sub(
        r"^(?:the\s+|about\s+|for\s+)", "", cleaned, flags=re.IGNORECASE
    )

    return cleaned.strip(" .!?\"'")


def parse_web_command(text):
    """A web search request, or None for every other sentence."""

    message = str(text or "").strip()

    if not message:
        return None

    for pattern in SEARCH_COMMANDS:
        match = pattern.match(message)

        if match is not None:
            query = clean_query(match.group("query"))

            if query:
                return {"action": "search", "query": query}

            return None

    return None


class WebController:

    def __init__(self, service=None):

        self.service = (
            service if service is not None else WebSearchService()
        )

    def handle(self, text):
        """Reply to a web search request, or None."""

        message = str(text or "").strip()

        if not message:
            return None

        command = parse_web_command(message)

        if command is None:
            return None

        try:
            result = self.service.answer(command["query"])
        except WebSearchError as error:
            return str(error)

        return self._format(result)

    @staticmethod
    def _format(result):
        """The answer, followed by the real source URLs."""

        lines = [result["answer"], "", "Sources:"]

        for number, source in enumerate(result["sources"][:4], start=1):
            lines.append(f"{number}. {source.title} - {source.url}")

        return "\n".join(lines)

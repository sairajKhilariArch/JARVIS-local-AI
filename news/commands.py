"""
Natural-language news and briefing commands.

Parsing and replies only; the retrieval and summary live in news.service.
"""

import re

from news.errors import NewsError
from news.provider import format_date
from news.service import NewsService


BRIEFING_COMMANDS = (
    re.compile(
        r"^(?:(?:give|read|tell)\s+me\s+|what(?:'s| is)\s+)?(?:my\s+|the\s+)?"
        r"(?:daily\s+|morning\s+|evening\s+)?briefing\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:give|read|tell)\s+me\s+(?:the\s+)?(?:news|headlines)"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

CATEGORY_NEWS = re.compile(
    r"^(?:(?:give|read|tell|show)\s+me\s+|what(?:'s| is)\s+)?"
    r"(?:the\s+|some\s+|any\s+)?"
    r"(?P<category>technology|tech|artificial\s+intelligence|a\.?i\.?|"
    r"science|business|world|india|international|top|headlines|main)"
    r"\s+(?:news|headlines)\s*[.!?]*$",
    re.IGNORECASE,
)

TOPIC_NEWS = (
    re.compile(
        r"^(?:what(?:'s| is)\s+)?(?:the\s+)?latest\s+(?:news\s+)?"
        r"(?:about|on)\s+(?P<topic>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:any\s+)?news\s+(?:about|on|for)\s+(?P<topic>.+?)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

GENERAL_NEWS = re.compile(
    r"^(?:what(?:'s| is)\s+)?"
    r"(?:(?:give|read|tell|show)\s+me\s+)?(?:the\s+|some\s+|any\s+)?"
    r"(?:latest\s+|today'?s\s+|current\s+)?(?:news|headlines)"
    r"(?:\s+(?:today|now))?\s*[.!?]*$",
    re.IGNORECASE,
)


def clean_topic(text):

    return str(text or "").strip().strip(" .!?\"'")


def parse_news_command(text):
    """A news request, or None for every other sentence."""

    message = str(text or "").strip()

    if not message:
        return None

    for pattern in BRIEFING_COMMANDS:
        if pattern.match(message):
            return {"action": "briefing"}

    match = CATEGORY_NEWS.match(message)

    if match is not None:
        return {
            "action": "briefing",
            "category": clean_topic(match.group("category")),
        }

    for pattern in TOPIC_NEWS:
        match = pattern.match(message)

        if match is not None:
            topic = clean_topic(match.group("topic"))

            if topic:
                return {"action": "briefing", "topic": topic}

            return None

    if GENERAL_NEWS.match(message):
        return {"action": "briefing"}

    return None


class NewsController:

    def __init__(self, service=None):

        self.service = (
            service if service is not None else NewsService()
        )

    def handle(self, text):
        """Reply to a news request, or None for every other sentence."""

        message = str(text or "").strip()

        if not message:
            return None

        command = parse_news_command(message)

        if command is None:
            return None

        try:
            result = self.service.briefing(
                category=command.get("category"),
                topic=command.get("topic"),
            )
        except NewsError as error:
            return str(error)

        return self._format(result)

    @staticmethod
    def _format(result):
        """Briefing, then the real headlines with dates, publishers, URLs."""

        lines = [result["briefing"], "", "Headlines:"]

        for number, article in enumerate(result["articles"][:5], start=1):

            details = ", ".join(
                part
                for part in (
                    article.publisher,
                    format_date(article.published) or "date unknown",
                )
                if part
            )

            lines.append(f"{number}. {article.title} ({details})")
            lines.append(f"   {article.url}")

        return "\n".join(lines)

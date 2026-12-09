"""News and daily briefings for JARVIS, from public RSS feeds."""

from news.commands import NewsController
from news.errors import NewsError
from news.service import NewsService

__all__ = ["NewsController", "NewsError", "NewsService"]

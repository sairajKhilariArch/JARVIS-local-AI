"""Web search for JARVIS: search, read pages, and summarise with LM Studio."""

from websearch.commands import WebController
from websearch.errors import WebSearchError
from websearch.service import WebSearchService

__all__ = ["WebController", "WebSearchError", "WebSearchService"]

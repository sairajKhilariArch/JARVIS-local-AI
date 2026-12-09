"""
Search providers.

DuckDuckGo is the default because its HTML endpoint needs no API key and no
paid subscription. Another provider can be added later by writing one
SearchProvider subclass and returning it from create_provider().
"""

import os
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

import requests

from config.settings import Settings
from websearch.errors import WebSearchError


@dataclass
class SearchResult:
    """One search result: exactly what the user will see as a source."""

    title: str
    url: str
    snippet: str = ""
    published: str = ""


SNIPPET_CHARS = 300


def _text(value, limit=None):
    """Clean text from a provider, trimmed to `limit`."""

    text = " ".join(str(value or "").split())

    if limit is not None:
        return text[:limit].strip()

    return text


def _result(title, url, snippet, published=""):
    """A safe SearchResult, or None for a bad entry."""

    link = _text(url)

    if not is_safe_url(link):
        return None

    return SearchResult(
        title=_text(title, 300) or link,
        url=link,
        snippet=_text(snippet, SNIPPET_CHARS),
        published=_text(published, 40),
    )


def _status_error(response):
    """None, or the WebSearchError for a failed search response."""

    if response.status_code in (401, 403):
        return WebSearchError(
            "The search service refused my API key. Please check it."
        )

    if response.status_code == 429:
        return WebSearchError(
            "The search service is rate limiting me. "
            "Please try again in a minute."
        )

    if response.status_code >= 400:
        return WebSearchError(
            "The search service returned an error "
            f"({response.status_code})."
        )

    return None


def _payload(response):
    """The JSON object of a response, or WebSearchError."""

    try:
        data = response.json()
    except ValueError as error:
        raise WebSearchError(
            "The search service sent an answer I could not read."
        ) from error

    if not isinstance(data, dict):
        raise WebSearchError(
            "The search service sent an answer I could not read."
        )

    return data


def is_safe_url(url):
    """True for ordinary http(s) links only."""

    try:
        parsed = urlparse(str(url or "").strip())
    except ValueError:
        return False

    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def resolve_duckduckgo_url(href):
    """Turn DuckDuckGo's /l/?uddg=... redirect into the real address."""

    href = str(href or "").strip()

    if not href:
        return ""

    if href.startswith("//"):
        href = "https:" + href

    parsed = urlparse(href)

    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith(
        "/l/"
    ):
        target = parse_qs(parsed.query).get("uddg")

        if target:
            href = unquote(target[0])

    return href if is_safe_url(href) else ""


class _DuckDuckGoParser(HTMLParser):
    """Collect result links and snippets from the DuckDuckGo HTML page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.entries = []
        self._mode = None
        self._buffer = []

    def handle_starttag(self, tag, attrs):

        if tag != "a":
            return

        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()

        if "result__a" in classes:
            self.entries.append({
                "title": "",
                "url": resolve_duckduckgo_url(attributes.get("href")),
                "snippet": "",
            })
            self._start("title")

        elif "result__snippet" in classes and self.entries:
            self._start("snippet")

    def handle_data(self, data):

        if self._mode is not None:
            self._buffer.append(data)

    def handle_endtag(self, tag):

        if tag != "a" or self._mode is None:
            return

        text = " ".join("".join(self._buffer).split())

        if self._mode == "title":
            self.entries[-1]["title"] = text
        else:
            self.entries[-1]["snippet"] = text

        self._mode = None
        self._buffer = []

    def _start(self, mode):
        self._mode = mode
        self._buffer = []


def parse_duckduckgo(html_text):
    """SearchResult objects from the HTML DuckDuckGo results page."""

    parser = _DuckDuckGoParser()
    parser.feed(str(html_text or ""))
    parser.close()

    results = []

    for entry in parser.entries:
        if not entry["url"] or not entry["title"]:
            continue

        results.append(
            SearchResult(
                title=entry["title"],
                url=entry["url"],
                snippet=entry["snippet"],
            )
        )

    return results


class SearchProvider:
    """The small interface every search provider must provide."""

    name = "base"

    def search(self, query, max_results=None):
        raise NotImplementedError


class DuckDuckGoProvider(SearchProvider):
    """DuckDuckGo's HTML endpoint: free, no key, no account."""

    name = "duckduckgo"
    ENDPOINT = "https://html.duckduckgo.com/html/"

    def __init__(self, session=None, timeout=None, user_agent=None):

        self.session = session if session is not None else requests.Session()
        self.timeout = (
            timeout if timeout is not None else Settings.WEB_SEARCH_TIMEOUT
        )
        self.user_agent = user_agent or Settings.WEB_SEARCH_USER_AGENT

    def search(self, query, max_results=None):

        text = str(query or "").strip()

        if not text:
            return []

        limit = (
            max_results
            if max_results is not None
            else Settings.WEB_SEARCH_MAX_RESULTS
        )

        try:
            response = self.session.get(
                self.ENDPOINT,
                params={"q": text},
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
            )
        except requests.Timeout as error:
            raise WebSearchError(
                "The web search took too long. Please try again."
            ) from error
        except requests.RequestException as error:
            raise WebSearchError(
                "I could not reach the internet. Please check your connection."
            ) from error

        if response.status_code == 429:
            raise WebSearchError(
                "The search service is rate limiting me. "
                "Please try again in a minute."
            )

        if response.status_code >= 400:
            raise WebSearchError(
                "The search service returned an error "
                f"({response.status_code})."
            )

        return parse_duckduckgo(response.text)[:limit]


class TavilyProvider(SearchProvider):
    """Tavily search API: free tier, key from TAVILY_API_KEY."""

    name = "tavily"
    ENDPOINT = "https://api.tavily.com/search"

    def __init__(self, api_key=None, session=None, timeout=None):

        self.api_key = api_key
        self.session = session if session is not None else requests.Session()
        self.timeout = (
            timeout if timeout is not None else Settings.WEB_SEARCH_TIMEOUT
        )

    def key(self):
        return (
            self.api_key
            or os.environ.get("TAVILY_API_KEY")
            or Settings.WEB_SEARCH_API_KEY
            or ""
        ).strip()

    def search(self, query, max_results=None):

        text = str(query or "").strip()

        if not text:
            return []

        key = self.key()

        if not key:
            raise WebSearchError(
                "I need a search API key. Set TAVILY_API_KEY in your "
                "environment and start JARVIS again."
            )

        limit = int(
            max_results
            if max_results is not None
            else Settings.WEB_SEARCH_MAX_RESULTS
        )
        limit = max(1, min(limit, Settings.WEB_SEARCH_MAX_RESULT_LIMIT))

        try:
            response = self.session.post(
                self.ENDPOINT,
                json={
                    "query": text,
                    "max_results": limit,
                    "search_depth": "basic",
                    "include_published_date": True,
                },
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                timeout=self.timeout,
            )
        except requests.Timeout as error:
            raise WebSearchError(
                "The web search took too long. Please try again."
            ) from error
        except requests.RequestException as error:
            raise WebSearchError(
                "I could not reach the internet. Please check your connection."
            ) from error

        problem = _status_error(response)

        if problem is not None:
            raise problem

        data = _payload(response)
        results = []

        for entry in data.get("results") or []:

            if not isinstance(entry, dict):
                continue

            result = _result(
                entry.get("title"),
                entry.get("url"),
                entry.get("content"),
                entry.get("published_date"),
            )

            if result is not None:
                results.append(result)

        return results[:limit]


class BraveProvider(SearchProvider):
    """Brave Search API: free tier, key from BRAVE_SEARCH_API_KEY."""

    name = "brave"
    ENDPOINT = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key=None, session=None, timeout=None):

        self.api_key = api_key
        self.session = session if session is not None else requests.Session()
        self.timeout = (
            timeout if timeout is not None else Settings.WEB_SEARCH_TIMEOUT
        )

    def key(self):
        return (
            self.api_key
            or os.environ.get("BRAVE_SEARCH_API_KEY")
            or Settings.BRAVE_SEARCH_API_KEY
            or ""
        ).strip()

    def search(self, query, max_results=None):

        text = str(query or "").strip()

        if not text:
            return []

        key = self.key()

        if not key:
            raise WebSearchError(
                "I need a search API key. Set BRAVE_SEARCH_API_KEY in your "
                "environment and start JARVIS again."
            )

        limit = int(
            max_results
            if max_results is not None
            else Settings.WEB_SEARCH_MAX_RESULTS
        )
        limit = max(1, min(limit, 20))

        try:
            response = self.session.get(
                self.ENDPOINT,
                params={
                    "q": text,
                    "count": limit,
                    "safesearch": "moderate",
                },
                headers={
                    "Accept": "application/json",
                    "X-Subscription-Token": key,
                    "User-Agent": Settings.WEB_SEARCH_USER_AGENT,
                },
                timeout=self.timeout,
            )
        except requests.Timeout as error:
            raise WebSearchError(
                "The web search took too long. Please try again."
            ) from error
        except requests.RequestException as error:
            raise WebSearchError(
                "I could not reach the internet. Please check your connection."
            ) from error

        problem = _status_error(response)

        if problem is not None:
            raise problem

        data = _payload(response)
        web = data.get("web") or {}
        results = []

        for entry in web.get("results") or []:

            if not isinstance(entry, dict):
                continue

            result = _result(
                entry.get("title"),
                entry.get("url"),
                entry.get("description"),
                entry.get("page_age"),
            )

            if result is not None:
                results.append(result)

        return results[:limit]


def create_provider(name=None):
    """The configured search provider."""

    chosen = (name or Settings.WEB_SEARCH_PROVIDER or "").strip().lower()

    if chosen in ("tavily", ""):
        return TavilyProvider()

    if chosen == "brave":
        return BraveProvider()

    if chosen in ("duckduckgo", "ddg"):
        return DuckDuckGoProvider()

    raise WebSearchError(
        f"I do not know the search provider '{chosen}'."
    )

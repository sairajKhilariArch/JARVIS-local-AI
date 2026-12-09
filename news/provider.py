"""
RSS news retrieval.

Public RSS feeds need no API key. Both RSS 2.0 and Atom are parsed here, and
missing fields are left empty rather than guessed.
"""

import html
import re
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

import requests

from config.settings import Settings
from news.errors import NewsError


@dataclass
class NewsArticle:
    title: str
    url: str
    summary: str = ""
    published: datetime | None = None
    publisher: str = ""
    feed: str = ""


def format_date(value):
    """'8 December, 14:30', or '' when the date is unknown."""

    if value is None:
        return ""

    return f"{value.day} {value.strftime('%B')}, {value.strftime('%H:%M')}"


def strip_html(text):
    """Plain text from an RSS description."""

    without_tags = re.sub(r"<[^>]+>", " ", str(text or ""))
    return " ".join(html.unescape(without_tags).split())


def parse_date(text):
    """A datetime from an RSS/Atom date, or None when it cannot be read."""

    cleaned = str(text or "").strip()

    if not cleaned:
        return None

    try:
        return parsedate_to_datetime(cleaned)
    except (TypeError, ValueError, IndexError):
        pass

    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        return None


def _local_name(tag):

    return str(tag).rsplit("}", 1)[-1].lower()


def _child_text(element, names):

    for child in element:
        if _local_name(child.tag) in names:
            return " ".join("".join(child.itertext()).split())

    return ""


def _child_link(element):

    for child in element:
        if _local_name(child.tag) != "link":
            continue

        href = (child.get("href") or "").strip()

        if href:
            return href

        text = " ".join("".join(child.itertext()).split())

        if text:
            return text

    return ""


def parse_feed(xml_text, feed_label="", limit=None):
    """NewsArticle objects from one RSS or Atom document."""

    text = str(xml_text or "").strip()

    if not text:
        raise NewsError("One of the news feeds came back empty.")

    try:
        root = ElementTree.fromstring(text.encode("utf-8"))
    except ElementTree.ParseError as error:
        raise NewsError(
            "I could not read one of the news feeds."
        ) from error

    entries = [
        element for element in root.iter()
        if _local_name(element.tag) in ("item", "entry")
    ]

    articles = []

    for entry in entries:

        title = _child_text(entry, ("title",))
        link = _child_link(entry)

        if not title or not link:
            continue

        summary = strip_html(
            _child_text(entry, ("description", "summary", "content"))
        )

        if len(summary) > Settings.NEWS_SNIPPET_CHARS:
            summary = summary[: Settings.NEWS_SNIPPET_CHARS].rstrip() + "..."

        publisher = html.unescape(
            _child_text(entry, ("source", "creator")) or feed_label or ""
        )
        title = html.unescape(title)

        # Google News titles look like "Headline - Publisher".
        suffix = " - " + publisher

        if publisher and title.endswith(suffix):
            title = title[: -len(suffix)].strip()

        articles.append(
            NewsArticle(
                title=title,
                url=link,
                summary=summary,
                published=parse_date(
                    _child_text(
                        entry, ("pubdate", "published", "updated", "date")
                    )
                ),
                publisher=publisher,
                feed=feed_label,
            )
        )

        if limit is not None and len(articles) >= limit:
            break

    return articles


class NewsProvider:
    """The interface every news provider must provide."""

    name = "base"

    def fetch_feed(self, url, label=""):
        raise NotImplementedError


class RssNewsProvider(NewsProvider):
    """Any RSS or Atom feed, fetched with requests."""

    name = "rss"

    def __init__(self, session=None, timeout=None):

        self.session = session if session is not None else requests.Session()
        self.timeout = (
            timeout if timeout is not None else Settings.NEWS_TIMEOUT
        )

    def fetch_feed(self, url, label=""):

        try:
            response = self.session.get(
                url,
                headers={"User-Agent": Settings.WEB_SEARCH_USER_AGENT},
                timeout=self.timeout,
            )
        except requests.Timeout as error:
            raise NewsError(
                f"The {label or 'news'} feed took too long to answer."
            ) from error
        except requests.RequestException as error:
            raise NewsError(
                "I could not reach the news feeds. "
                "Please check your connection."
            ) from error

        if response.status_code == 429:
            raise NewsError(
                "The news feed is rate limiting me. "
                "Please try again in a minute."
            )

        if response.status_code >= 400:
            raise NewsError(
                f"The {label or 'news'} feed returned an error "
                f"({response.status_code})."
            )

        return parse_feed(response.text, label)


def create_provider(name=None):
    """The configured news provider."""

    chosen = (name or "rss").strip().lower()

    if chosen in ("rss", "feeds"):
        return RssNewsProvider()

    raise NewsError(f"I do not know the news provider '{chosen}'.")

"""
Downloading a webpage and turning it into readable text.

Page content is untrusted data. It is only ever reduced to plain text for
the language model to read, never executed and never treated as an
instruction.
"""

from html.parser import HTMLParser

import requests

from config.settings import Settings
from websearch.errors import WebSearchError
from websearch.provider import is_safe_url


# Elements whose text is never useful to read.
SKIPPED_TAGS = frozenset((
    "script", "style", "noscript", "template", "svg", "head", "iframe",
))

# Elements that should start a new line.
BLOCK_TAGS = frozenset((
    "p", "br", "div", "li", "tr", "td", "th", "h1", "h2", "h3", "h4",
    "h5", "h6", "section", "article", "header", "footer", "nav", "pre",
    "blockquote", "table", "ul", "ol",
))


class _TextExtractor(HTMLParser):

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skipping = 0

    def handle_starttag(self, tag, attrs):

        if tag in SKIPPED_TAGS:
            self._skipping += 1
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):

        if tag in SKIPPED_TAGS and self._skipping:
            self._skipping -= 1
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):

        if not self._skipping:
            self.parts.append(data)


def extract_text(html_text, max_chars=None):
    """Readable text from HTML, trimmed to `max_chars`."""

    limit = (
        max_chars
        if max_chars is not None
        else Settings.WEB_PAGE_MAX_CHARS
    )

    parser = _TextExtractor()
    parser.feed(str(html_text or ""))
    parser.close()

    raw = "".join(parser.parts)
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    text = "\n".join(line for line in lines if line)

    return text[:limit].strip()


def fetch_page_text(url, timeout=None, max_bytes=None, max_chars=None):
    """Download one page and return its readable text."""

    if not is_safe_url(url):
        raise WebSearchError("I can only open http and https links.")

    timeout = timeout if timeout is not None else Settings.WEB_PAGE_TIMEOUT
    max_bytes = (
        max_bytes if max_bytes is not None else Settings.WEB_PAGE_MAX_BYTES
    )

    try:
        response = requests.get(
            url,
            headers={"User-Agent": Settings.WEB_SEARCH_USER_AGENT},
            timeout=timeout,
            stream=True,
        )
    except requests.Timeout as error:
        raise WebSearchError("That page took too long to load.") from error
    except requests.RequestException as error:
        raise WebSearchError("I could not open that page.") from error

    try:
        if response.status_code >= 400:
            raise WebSearchError(
                f"That page returned an error ({response.status_code})."
            )

        content_type = (response.headers.get("Content-Type") or "").lower()

        if content_type and not any(
            kind in content_type
            for kind in ("text/html", "application/xhtml", "text/plain")
        ):
            raise WebSearchError("That page is not readable text.")

        raw = response.raw.read(max_bytes, decode_content=True) or b""
        encoding = response.encoding or "utf-8"

    finally:
        response.close()

    return extract_text(raw.decode(encoding, errors="replace"), max_chars)

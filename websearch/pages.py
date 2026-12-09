"""
Downloading a webpage and turning it into readable text.

Every redirect is checked by websearch.security before it is followed, so a
public link cannot lead to a local service. Page content is untrusted data.
It is only ever reduced to plain text for the language model to read, never
executed and never treated as an instruction.
"""

from html.parser import HTMLParser

from config.settings import Settings
from websearch.errors import WebSearchError
from websearch.provider import is_safe_url
from websearch.security import safe_open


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

READABLE_CONTENT_TYPES = ("text/html", "application/xhtml", "text/plain")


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


class _TitleExtractor(HTMLParser):

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._inside = False

    def handle_starttag(self, tag, attrs):

        if tag == "title":
            self._inside = True

    def handle_endtag(self, tag):

        if tag == "title":
            self._inside = False

    def handle_data(self, data):

        if self._inside:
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


def extract_title(html_text, max_chars=None):
    """The <title> text of a page, cleaned and trimmed."""

    limit = (
        max_chars
        if max_chars is not None
        else Settings.WEB_PAGE_MAX_TITLE_CHARS
    )

    parser = _TitleExtractor()
    parser.feed(str(html_text or ""))
    parser.close()

    title = " ".join("".join(parser.parts).split())

    return title[:limit].strip()


def fetch_page(
    url,
    timeout=None,
    max_bytes=None,
    max_chars=None,
    resolver=None,
):
    """Download one page and return its title and readable text.

    The result is a dict: url, final_url, title, text, chars, truncated and
    content_type.
    """

    if not is_safe_url(url):
        raise WebSearchError("I can only open http and https links.")

    timeout = timeout if timeout is not None else Settings.WEB_PAGE_TIMEOUT
    max_bytes = (
        max_bytes if max_bytes is not None else Settings.WEB_PAGE_MAX_BYTES
    )

    response, final_url = safe_open(
        url, timeout=timeout, resolver=resolver
    )

    try:
        if response.status_code >= 400:
            raise WebSearchError(
                f"That page returned an error ({response.status_code})."
            )

        content_type = (response.headers.get("Content-Type") or "").lower()

        if content_type and not any(
            kind in content_type for kind in READABLE_CONTENT_TYPES
        ):
            raise WebSearchError("That page is not readable text.")

        raw = response.raw.read(max_bytes + 1, decode_content=True) or b""
        encoding = response.encoding or "utf-8"

    finally:
        response.close()

    truncated = len(raw) > max_bytes

    if truncated:
        raw = raw[:max_bytes]

    html_text = raw.decode(encoding, errors="replace")
    text = extract_text(html_text, max_chars)

    return {
        "url": str(url).strip(),
        "final_url": final_url,
        "title": extract_title(html_text),
        "text": text,
        "chars": len(text),
        "truncated": truncated,
        "content_type": content_type,
    }


def fetch_page_text(url, timeout=None, max_bytes=None, max_chars=None):
    """Download one page and return only its readable text."""

    return fetch_page(
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        max_chars=max_chars,
    )["text"]

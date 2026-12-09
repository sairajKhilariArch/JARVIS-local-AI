"""
URL safety checks for webpage downloads.

Only http and https are allowed. Local names, loopback and private network
addresses are refused, and every redirect is checked again before it is
followed. This stops a public link from leading JARVIS to a local service
(SSRF).
"""

import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import requests

from config.settings import Settings
from websearch.errors import WebSearchError
from websearch.provider import is_safe_url


ALLOWED_SCHEMES = ("http", "https")
ALLOWED_PORTS = (80, 443)

BLOCKED_HOSTNAMES = frozenset((
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
))

BLOCKED_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
)

REDIRECT_STATUSES = (301, 302, 303, 307, 308)

NOT_ALLOWED = (
    "That address is on a local or private network, so I will not open it."
)
ONLY_HTTP = "I can only open http and https links."


def is_public_ip(text):
    """True only for a global unicast address."""

    try:
        address = ipaddress.ip_address(str(text).strip())
    except ValueError:
        return False

    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped

    return address.is_global and not address.is_multicast


def resolve_addresses(host, port=443):
    """Every address a host name points to."""

    infos = socket.getaddrinfo(
        host, port, type=socket.SOCK_STREAM
    )

    return [info[4][0] for info in infos]


def check_url(url, resolver=None):
    """The parsed URL, or WebSearchError when it is not safe to open."""

    if not is_safe_url(url):
        raise WebSearchError(ONLY_HTTP)

    parsed = urlsplit(str(url).strip())

    if parsed.username or parsed.password:
        raise WebSearchError(
            "That link contains a login, so I will not open it."
        )

    try:
        port = parsed.port
    except ValueError:
        raise WebSearchError(ONLY_HTTP) from None

    if port is not None and port not in ALLOWED_PORTS:
        raise WebSearchError(
            "That link uses a network port I do not open."
        )

    host = (parsed.hostname or "").lower().rstrip(".")

    if not host:
        raise WebSearchError(ONLY_HTTP)

    if host in BLOCKED_HOSTNAMES or host.endswith(BLOCKED_SUFFIXES):
        raise WebSearchError(NOT_ALLOWED)

    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = False

    if literal:
        if not is_public_ip(host):
            raise WebSearchError(NOT_ALLOWED)

        return parsed

    try:
        addresses = resolver(host) if resolver else resolve_addresses(host)
    except OSError as error:
        raise WebSearchError(
            "I could not find that website. Please check the address."
        ) from error

    addresses = [address for address in addresses if address]

    if not addresses:
        raise WebSearchError(
            "I could not find that website. Please check the address."
        )

    for address in addresses:
        if not is_public_ip(address):
            raise WebSearchError(NOT_ALLOWED)

    return parsed


def safe_open(
    url,
    session=None,
    timeout=None,
    max_redirects=None,
    resolver=None,
):
    """Open a URL, checking the address of every redirect.

    Returns (response, final_url). The response is a streamed response and
    the caller must close it.
    """

    session = session if session is not None else requests
    timeout = timeout if timeout is not None else Settings.WEB_PAGE_TIMEOUT
    limit = (
        int(max_redirects)
        if max_redirects is not None
        else int(Settings.WEB_PAGE_MAX_REDIRECTS)
    )

    current = str(url or "").strip()

    for _hop in range(limit + 1):

        check_url(current, resolver=resolver)

        try:
            response = session.get(
                current,
                headers={"User-Agent": Settings.WEB_SEARCH_USER_AGENT},
                timeout=timeout,
                stream=True,
                allow_redirects=False,
            )
        except requests.Timeout as error:
            raise WebSearchError("That page took too long to load.") from error
        except requests.RequestException as error:
            raise WebSearchError("I could not open that page.") from error

        location = (response.headers or {}).get("Location")

        if response.status_code not in REDIRECT_STATUSES or not location:
            return response, current

        response.close()
        current = urljoin(current, location)

    raise WebSearchError("That page redirected too many times.")

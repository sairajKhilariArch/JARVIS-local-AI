"""Natural-language website opening and website search.

Parsing and replies only. Websites come from the small controlled list in
computer_control.app_launcher or from a safe http(s) address. A named browser
must be in the application allowlist, so a spoken sentence never becomes a
program or a shell command.

Web and search commands are separate from application launches:

- "open YouTube" opens a website in the default browser.
- "open YouTube in Brave Browser" opens a website in a named browser.
- "open Brave" stays an application launch (computer_control.launch_commands).
- "search Python tutorials on YouTube" opens a YouTube search page.
"""

import re

from computer_control.app_launcher import (
    BrowserLauncher,
    WEBSITES,
    normalise_address,
    search_url,
)
from computer_control.control_commands import strip_name, strip_polite


SEARCH_ON_SITE = re.compile(
    r"^(?:search|look\s+up|find)\s+(?:for\s+)?(?P<query>.+?)\s+"
    r"(?:on|in|at)\s+(?P<site>[a-z][a-z ]*?)\s*$",
    re.IGNORECASE,
)

SEARCH_SITE_FOR = re.compile(
    r"^(?:search|look\s+up)\s+(?P<site>[a-z][a-z ]*?)\s+for\s+"
    r"(?P<query>.+?)\s*$",
    re.IGNORECASE,
)

OPEN_WITH_BROWSER = re.compile(
    r"^(?:open|go\s+to|visit|launch)\s+(?:the\s+)?(?P<target>.+?)"
    r"(?:\s+(?:in|with|on|using)\s+(?:the\s+)?(?P<browser>[a-z .]+?))?"
    r"\s*$",
    re.IGNORECASE,
)

# Extra words that can follow a website name in speech. They are not part
# of the site name and not a browser choice.
GENERIC_ENDINGS = (
    "web page",
    "home page",
    "homepage",
    "website",
    "webpage",
    "browser",
    "videos",
    "video",
    "site",
    "page",
)

DEFAULT_BROWSER_WORDS = frozenset((
    "default", "default browser", "the default browser",
    "my default browser", "normal browser", "usual browser",
))

# A local file name is never turned into a web address by mistake.
FILE_SUFFIXES = (
    ".pdf", ".txt", ".docx", ".doc", ".png", ".jpg", ".jpeg", ".gif",
    ".csv", ".py", ".json", ".exe", ".zip", ".mp3", ".mp4", ".html",
    ".md", ".xlsx", ".pptx",
)


def _looks_like_file(target):
    lowered = str(target or "").lower().strip(" .")

    if any(lowered.endswith(suffix) for suffix in FILE_SUFFIXES):
        return True

    if "/" in lowered or "\\" in lowered:
        return not lowered.startswith(("http://", "https://"))

    return False


def _clean(text):
    return " ".join(str(text or "").strip().split())


def _strip_generic(target):
    value = _clean(target).strip(" .!?\"'")

    changed = True

    while changed and value:
        changed = False
        lowered = value.lower()

        for ending in GENERIC_ENDINGS:
            if lowered.endswith(" " + ending):
                value = value[: -(len(ending) + 1)].strip(" .!?\"'")
                changed = True
                break

    return value


def _site_key(value, websites=None):
    cleaned = _clean(value).strip(" .!?\"'").lower()
    table = websites if websites is not None else WEBSITES

    for name, (_url, aliases) in table.items():
        if cleaned == name or cleaned in aliases:
            return name

    return ""


def parse_web_command(text, registry=None, websites=None):
    """A checked web command, or None for anything else.

    Returns one of:

    {"intent": "open_website", "site": "...", "url": "...",
     "browser": "brave" | "" | "<unknown name>"}
    {"intent": "search_website", "provider": "youtube",
     "query": "...", "url": "...", "browser": ""}
    """

    message = _clean(strip_polite(strip_name(text))).strip(" .!?\"'")

    if not message or message.endswith("?"):
        return None

    for pattern in (SEARCH_ON_SITE, SEARCH_SITE_FOR):
        match = pattern.match(message)

        if match is None:
            continue

        site = _site_key(match.group("site"), websites)
        query = _clean(match.group("query")).strip(" .!?\"'")

        if not site or not query:
            return None

        url = search_url(site, query)

        if url is None:
            return None

        return {
            "intent": "search_website",
            "provider": site,
            "query": query,
            "url": url,
            "browser": "",
        }

    match = OPEN_WITH_BROWSER.match(message)

    if match is None:
        return None

    target = _strip_generic(match.group("target"))
    browser_text = _clean(match.group("browser")).strip(" .!?\"'")

    if not target or _looks_like_file(target):
        return None

    site = _site_key(target, websites)

    if site:
        url = (websites if websites is not None else WEBSITES)[site][0]
    else:
        url = normalise_address(target)

        # Not a website name or address: application and file commands keep
        # their own parsers.
        if url is None:
            return None

    browser_key = ""

    if browser_text and browser_text.lower() not in DEFAULT_BROWSER_WORDS:
        from config.applications import ApplicationRegistry

        finder = registry if registry is not None else ApplicationRegistry()
        entry = finder.get(browser_text)

        # "open youtube in brave and search for marathi songs" is a
        # compound task, not a browser called "brave and search...".
        # Leave it for the model instead of returning a wrong local reply.
        if entry is None:
            words = set(browser_text.lower().replace(",", " ").split())

            if words & {
                "and", "then", "search", "find", "play", "write",
                "type", "click", "open", "launch", "go", "show",
            }:
                return None

        browser_key = entry.key if entry is not None else browser_text.lower()

    return {
        "intent": "open_website",
        "site": site,
        "url": url,
        "browser": browser_key,
        "browser_text": browser_text,
        "target": target,
    }


class WebsiteController:
    """Answers website and search commands with a real launch result."""

    def __init__(self, launcher=None, registry=None):

        self.launcher = (
            launcher
            if launcher is not None
            else BrowserLauncher(registry=registry)
        )
        self.registry = (
            registry if registry is not None else self.launcher.registry
        )

    def handle(self, text):
        """A reply to a website or search command, or None."""

        command = parse_web_command(text, registry=self.registry)

        if command is None:
            return None

        browser = command.get("browser") or None

        if command["intent"] == "search_website":
            result = self.launcher.search(
                command["provider"], command["query"], browser=browser
            )
        else:
            result = self.launcher.open(command["url"], browser=browser)

        return result.message

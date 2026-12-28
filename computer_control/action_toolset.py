"""Mechanical application and website tools for the model.

These tools do not understand English. They only perform one checked
action: open an allowlisted application, or open one safe http(s) address
in the default browser or an allowlisted browser.
"""

from computer_control.app_launcher import (
    AppLauncher,
    BrowserLauncher,
    resolve_website,
)
from tools.errors import InvalidArguments, ToolFailed
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter


PERMISSION = "computer"
URL_PERMISSION = "web"

TOOL_NAMES = ("open_application", "open_url")


def build_action_registry(
    registry=None,
    browser_launcher=None,
    app_launcher=None,
    permission=PERMISSION,
    url_permission=URL_PERMISSION,
):
    """Register open_application and open_url. Returns the registry."""

    registry = registry if registry is not None else ToolRegistry()
    browser_launcher = (
        browser_launcher
        if browser_launcher is not None
        else BrowserLauncher()
    )
    app_launcher = (
        app_launcher
        if app_launcher is not None
        else AppLauncher(
            registry=getattr(browser_launcher, "registry", None),
            reuse_running=True,
        )
    )

    def open_application(application):
        name = str(application or "").strip()

        if not name:
            raise InvalidArguments("Please give the application name.")

        result = app_launcher.open_app(name)

        if not result.success:
            raise ToolFailed(result.message)

        return {
            "message": result.message,
            "data": {
                "application": result.application,
                "opened": True,
            },
        }

    def open_url(url, browser=None):
        target = str(url or "").strip()

        if not target:
            raise InvalidArguments("Please give the web address.")

        # A local path or a non-web scheme is never opened as a website.
        if "\\" in target or "://" not in target:
            if target.lower().startswith(("file:", "javascript:", "data:")):
                raise InvalidArguments(
                    "Please give a normal http or https web address."
                )

        if "\\" in target:
            raise InvalidArguments(
                "Please give a normal http or https web address."
            )

        _site, address = resolve_website(target)

        if address is None:
            raise InvalidArguments(
                "Please give a normal http or https web address."
            )

        result = browser_launcher.open(
            address,
            browser=str(browser or "").strip() or None,
        )

        if not result.success:
            raise ToolFailed(result.message)

        return {
            "message": result.message,
            "data": {
                "url": result.url,
                "browser": result.application,
                "opened": True,
            },
        }

    registry.register(Tool(
        name="open_application",
        description=(
            "Open an installed application on this computer, for example "
            "Notepad, Calculator, Brave or VS Code. Use this when the user "
            "asks to open or start an app."
        ),
        handler=open_application,
        parameters=(
            Parameter(
                "application", "string",
                "The app name, for example Notepad or Brave",
                min_length=1, max_length=60,
            ),
        ),
        permissions=(permission,),
        category="application",
    ))

    registry.register(Tool(
        name="open_url",
        description=(
            "Open an http or https web address in a checked browser. You "
            "may build the full address yourself, for example a YouTube "
            "search: https://www.youtube.com/results?search_query=marathi+songs "
            "Pass the browser name when the user names one, for example "
            "Brave, Chrome or Edge."
        ),
        handler=open_url,
        parameters=(
            Parameter(
                "url", "string",
                "The full http or https address to open",
                min_length=8, max_length=2048,
            ),
            Parameter(
                "browser", "string",
                "Optional browser name, for example Brave, Chrome or Edge",
                required=False, max_length=60,
            ),
        ),
        permissions=(url_permission,),
        category="web",
    ))

    return registry

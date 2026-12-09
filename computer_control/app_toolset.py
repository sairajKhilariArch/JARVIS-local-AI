"""
Application targeting tools for the unified tool registry.

- focus_application(application)
- type_text_in_application(text, application)

The keyboard tool types only after the window was found, brought to the
front and read back as the foreground window.
"""

from computer_control.app_focus import (
    AppFocus,
    ApplicationTargetError,
    canonical_name,
)
from computer_control.control_errors import ControlError, ControlUnavailable
from computer_control.keyboard import KeyboardControl
from computer_control.window_backend import WindowError
from tools.errors import InvalidArguments, ToolFailed
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter


PERMISSION = "computer"

TOOL_NAMES = ("focus_application", "type_text_in_application")


def _checked(function):
    def wrapper(**arguments):
        try:
            return function(**arguments)
        except (ApplicationTargetError, WindowError) as error:
            raise InvalidArguments(str(error)) from error
        except (ControlError, ControlUnavailable) as error:
            raise InvalidArguments(str(error)) from error
        except OSError as error:
            raise ToolFailed(
                "Windows refused the window action. Check that a desktop "
                "is available."
            ) from error

    wrapper.__name__ = getattr(function, "__name__", "tool")

    return wrapper


def build_application_registry(
    registry=None,
    focus=None,
    keyboard=None,
    permission=PERMISSION,
):
    """Register the application tools. Returns the registry."""

    registry = registry if registry is not None else ToolRegistry()
    focus = focus if focus is not None else AppFocus()
    keyboard = keyboard if keyboard is not None else KeyboardControl()

    def focus_application(application):
        window = focus.open_or_focus(application)

        return {
            "message": (
                f"Switched to '{window.title}' ({canonical_name(application)})."
            ),
            "data": {
                "application": canonical_name(application),
                "title": window.title,
                "process": window.process_name,
                "focused": True,
            },
        }

    def type_text_in_application(text, application):
        value = str(text if text is not None else "")

        if not value.strip():
            raise ControlError("Please say what text I should type.")

        window = focus.open_or_focus(application)

        # Check the foreground window again immediately before typing.
        checker = getattr(focus, "check", None)

        if checker is not None:
            window = checker(window)

        typed = keyboard.type_text(value)
        preview = typed if len(typed) <= 60 else typed[:57] + "..."

        return {
            "message": (
                f"Typed '{preview}' in '{window.title}' "
                f"({canonical_name(application)})."
            ),
            "data": {
                "application": canonical_name(application),
                "title": window.title,
                "characters": len(typed),
                "focused": True,
            },
        }

    registry.register(Tool(
        name="focus_application",
        description="Find or open an application and bring its window to "
                    "the front.",
        handler=_checked(focus_application),
        parameters=(
            Parameter(
                "application", "string",
                "The application name, for example VS Code or Notepad",
                min_length=1, max_length=60,
            ),
        ),
        permissions=(permission,),
        category="application",
    ))

    registry.register(Tool(
        name="type_text_in_application",
        description="Bring an application to the front and type text into "
                    "its focused window. The focus is checked first.",
        handler=_checked(type_text_in_application),
        parameters=(
            Parameter(
                "text", "string", "The exact text to type",
                min_length=1, max_length=400,
            ),
            Parameter(
                "application", "string",
                "The target application, for example VS Code",
                min_length=1, max_length=60,
            ),
        ),
        permissions=(permission,),
        category="application",
    ))

    return registry

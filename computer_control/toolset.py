"""
Mouse and keyboard tools for the unified tool registry.

Each tool wraps the existing `MouseControl` and `KeyboardControl` classes,
so the Windows work is done by one implementation only. The registry checks
the arguments and the permissions, then calls the same methods that the
fast command parser uses.

Tools:

- move_mouse(x, y)
- click_mouse(button)
- double_click(button)
- right_click()
- drag_mouse(x, y, button)
- scroll_mouse(direction, amount)
- get_mouse_position()
- get_screen_size()
- type_text(text)
- press_key(key)
- press_shortcut(keys)
"""

from computer_control.control_errors import ControlError, ControlUnavailable
from computer_control.keyboard import KeyboardControl
from computer_control.mouse import MouseControl
from config.settings import Settings
from tools.errors import InvalidArguments, ToolFailed
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter


PERMISSION = "computer"

MOUSE_TOOLS = (
    "move_mouse",
    "click_mouse",
    "double_click",
    "right_click",
    "drag_mouse",
    "scroll_mouse",
    "get_mouse_position",
    "get_screen_size",
)

KEYBOARD_TOOLS = (
    "type_text",
    "press_key",
    "press_shortcut",
)

TOOL_NAMES = MOUSE_TOOLS + KEYBOARD_TOOLS

BUTTONS = ("left", "right", "middle")

SCROLL_DIRECTIONS = ("up", "down")

MAX_COORDINATE = 100000
MAX_SCROLL = 20
MAX_KEYS = 4


def _checked(function):
    """Turn a control error into a clear, safe tool error.

    A bad position, an unknown key or a missing desktop must never look like
    a broken tool. The message stays the same one the voice reply uses.
    """

    def wrapper(**arguments):
        try:
            return function(**arguments)
        except (ControlError, ControlUnavailable) as error:
            raise InvalidArguments(str(error)) from error
        except OSError as error:
            raise ToolFailed(
                "Windows refused the mouse or keyboard action. Check that a "
                "desktop is available."
            ) from error

    wrapper.__name__ = getattr(function, "__name__", "tool")

    return wrapper


def _shortcut_is_risky(keyboard, keys):
    """True when the shortcut can close a window or lock the computer."""

    try:
        return keyboard.needs_confirmation(keys)
    except ControlError:
        return False


def build_mouse_keyboard_registry(
    registry=None,
    mouse=None,
    keyboard=None,
    permission=PERMISSION,
):
    """Register the mouse and keyboard tools. Returns the registry."""

    registry = registry if registry is not None else ToolRegistry()
    mouse = mouse if mouse is not None else MouseControl()
    keyboard = keyboard if keyboard is not None else KeyboardControl()

    # ------------------------------------------------------------------
    # mouse
    # ------------------------------------------------------------------

    def move_mouse(x, y):
        point_x, point_y = mouse.move(x, y)

        return {
            "message": f"Moved the mouse to {point_x}, {point_y}.",
            "data": {"x": point_x, "y": point_y},
        }

    def click_mouse(button="left"):
        point_x, point_y, name, count = mouse.click(button=button, clicks=1)

        return {
            "message": (
                f"Clicked the {name} mouse button at {point_x}, {point_y}."
            ),
            "data": {"x": point_x, "y": point_y, "button": name},
        }

    def double_click(button="left"):
        point_x, point_y, name, count = mouse.click(button=button, clicks=2)

        return {
            "message": (
                f"Double-clicked the {name} mouse button at "
                f"{point_x}, {point_y}."
            ),
            "data": {"x": point_x, "y": point_y, "button": name},
        }

    def right_click():
        point_x, point_y, name, count = mouse.click(button="right", clicks=1)

        return {
            "message": f"Right-clicked at {point_x}, {point_y}.",
            "data": {"x": point_x, "y": point_y, "button": name},
        }

    def drag_mouse(x, y, button="left"):
        start, end, name = mouse.drag(x, y, button=button)

        return {
            "message": (
                f"Dragged the {name} mouse button from "
                f"{start[0]}, {start[1]} to {end[0]}, {end[1]}."
            ),
            "data": {
                "from": {"x": start[0], "y": start[1]},
                "to": {"x": end[0], "y": end[1]},
                "button": name,
            },
        }

    def scroll_mouse(direction="down", amount=None):
        name = str(direction or "down").strip().lower()

        if name == "up":
            steps = mouse.scroll_up(amount)
            word = "up"
        elif name == "down":
            steps = mouse.scroll_down(amount)
            word = "down"
        else:
            raise ControlError("Say scroll up or scroll down.")

        return {
            "message": f"Scrolled {word} {abs(steps)} steps.",
            "data": {"direction": word, "steps": abs(steps)},
        }

    def get_mouse_position():
        x, y = mouse.position()

        return {
            "message": f"The mouse is at {x}, {y}.",
            "data": {"x": x, "y": y},
        }

    def get_screen_size():
        width, height = mouse.screen_size()

        return {
            "message": f"The screen is {width} by {height} pixels.",
            "data": {"width": width, "height": height},
        }

    # ------------------------------------------------------------------
    # keyboard
    # ------------------------------------------------------------------

    def type_text(text):
        value = keyboard.type_text(text)
        preview = value if len(value) <= 60 else value[:57] + "..."

        return {
            "message": f"Typed: {preview}",
            "data": {"characters": len(value)},
        }

    def press_key(key):
        name = keyboard.press(key)

        return {
            "message": f"Pressed {name}.",
            "data": {"key": name},
        }

    def press_shortcut(keys):
        names = keyboard.hotkey(keys)

        return {
            "message": "Pressed " + " plus ".join(names) + ".",
            "data": {"keys": list(names)},
        }

    # ------------------------------------------------------------------
    # registration
    # ------------------------------------------------------------------

    registry.register(Tool(
        name="move_mouse",
        description="Move the mouse pointer to screen coordinates.",
        handler=_checked(move_mouse),
        parameters=(
            Parameter(
                "x", "integer", "Horizontal screen position, in pixels",
                minimum=0, maximum=MAX_COORDINATE,
            ),
            Parameter(
                "y", "integer", "Vertical screen position, in pixels",
                minimum=0, maximum=MAX_COORDINATE,
            ),
        ),
        permissions=(permission,),
        category="mouse",
    ))

    registry.register(Tool(
        name="click_mouse",
        description="Click a mouse button at the current pointer position.",
        handler=_checked(click_mouse),
        parameters=(
            Parameter(
                "button", "enum", "The mouse button", required=False,
                default="left", choices=BUTTONS,
            ),
        ),
        permissions=(permission,),
        category="mouse",
    ))

    registry.register(Tool(
        name="double_click",
        description="Double-click a mouse button at the current pointer "
                    "position.",
        handler=_checked(double_click),
        parameters=(
            Parameter(
                "button", "enum", "The mouse button", required=False,
                default="left", choices=BUTTONS,
            ),
        ),
        permissions=(permission,),
        category="mouse",
    ))

    registry.register(Tool(
        name="right_click",
        description="Right-click at the current pointer position.",
        handler=_checked(right_click),
        permissions=(permission,),
        category="mouse",
    ))

    registry.register(Tool(
        name="drag_mouse",
        description="Drag from the current pointer position to screen "
                    "coordinates.",
        handler=_checked(drag_mouse),
        parameters=(
            Parameter(
                "x", "integer", "Horizontal screen position, in pixels",
                minimum=0, maximum=MAX_COORDINATE,
            ),
            Parameter(
                "y", "integer", "Vertical screen position, in pixels",
                minimum=0, maximum=MAX_COORDINATE,
            ),
            Parameter(
                "button", "enum", "The mouse button", required=False,
                default="left", choices=BUTTONS,
            ),
        ),
        permissions=(permission,),
        category="mouse",
    ))

    registry.register(Tool(
        name="scroll_mouse",
        description="Scroll the page up or down.",
        handler=_checked(scroll_mouse),
        parameters=(
            Parameter(
                "direction", "enum", "Scroll up or down",
                choices=SCROLL_DIRECTIONS,
            ),
            Parameter(
                "amount", "integer", "How many steps, 1 to 20",
                required=False, default=Settings.CONTROL_SCROLL_AMOUNT,
                minimum=1, maximum=MAX_SCROLL,
            ),
        ),
        permissions=(permission,),
        category="mouse",
    ))

    registry.register(Tool(
        name="get_mouse_position",
        description="Read the current mouse pointer position.",
        handler=_checked(get_mouse_position),
        permissions=(permission,),
        category="mouse",
    ))

    registry.register(Tool(
        name="get_screen_size",
        description="Read the screen width and height in pixels.",
        handler=_checked(get_screen_size),
        permissions=(permission,),
        category="mouse",
    ))

    registry.register(Tool(
        name="type_text",
        description="Type text into the window that has focus.",
        handler=_checked(type_text),
        parameters=(
            Parameter(
                "text", "string", "The text to type",
                min_length=1,
                max_length=Settings.CONTROL_MAX_TYPED_CHARS,
            ),
        ),
        permissions=(permission,),
        category="keyboard",
    ))

    registry.register(Tool(
        name="press_key",
        description="Press one keyboard key, such as enter, tab or escape.",
        handler=_checked(press_key),
        parameters=(
            Parameter("key", "string", "The key name", min_length=1,
                      max_length=20),
        ),
        permissions=(permission,),
        category="keyboard",
    ))

    registry.register(Tool(
        name="press_shortcut",
        description="Press a keyboard shortcut, such as ctrl plus c or "
                    "alt plus tab.",
        handler=_checked(press_shortcut),
        parameters=(
            Parameter(
                "keys", "string",
                "The shortcut, for example ctrl+c or alt+tab",
                min_length=1, max_length=40,
            ),
        ),
        permissions=(permission,),
        category="keyboard",
        destructive=True,
        confirm_message=(
            "That shortcut can close a window or lock the computer. Say "
            "confirm to run it."
        ),
        confirm_if=lambda arguments: _shortcut_is_risky(
            keyboard, arguments.get("keys")
        ),
    ))

    return registry

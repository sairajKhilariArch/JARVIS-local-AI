"""
The allowlist of computer-control tools, and the only way to run one.

A tool has a fixed name, fixed argument names and fixed argument kinds. The
language model can ask for one of these tools, but it can never add a tool,
change an argument type or run code. Every call is checked here first.
"""

from dataclasses import dataclass, field
from typing import Callable

from computer_control.control_errors import ControlError
from computer_control.keyboard import KeyboardControl
from computer_control.mouse import MouseControl, parse_button
from computer_control.ocr import OcrEngine
from computer_control.screen import ScreenCapture


class ToolError(Exception):
    """A tool name or a tool argument is not allowed."""


class NeedsConfirmation(Exception):
    """A risky tool call waits for the word 'confirm'."""

    def __init__(self, question, name, arguments):
        super().__init__(question)
        self.question = str(question)
        self.name = name
        self.arguments = dict(arguments)


KINDS = ("int", "str", "bool", "button", "keys")


def convert_argument(name, value, kind):
    """One checked argument value, or ToolError."""

    if kind == "int":
        if isinstance(value, bool):
            raise ToolError(f"Please give a number for {name}.")

        if isinstance(value, int):
            return value

        if isinstance(value, float) and value.is_integer():
            return int(value)

        text = str(value or "").strip()

        if not text or len(text) > 6:
            raise ToolError(f"Please give a number for {name}.")

        try:
            return int(text)
        except ValueError:
            raise ToolError(f"Please give a number for {name}.") from None

    if kind == "bool":
        if isinstance(value, bool):
            return value

        if str(value).strip().lower() in {"true", "yes", "1"}:
            return True

        if str(value).strip().lower() in {"false", "no", "0"}:
            return False

        raise ToolError(f"Please give true or false for {name}.")

    if kind == "button":
        try:
            return parse_button(value)
        except ControlError as error:
            raise ToolError(str(error)) from error

    if kind == "keys":
        if isinstance(value, str):
            return value

        if isinstance(value, (list, tuple)) and all(
            isinstance(item, str) for item in value
        ):
            return list(value)

        raise ToolError(f"Please give key names for {name}.")

    if isinstance(value, str):
        return value

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)

    raise ToolError(f"Please give text for {name}.")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict = field(default_factory=dict)
    required: tuple = ()
    handler: Callable = None
    question: str = "I need one more detail for that."
    guard: Callable = None

    def usage(self):
        parts = []

        for name, kind in self.parameters.items():
            suffix = "" if name in self.required else "?"

            parts.append(f"{name}:{kind}{suffix}")

        return f"{self.name}({', '.join(parts)})"


class ToolRegistry:
    """Registered tools only. A name outside the registry never runs."""

    def __init__(self):
        self._tools = {}

    # ------------------------------------------------------------------

    def register(self, spec):
        if not isinstance(spec, ToolSpec):
            raise ToolError("A tool needs a name and a handler.")

        self._tools[spec.name] = spec

        return spec

    def names(self):
        return tuple(sorted(self._tools))

    def tools(self):
        return tuple(self._tools[name] for name in self.names())

    def get(self, name):
        spec = self._tools.get(str(name or "").strip())

        if spec is None:
            raise ToolError(f"I do not have a tool called '{name}'.")

        return spec

    def describe(self):
        """Text for the model: one tool per line, with argument names."""

        lines = []

        for spec in self.tools():
            lines.append(f"- {spec.usage()}: {spec.description}")

        return "\n".join(lines)

    # ------------------------------------------------------------------

    def validate(self, name, arguments):
        """(spec, checked arguments), or ToolError."""

        spec = self.get(name)

        if arguments is None:
            arguments = {}

        if not isinstance(arguments, dict):
            raise ToolError("The tool arguments must be a JSON object.")

        checked = {}

        for key, value in arguments.items():
            if key not in spec.parameters:
                raise ToolError(
                    f"'{key}' is not an argument of {spec.name}."
                )

            checked[key] = convert_argument(
                key, value, spec.parameters[key]
            )

        missing = [name for name in spec.required if name not in checked]

        if missing:
            raise ToolError(spec.question)

        return spec, checked

    def execute(self, name, arguments=None, confirmed=False):
        """Run one checked call. Returns (spec, result dict)."""

        spec, checked = self.validate(name, arguments)

        if spec.guard is not None:
            question = spec.guard(checked)

            if question and not confirmed:
                raise NeedsConfirmation(question, spec.name, checked)

        try:
            result = spec.handler(**checked)
        except TypeError as error:
            raise ToolError("That tool call is not complete.") from error

        if not isinstance(result, dict):
            result = {"message": str(result)}

        return spec, result


# ----------------------------------------------------------------------
# building the standard registry
# ----------------------------------------------------------------------


def hotkey_guard(keyboard):
    """Ask before a shortcut that can close a window or lock the computer."""

    def guard(arguments):

        keys = arguments.get("keys")

        try:
            if keyboard.needs_confirmation(keys):
                readable = " plus ".join(
                    str(part).strip() for part in (
                        keys if isinstance(keys, (list, tuple))
                        else str(keys).replace("+", " ").split()
                    )
                )

                return (
                    f"The shortcut {readable} can close a window or lock the "
                    "computer. Say confirm to run it."
                )
        except ControlError as error:
            raise ToolError(str(error)) from error

        return None

    return guard


def default_registry(
    mouse=None,
    keyboard=None,
    screen=None,
    ocr=None,
    registry=None,
):
    """The standard tool set: mouse, keyboard, screen and OCR."""

    mouse = mouse if mouse is not None else MouseControl()
    keyboard = keyboard if keyboard is not None else KeyboardControl()
    screen = screen if screen is not None else ScreenCapture()
    ocr = ocr if ocr is not None else OcrEngine()
    registry = registry if registry is not None else ToolRegistry()

    def move_mouse(x, y):
        point = mouse.move(x, y)
        return {
            "message": f"Moved the mouse to {point[0]}, {point[1]}.",
            "data": {"x": point[0], "y": point[1]},
        }

    def click_mouse(x=None, y=None, button="left", clicks=1):
        point_x, point_y, name, count = mouse.click(
            x, y, button=button, clicks=clicks
        )

        if count == 2:
            action = f"Double-clicked the {name} mouse button"
        elif count > 2:
            action = f"Clicked the {name} mouse button {count} times"
        else:
            action = f"Clicked the {name} mouse button"

        return {
            "message": f"{action} at {point_x}, {point_y}.",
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

    def scroll(direction="down", amount=None):
        name = str(direction or "down").strip().lower()

        if name in {"up", "above", "forward"}:
            steps = mouse.scroll_up(amount)
            message = f"Scrolled up {abs(steps)} steps."
        elif name in {"down", "below", "back"}:
            steps = mouse.scroll_down(amount)
            message = f"Scrolled down {abs(steps)} steps."
        else:
            raise ToolError("Say scroll up or scroll down.")

        return {"message": message, "data": {"steps": abs(steps)}}

    def move_mouse_to_corner(corner):
        point_x, point_y = mouse.point_for_corner(corner)
        point = mouse.move(point_x, point_y)

        return {
            "message": (
                f"Moved the mouse to the {str(corner).strip()} "
                f"at {point[0]}, {point[1]}."
            ),
            "data": {"x": point[0], "y": point[1]},
        }

    def mouse_position():
        x, y = mouse.position()
        return {
            "message": f"The mouse is at {x}, {y}.",
            "data": {"x": x, "y": y},
        }

    def screen_size():
        width, height = mouse.screen_size()
        return {
            "message": f"The screen is {width} by {height} pixels.",
            "data": {"width": width, "height": height},
        }

    def type_text(text):
        value = keyboard.type_text(text)
        preview = value if len(value) <= 60 else value[:57] + "..."

        return {
            "message": f"Typed: {preview}",
            "data": {"chars": len(value)},
        }

    def press_key(key):
        name = keyboard.press(key)
        return {
            "message": f"Pressed {name}.",
            "data": {"key": name},
        }

    def hotkey(keys):
        names = keyboard.hotkey(keys)
        return {
            "message": "Pressed " + " plus ".join(names) + ".",
            "data": {"keys": list(names)},
        }

    def read_screen(all_screens=False):
        capture = None

        try:
            capture = screen.capture(all_screens=all_screens)
            text = ocr.read(capture)
        finally:
            if capture is not None:
                screen.discard(capture)

        return {
            "message": "I read the screen.",
            "data": {"text": text},
        }

    registry.register(ToolSpec(
        name="move_mouse",
        description="Move the mouse pointer to screen coordinates.",
        parameters={"x": "int", "y": "int"},
        required=("x", "y"),
        handler=move_mouse,
        question="Which screen position should the mouse move to? Say the "
                 "numbers, for example 500, 300.",
    ))

    registry.register(ToolSpec(
        name="move_mouse_to_corner",
        description="Move the mouse pointer to a screen corner or to the "
                    "middle of the screen. Corner values: top right, top "
                    "left, bottom right, bottom left, center.",
        parameters={"corner": "str"},
        required=("corner",),
        handler=move_mouse_to_corner,
        question="Which corner should the mouse move to?",
    ))

    registry.register(ToolSpec(
        name="click_mouse",
        description="Click a mouse button, here or at screen coordinates.",
        parameters={
            "x": "int",
            "y": "int",
            "button": "button",
            "clicks": "int",
        },
        handler=click_mouse,
    ))

    registry.register(ToolSpec(
        name="drag_mouse",
        description="Drag the mouse from its current position to screen "
                    "coordinates, holding a mouse button.",
        parameters={"x": "int", "y": "int", "button": "button"},
        required=("x", "y"),
        handler=drag_mouse,
    ))

    registry.register(ToolSpec(
        name="scroll",
        description="Scroll the page up or down.",
        parameters={"direction": "str", "amount": "int"},
        handler=scroll,
        question="Should I scroll up or down?",
    ))

    registry.register(ToolSpec(
        name="mouse_position",
        description="Read the current mouse position.",
        handler=mouse_position,
    ))

    registry.register(ToolSpec(
        name="screen_size",
        description="Read the screen width and height in pixels.",
        handler=screen_size,
    ))

    registry.register(ToolSpec(
        name="type_text",
        description="Type text into the focused window.",
        parameters={"text": "str"},
        required=("text",),
        handler=type_text,
        question="What text should I type?",
    ))

    registry.register(ToolSpec(
        name="press_key",
        description="Press one keyboard key.",
        parameters={"key": "str"},
        required=("key",),
        handler=press_key,
        question="Which key should I press?",
    ))

    registry.register(ToolSpec(
        name="hotkey",
        description="Press a keyboard shortcut, such as ctrl plus c.",
        parameters={"keys": "keys"},
        required=("keys",),
        handler=hotkey,
        question="Which shortcut should I press?",
        guard=hotkey_guard(keyboard),
    ))

    registry.register(ToolSpec(
        name="read_screen",
        description="Capture the screen, read its text with OCR and return "
                    "that text.",
        parameters={"all_screens": "bool"},
        handler=read_screen,
    ))

    return registry

"""
Real mouse control for JARVIS.

The Windows call itself is behind a small backend, so the tests can use a
fake mouse. Coordinates are checked against the real screen size before any
Windows call is made.

Safety notes:

- PyAutoGUI's corner failsafe is turned off, because "move the mouse to the
  top-right corner" is an explicit and expected command.
- Nothing here takes an argument from the language model without validation.
"""

from computer_control.control_errors import ControlError, ControlUnavailable
from config.settings import Settings


CLICK_BUTTONS = ("left", "right", "middle")

COORDINATE_MESSAGE = (
    "Please give a screen position with numbers, for example 500, 300."
)

OFF_SCREEN_MESSAGE = (
    "That position is off the screen. The screen is {width} by {height} "
    "pixels."
)


def parse_number(value, name="position"):
    """`value` as a whole number, or ControlError."""

    if isinstance(value, bool):
        raise ControlError(f"Please give a number for the {name}.")

    if isinstance(value, int):
        return value

    if isinstance(value, float) and value.is_integer():
        return int(value)

    text = str(value if value is not None else "").strip()

    if not text or len(text) > 6:
        raise ControlError(COORDINATE_MESSAGE)

    try:
        return int(text)
    except ValueError:
        raise ControlError(COORDINATE_MESSAGE) from None


def parse_button(value):
    """A PyAutoGUI mouse button name, or ControlError."""

    button = str(value or "left").strip().lower()

    aliases = {
        "primary": "left",
        "secondary": "right",
        "middle": "middle",
        "centre": "middle",
        "center": "middle",
    }

    button = aliases.get(button, button)

    if button not in CLICK_BUTTONS:
        raise ControlError(
            "I can click the left, right or middle mouse button."
        )

    return button


class PyAutoGuiBackend:
    """The real Windows mouse, through PyAutoGUI."""

    def __init__(self):
        try:
            import pyautogui
        except Exception as error:  # pragma: no cover - needs a real desktop
            raise ControlUnavailable(
                "Mouse control needs the PyAutoGUI library. Install it with "
                "'pip install pyautogui'."
            ) from error

        # A corner move is a normal command here, so the corner failsafe
        # would block it.
        pyautogui.FAILSAFE = False
        pyautogui.PAUSE = 0.05

        self._gui = pyautogui

    def size(self):
        width, height = self._gui.size()

        return int(width), int(height)

    def position(self):
        x, y = self._gui.position()

        return int(x), int(y)

    def move_to(self, x, y):
        self._gui.moveTo(x, y, duration=0.2)

    def click(self, x, y, button="left", clicks=1):
        self._gui.click(x=x, y=y, button=button, clicks=clicks)

    def drag_to(self, x, y, button="left"):
        self._gui.dragTo(x, y, duration=0.4, button=button)

    def scroll(self, amount):
        self._gui.scroll(int(amount))


class MouseControl:
    """Validated mouse actions on top of a backend."""

    def __init__(self, backend=None, scroll_amount=None):

        self._backend = backend
        self.scroll_amount = (
            scroll_amount
            if scroll_amount is not None
            else Settings.CONTROL_SCROLL_AMOUNT
        )

    @property
    def backend(self):
        if self._backend is None:
            self._backend = PyAutoGuiBackend()

        return self._backend

    # ------------------------------------------------------------------
    # reading
    # ------------------------------------------------------------------

    def screen_size(self):
        width, height = self.backend.size()

        return int(width), int(height)

    def position(self):
        x, y = self.backend.position()

        return int(x), int(y)

    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------

    def check_point(self, x, y):
        """(x, y) inside the screen, or ControlError."""

        point_x = parse_number(x, "horizontal position")
        point_y = parse_number(y, "vertical position")
        width, height = self.screen_size()

        if not (0 <= point_x < width and 0 <= point_y < height):
            raise ControlError(
                OFF_SCREEN_MESSAGE.format(width=width, height=height)
            )

        return point_x, point_y

    def point_for_corner(self, corner):
        """The screen point of 'top right', 'center' and the other corners."""

        width, height = self.screen_size()
        name = str(corner or "").strip().lower().replace("-", " ")
        name = " ".join(name.split())

        points = {
            "top left": (0, 0),
            "top right": (width - 1, 0),
            "bottom left": (0, height - 1),
            "bottom right": (width - 1, height - 1),
            "center": (width // 2, height // 2),
            "centre": (width // 2, height // 2),
            "middle": (width // 2, height // 2),
            "middle of the screen": (width // 2, height // 2),
            "center of the screen": (width // 2, height // 2),
        }

        point = points.get(name)

        if point is None:
            raise ControlError(
                "Say a corner such as top right, top left, bottom right or "
                "bottom left, or give numbers such as 500, 300."
            )

        return point

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------

    def move(self, x, y):
        point_x, point_y = self.check_point(x, y)
        self.backend.move_to(point_x, point_y)

        return point_x, point_y

    def click(self, x=None, y=None, button="left", clicks=1):
        """Click at (x, y), or at the current position when x is None."""

        name = parse_button(button)

        if x is None or y is None:
            point_x, point_y = self.position()
        else:
            point_x, point_y = self.check_point(x, y)

        count = parse_number(clicks, "number of clicks")

        if count < 1 or count > 3:
            raise ControlError("I can click one, two or three times.")

        self.backend.click(point_x, point_y, button=name, clicks=count)

        return point_x, point_y, name, count

    def double_click(self, x=None, y=None, button="left"):
        return self.click(x, y, button=button, clicks=2)

    def drag(self, x, y, button="left"):
        """Drag from the current position to (x, y) with one button."""

        name = parse_button(button)
        point_x, point_y = self.check_point(x, y)
        start_x, start_y = self.position()

        if (point_x, point_y) == (start_x, start_y):
            raise ControlError(
                "The mouse is already at that position. Move it first."
            )

        self.backend.drag_to(point_x, point_y, button=name)

        return (start_x, start_y), (point_x, point_y), name

    def scroll(self, amount=None):
        """Positive scrolls up, negative scrolls down."""

        if amount is None:
            amount = self.scroll_amount

        steps = parse_number(amount, "scroll amount")

        if steps == 0:
            raise ControlError("Please give a scroll direction, up or down.")

        if abs(steps) > 20:
            raise ControlError("I can scroll up to 20 steps at a time.")

        self.backend.scroll(steps)

        return steps

    def scroll_up(self, amount=None):
        steps = self.scroll(amount if amount is not None else abs(self.scroll_amount))

        return steps

    def scroll_down(self, amount=None):
        steps = self.scroll(
            -abs(amount if amount is not None else self.scroll_amount)
        )

        return steps

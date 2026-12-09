"""
Validation and percentage maths for volume and brightness.

Everything here is independent of the operating system: it only decides what
a safe value is, and how far an increase or decrease should land.
"""

from computer_control.system_hardware import (
    SystemControlError,
    create_brightness_backend,
    create_volume_backend,
)
from config.settings import Settings


PERCENTAGE_MESSAGE = "Please give a percentage between 0 and 100."
AMOUNT_MESSAGE = "Please give an amount between 1 and 100 percent."


def validate_percentage(value):
    """`value` as an int from 0 to 100, or SystemControlError."""

    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise SystemControlError(PERCENTAGE_MESSAGE)

    if number < 0 or number > 100:
        raise SystemControlError(PERCENTAGE_MESSAGE)

    return number


def validate_amount(value):
    """How much to add or remove: an int from -100 to -1, or 1 to 100."""

    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise SystemControlError(AMOUNT_MESSAGE)

    if abs(number) < 1 or abs(number) > 100:
        raise SystemControlError(AMOUNT_MESSAGE)

    return number


def clamp_percentage(value):
    """Keep a calculated level inside 0-100."""

    return max(0, min(100, int(value)))


class SystemControl:
    """Safe volume and brightness changes on top of the backends."""

    def __init__(
        self,
        volume=None,
        brightness=None,
        volume_step=None,
        brightness_step=None,
    ):

        self.volume_backend = (
            volume if volume is not None else create_volume_backend()
        )
        self.brightness_backend = (
            brightness
            if brightness is not None
            else create_brightness_backend()
        )

        self.volume_step = (
            volume_step
            if volume_step is not None
            else Settings.VOLUME_STEP
        )
        self.brightness_step = (
            brightness_step
            if brightness_step is not None
            else Settings.BRIGHTNESS_STEP
        )

    # ------------------------------------------------------------------
    # volume
    # ------------------------------------------------------------------

    def volume(self):
        return self.volume_backend.level()

    def is_muted(self):
        return self.volume_backend.muted()

    def set_volume(self, value):
        """Set an exact percentage and return it."""

        level = validate_percentage(value)
        self.volume_backend.set_level(level)

        return level

    def change_volume(self, delta):
        """Add (or subtract) `delta` percent, staying inside 0-100."""

        step = validate_amount(delta)
        current = self.volume()
        target = clamp_percentage(current + step)
        self.volume_backend.set_level(target)

        return target

    def mute(self):
        self.volume_backend.set_muted(True)

    def unmute(self):
        self.volume_backend.set_muted(False)

    # ------------------------------------------------------------------
    # brightness
    # ------------------------------------------------------------------

    def brightness(self):
        return self.brightness_backend.level()

    def set_brightness(self, value):
        """Set an exact percentage and return it."""

        level = validate_percentage(value)
        self.brightness_backend.set_level(level)

        return level

    def change_brightness(self, delta):
        """Add (or subtract) `delta` percent, staying inside 0-100."""

        step = validate_amount(delta)
        current = self.brightness()
        target = clamp_percentage(current + step)
        self.brightness_backend.set_level(target)

        return target

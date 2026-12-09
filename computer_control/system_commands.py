"""
Natural-language volume and brightness commands.

Parsing and replies only. The hardware work happens in
computer_control.system_control, and nothing here runs commands produced by
the language model.
"""

import re

from computer_control.system_control import (
    PERCENTAGE_MESSAGE,
    SystemControl,
    validate_percentage,
)
from computer_control.system_hardware import SystemControlError


PERCENT = r"(?P<value>[^.!?]+?)"


VOLUME_GET = (
    re.compile(
        r"^(?:what(?:'s| is)|tell\s+me|check)\s+(?:the\s+|my\s+)?"
        r"(?:system\s+|speaker\s+)?volume(?:\s+level)?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^how\s+loud\s+is\s+(?:the\s+|it|my\s+)?"
        r"(?:volume|audio|sound)?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:the\s+|my\s+)?(?:system\s+)?volume\s+level\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

VOLUME_CHANGE = (
    re.compile(
        r"^(?:turn\s+)?(?:the\s+|my\s+)?(?:system\s+|speaker\s+)?"
        r"(?:volume|sound|audio)\s+"
        r"(?P<direction>up|down|louder|quieter|higher|lower)"
        r"(?:\s+by\s+" + PERCENT + r")?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:turn\s+)?(?P<direction>up|down)\s+(?:the\s+|my\s+)?"
        r"(?:volume|sound|audio)(?:\s+by\s+" + PERCENT + r")?"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?P<direction>increase|raise|decrease|lower|reduce)\s+"
        r"(?:the\s+|my\s+)?(?:volume|sound|audio)"
        r"(?:\s+by\s+" + PERCENT + r")?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^make\s+(?:it|the\s+volume)\s+"
        r"(?P<direction>louder|quieter)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

VOLUME_SET = (
    re.compile(
        r"^(?:set|change|put|turn)\s+(?:the\s+|my\s+)?"
        r"(?:system\s+|speaker\s+)?volume\s+(?:to|at)\s+"
        + PERCENT + r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:set|change)\s+(?:the\s+|my\s+)?volume\s+"
        + PERCENT + r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:the\s+)?volume\s+(?:to|at)\s+" + PERCENT + r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

MUTE = (
    re.compile(
        r"^(?:mute|silence)\s+(?:the\s+|my\s+)?(?:system\s+)?"
        r"(?:volume|audio|sound)\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(r"^(?:mute|silence)(?:\s+it)?\s*[.!?]*$", re.IGNORECASE),
    re.compile(
        r"^turn\s+off\s+(?:the\s+|my\s+)?(?:sound|audio|volume)"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

UNMUTE = (
    re.compile(
        r"^(?:unmute|un-mute)\s*(?:the\s+|my\s+)?(?:system\s+)?"
        r"(?:volume|audio|sound)?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^turn\s+(?:the\s+|my\s+)?(?:sound|audio|volume)\s+"
        r"back\s+on\s*[.!?]*$",
        re.IGNORECASE,
    ),
)


BRIGHTNESS_GET = (
    re.compile(
        r"^(?:what(?:'s| is)|tell\s+me|check)\s+(?:the\s+)?"
        r"(?:screen\s+|display\s+)?brightness(?:\s+level)?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^how\s+bright\s+is\s+(?:the\s+|my\s+)?"
        r"(?:screen|display|it)?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:the\s+)?(?:screen\s+|display\s+)?brightness\s+level"
        r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

BRIGHTNESS_CHANGE = (
    re.compile(
        r"^(?:turn\s+)?(?:the\s+)?(?:screen\s+|display\s+)?brightness\s+"
        r"(?P<direction>up|down|higher|lower)"
        r"(?:\s+by\s+" + PERCENT + r")?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?P<direction>increase|raise|decrease|lower|reduce)\s+"
        r"(?:the\s+)?(?:screen\s+|display\s+)?brightness"
        r"(?:\s+by\s+" + PERCENT + r")?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?P<direction>brighten|dim)\s+(?:the\s+)?(?:screen|display)"
        r"(?:\s+by\s+" + PERCENT + r")?\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^make\s+(?:the\s+)?(?:screen|display|it)\s+"
        r"(?P<direction>brighter|dimmer|darker)\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

BRIGHTNESS_SET = (
    re.compile(
        r"^(?:set|change|put)\s+(?:the\s+)?(?:screen\s+|display\s+)?"
        r"brightness\s+(?:to|at)\s+" + PERCENT + r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:set|change)\s+(?:the\s+)?(?:screen\s+|display\s+)?"
        r"brightness\s+" + PERCENT + r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:the\s+)?brightness\s+(?:to|at)\s+" + PERCENT
        + r"\s*[.!?]*$",
        re.IGNORECASE,
    ),
)


UP_WORDS = frozenset((
    "up", "louder", "higher", "increase", "raise",
    "brighter", "brighten",
))

DOWN_WORDS = frozenset((
    "down", "quieter", "lower", "decrease", "reduce",
    "dimmer", "darker", "dim",
))

NUMBER_WORDS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
    "one hundred": 100,
    "full": 100,
    "maximum": 100,
    "max": 100,
    "half": 50,
}


def parse_amount(text):
    """'40 percent' / 'forty percent' / '40%' -> 40, or None."""

    cleaned = str(text or "").strip().lower()
    cleaned = re.sub(r"(?:%|percent|per\s+cent)", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .!?")

    if cleaned in NUMBER_WORDS:
        return NUMBER_WORDS[cleaned]

    if cleaned.isdigit():
        return int(cleaned)

    # "twenty five" -> 25
    words = cleaned.split()

    if len(words) > 1:
        total = 0

        for word in words:
            if word not in NUMBER_WORDS:
                return None

            total += NUMBER_WORDS[word]

        if 0 <= total <= 100:
            return total

    return None


def _command(patterns, message, action, **extra):

    for pattern in patterns:
        match = pattern.match(message)

        if match is not None:

            command = {"action": action}
            command.update(extra)

            if "value" in pattern.groupindex:
                command["value"] = parse_amount(match.group("value"))

            if "direction" in pattern.groupindex:
                direction = match.group("direction").lower()
                step = 1 if direction in UP_WORDS else -1
                command["direction"] = step

                amount = (
                    parse_amount(match.group("value"))
                    if "value" in pattern.groupindex
                    else None
                )

                if amount is not None:
                    command["amount"] = amount

            return command

    return None


def parse_system_command(text):
    """A volume or brightness command, or None for anything else."""

    message = str(text or "").strip()

    if not message:
        return None

    checks = (
        (VOLUME_GET, "volume_get"),
        (BRIGHTNESS_GET, "brightness_get"),
        (MUTE, "volume_mute"),
        (UNMUTE, "volume_unmute"),
        (VOLUME_CHANGE, "volume_change"),
        (BRIGHTNESS_CHANGE, "brightness_change"),
        (VOLUME_SET, "volume_set"),
        (BRIGHTNESS_SET, "brightness_set"),
    )

    for patterns, action in checks:
        command = _command(patterns, message, action)

        if command is not None:
            return command

    return None


class SystemController:

    def __init__(self, system=None):

        self.system = system if system is not None else SystemControl()

    def handle(self, text):
        """Reply to a volume or brightness command, or None."""

        message = str(text or "").strip()

        if not message:
            return None

        command = parse_system_command(message)

        if command is None:
            return None

        try:
            return self._dispatch(command)
        except SystemControlError as error:
            return str(error)

    # ------------------------------------------------------------------

    def _dispatch(self, command):

        action = command["action"]

        if action == "volume_get":
            return self._volume_reply()

        if action == "volume_set":
            level = self._value(command)

            if level is None:
                return PERCENTAGE_MESSAGE

            self.system.set_volume(level)

            return f"Volume set to {level} percent."

        if action == "volume_change":
            target = self.system.change_volume(
                self._signed_change(command, self.system.volume_step)
            )

            return f"Volume is now {target} percent."

        if action == "volume_mute":
            self.system.mute()

            return "Muted the audio."

        if action == "volume_unmute":
            self.system.unmute()

            return "Unmuted the audio."

        if action == "brightness_get":
            return self._brightness_reply()

        if action == "brightness_set":
            level = self._value(command)

            if level is None:
                return PERCENTAGE_MESSAGE

            self.system.set_brightness(level)

            return f"Brightness set to {level} percent."

        if action == "brightness_change":
            target = self.system.change_brightness(
                self._signed_change(command, self.system.brightness_step)
            )

            return f"Brightness is now {target} percent."

        return None

    # ------------------------------------------------------------------

    @staticmethod
    def _value(command):
        """The requested percentage, or None when it was not a number."""

        value = command.get("value")

        if value is None:
            return None

        try:
            return validate_percentage(value)
        except SystemControlError:
            return None

    @staticmethod
    def _signed_change(command, default_step):
        """How far to move, with the direction applied."""

        amount = command.get("amount")
        direction = command.get("direction", 1)

        if amount is None:
            return direction * default_step

        return direction * amount

    def _volume_reply(self):

        level = self.system.volume()

        if self.system.is_muted():
            return f"The volume is at {level} percent and muted."

        return f"The volume is at {level} percent."

    def _brightness_reply(self):

        return f"The screen brightness is at {self.system.brightness()} percent."

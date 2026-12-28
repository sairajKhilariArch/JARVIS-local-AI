"""
Natural-language computer control for JARVIS.

Three ways a request becomes a real Windows action:

1. A direct command ("move the mouse to 500, 300") is read by rules here.
   This is fast, works without the language model, and is fully predictable.
2. A looser request ("put the pointer in the top corner") may be given to
   the local model, which must answer with one registered tool name and
   checked arguments.
3. A question about the screen ("what error is displayed?") captures one
   picture, reads its text with OCR, and sends only that text to the model.

The model never runs code, shell commands or PowerShell. It can only name a
tool from computer_control.tools, and every argument is checked before use.
"""

import json
import re
import time

from computer_control.control_errors import (
    ControlError,
    ControlUnavailable,
    OcrUnavailable,
)
from computer_control.file_commands import AFFIRMATIVE, NEGATIVE
from computer_control.keyboard import KeyboardControl
from computer_control.mouse import MouseControl
from computer_control.ocr import OCR_UNAVAILABLE, OcrEngine
from computer_control.screen import ScreenCapture
from computer_control.tools import (
    NeedsConfirmation,
    ToolError,
    default_registry,
)

from config.settings import Settings


CAPABILITY_REPLY = (
    "Yes. I can move the mouse, click, double-click, scroll, type text, "
    "press keys and use shortcuts. I can also take one picture of the "
    "screen and read its text with OCR. Try: move the mouse to 500, 300. "
    "Or: what is on my screen?"
)

CLARIFICATION = (
    "I can move the mouse, click, scroll, type text, press keys and read "
    "the screen. Tell me the action and the detail, for example: move the "
    "mouse to 500, 300."
)

NO_MODEL_ANSWER = (
    "I can do that, but I did not understand the detail. Please give the "
    "numbers or the text, for example: move the mouse to 500, 300."
)

UNSAFE = (
    "I did not do that. I only run the registered computer-control tools, "
    "and I never run code or shell commands."
)

# A model reply that says no capture happened, after OCR already succeeded,
# contradicts the real tool result. Such a reply is replaced with the OCR text.
SCREEN_CAPABILITY_OCR = (
    "Yes, with your permission. I can take one screenshot, read the "
    "visible text with OCR, and delete the picture. OCR reads text only: "
    "without a loaded local vision model I cannot see pictures, colours "
    "or layout. Say what is on my screen to start."
)

SCREEN_CAPABILITY_NO_OCR = (
    "I can take one screenshot only after you confirm, but OCR is not "
    "available, so I cannot read the text. Install Tesseract and "
    "pytesseract. Without a loaded local vision model I also cannot see "
    "pictures or layout."
)

SCREEN_CAPABILITY_OFF = "Screen access is turned off in the settings."

SCREEN_DENIAL_PHRASES = (
    "did not capture",
    "didn't capture",
    "no capture",
    "was not captured",
    "wasn't captured",
    "no screenshot",
    "did not take a screenshot",
    "didn't take a screenshot",
    "did not take a picture",
    "could not capture",
    "cannot see your screen",
    "can't see your screen",
    "cannot see the screen",
    "can't see the screen",
    "unable to see your screen",
    "no vision model",
)


def denies_screen_read(reply):
    """True when a reply wrongly says the screen was not read."""

    lowered = str(reply or "").lower()

    return any(phrase in lowered for phrase in SCREEN_DENIAL_PHRASES)


# ----------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------


NAME_PREFIX = re.compile(
    r"^(?:hey\s+|ok\s+|okay\s+|hi\s+)?jarvis\b[\s,:.!-]*",
    re.IGNORECASE,
)


POLITE_PREFIX = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?"
    r"|please\s+|kindly\s+|i\s+want\s+you\s+to\s+"
    r"|i\s+need\s+you\s+to\s+)+\s*",
    re.IGNORECASE,
)

CORNER_WORD_MAP = {
    "upper": "top",
    "lower": "bottom",
    "centre": "center",
    "middle": "center",
    "top": "top",
    "bottom": "bottom",
    "left": "left",
    "right": "right",
    "center": "center",
}


def strip_name(text):
    """'Jarvis, move the mouse' -> 'move the mouse'."""

    return NAME_PREFIX.sub("", str(text or "").strip())


def strip_polite(text):
    """'Can you move the mouse' -> 'move the mouse'."""

    return POLITE_PREFIX.sub("", str(text or "").strip()).strip()


def normalize_corner(value):
    """'right bottom corner' / 'lower-right' -> 'bottom right'."""

    words = str(value or "").lower().replace("-", " ").split()
    words = [
        CORNER_WORD_MAP.get(word, word) for word in words
        if word not in ("corner", "of", "the", "screen")
    ]

    if "center" in words:
        return "center"

    vertical = next(
        (word for word in words if word in ("top", "bottom")), None
    )
    horizontal = next(
        (word for word in words if word in ("left", "right")), None
    )

    if vertical and horizontal:
        return f"{vertical} {horizontal}"

    return None


def _clean(message):
    return " ".join(str(message or "").strip().split())


def _sentence(message):
    """Message without the final punctuation, for pattern matching."""

    return re.sub(r"[.!?\s]+$", "", _clean(message))


def _direction(name):
    value = name.lower()

    if value in {"up", "above", "forward", "top"}:
        return "up"

    return "down"


# ----------------------------------------------------------------------
# the rules
# ----------------------------------------------------------------------

POINT = r"(?P<x>\d{1,5})\s*(?:,|and|by)?\s*(?P<y>\d{1,5})"

MOVE = (
    re.compile(
        r"^(?:move|put|place|take|bring|send)\s+(?:the\s+|my\s+)?"
        r"(?:mouse|mouse\s+(?:pointer|cursor)|cursor|pointer|arrow)"
        r"\s+(?:to|into|in|at)\s+(?:the\s+)?"
                    r"(?P<corner>(?:top|bottom|upper|lower|left|right|"
            r"cent(?:er|re)|middle)"
            r"(?:[\s-]+(?:top|bottom|upper|lower|left|right|"
            r"cent(?:er|re)))*)"
            r"(?:\s+corner)?(?:\s+of\s+(?:the\s+)?screen)?\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:move|put|place|take|bring|send)\s+(?:the\s+|my\s+)?"
        r"(?:mouse|mouse\s+(?:pointer|cursor)|cursor|pointer|arrow)?\s*"
        r"(?:to|into|in|at)\s+(?:the\s+)?"
                    r"(?P<corner>(?:top|bottom|upper|lower|left|right|"
            r"cent(?:er|re)|middle)"
            r"(?:[\s-]+(?:top|bottom|upper|lower|left|right|"
            r"cent(?:er|re)))*)"
            r"(?:\s+of\s+(?:the\s+)?screen)?\s*"
            r"(?:corner)?\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:move|put|place|take|bring|send)\s+(?:the\s+|my\s+)?"
        r"(?:mouse|mouse\s+(?:pointer|cursor)|cursor|pointer|arrow)"
        r"\s+(?:to|into|in|at)\s+(?:the\s+)?"
        r"(?:position|coordinates?|point)?\s*" + POINT + r"\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:move|put|place|take|bring|send)\s+"
        r"(?:the\s+|my\s+)?(?:mouse\s+)?(?:cursor|pointer|mouse)\s+"
        r"(?:to\s+)?(?:position|coordinates?|point)\s+" + POINT + r"\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:move|go|jump)\s+(?:the\s+|my\s+)?(?:mouse|pointer|cursor)\s+"
        r"(?:to|at)\s+" + POINT + r"\s*$",
        re.IGNORECASE,
    ),
)

CORNER_WORDS = {
    "top right": "top right",
    "top-right": "top right",
    "topright": "top right",
    "top left": "top left",
    "top-left": "top left",
    "topleft": "top left",
    "bottom right": "bottom right",
    "bottom-right": "bottom right",
    "bottomright": "bottom right",
    "bottom left": "bottom left",
    "bottom-left": "bottom left",
    "bottomleft": "bottom left",
    "center": "center",
    "centre": "center",
    "middle": "center",
}

DRAG = (
    re.compile(
        r"^drag\s+(?:the\s+|my\s+)?(?:mouse|pointer|cursor|"
        r"mouse\s+pointer)\s+(?:to|into|at)\s+(?:the\s+)?"
        r"(?:position|coordinates?|point)?\s*" + POINT + r"\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^drag\s+(?:to|towards?)\s+(?:the\s+)?"
        r"(?:position|coordinates?|point)?\s*" + POINT + r"\s*$",
        re.IGNORECASE,
    ),
)

CLICK = (
    re.compile(
        r"^(?:(?P<button>left|right|middle)\s+)?"
        r"(?:(?P<clicks>double|triple|single)\s+)?"
        r"click(?:\s+(?:here|there|now))?"
        r"(?:\s+(?:at|on|in)\s+" + POINT + r")?\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:(?P<clicks>double|triple|single)\s+)?"
        r"(?:(?P<button>left|right|middle)\s+)?"
        r"click(?:\s+(?:here|there|now))?"
        r"(?:\s+(?:at|on|in)\s+" + POINT + r")?\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?P<button>left|right|middle)[\s-]+click\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

SCROLL = (
    re.compile(
        r"^(?:scroll|page)\s+(?P<direction>up|down|above|below|forward|back|"
        r"backward)(?:\s+(?:by\s+)?(?P<amount>\d{1,2}))?"
        r"(?:\s+(?:steps?|lines?|notches?|times?))?\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^scroll\s+(?:the\s+)?(?:page|window|screen)\s+"
        r"(?P<direction>up|down)(?:\s+(?:by\s+)?(?P<amount>\d{1,2}))?\s*$",
        re.IGNORECASE,
    ),
)

TYPE_IN_APP = re.compile(
    r"^(?:type|type\s+out|enter)\s+"
    r"(?:this\s+|the\s+|following\s+)?(?:text\s+|words?\s+)?"
    r"(?:\"(?P<quoted>[^\"]+)\"|(?P<text>.+?))\s+"
    r"(?:in|into|inside|on|to)\s+(?:the\s+|my\s+)?"
    r"(?P<app>[\w .+#&-]{1,60}?)\s*[.!?]*$",
    re.IGNORECASE,
)

TYPE = (
    re.compile(
        r"^(?:type|type\s+out|enter)\s+(?:this\s+|the\s+|following\s+)?"
        r"(?:text\s+|words?\s+)?(?:\"(?P<quoted>[^\"]+)\"|(?P<text>.+))$",
        re.IGNORECASE,
    ),
)

# Named UI controls: "click the save button in notepad", "type hello in the
# name field in notepad", "list controls in notepad", "get screen state".
CONTROL_TYPE_WORDS = {
    "button": "Button",
    "menu item": "MenuItem",
    "menu": "MenuItem",
    "tab": "TabItem",
    "check box": "CheckBox",
    "checkbox": "CheckBox",
    "radio button": "RadioButton",
    "link": "Hyperlink",
    "option": "ListItem",
    "list item": "ListItem",
    "text box": "Edit",
    "textbox": "Edit",
    "field": "Edit",
    "input": "Edit",
    "item": "ListItem",
}

CLICK_CONTROL = re.compile(
    r"^click\s+(?:on\s+)?(?:the\s+)?(?P<control>[\w .+#&'-]{1,60}?)\s+"
    r"(?P<type>button|menu\s+item|menu|tab|check\s*box|radio\s+button|"
    r"link|option|list\s+item|text\s*box|textbox|field|input|item)"
    r"(?:\s+(?:in|on|of)\s+(?:the\s+)?"
    r"(?P<app>[\w .+#&-]{1,60}?))?\s*$",
    re.IGNORECASE,
)

CLICK_CONTROL_IN_APP = re.compile(
    r"^click\s+(?:on\s+)?(?:the\s+)?(?P<control>[\w .+#&'-]{1,60}?)\s+"
    r"(?:in|on)\s+(?:the\s+)?(?P<app>[\w .+#&-]{1,60}?)\s*$",
    re.IGNORECASE,
)

TYPE_IN_CONTROL = re.compile(
    r"^(?:type|type\s+out|enter|write)\s+"
    r"(?:this\s+|the\s+|following\s+)?(?:text\s+|words?\s+)?"
    r"(?:\"(?P<quoted>[^\"]+)\"|(?P<text>.+?))\s+"
    r"(?:in(?:to)?|inside)\s+(?:the\s+|a\s+)?"
    r"(?P<control>.+?)\s+"
    r"(?P<type>field|text\s*box|textbox|input\s*box|input|edit\s*box|"
    r"box|control)"
    r"(?:\s+(?:in|on|of)\s+(?:the\s+)?"
    r"(?P<app>[\w .+#&-]{1,60}?))?\s*$",
    re.IGNORECASE,
)

LIST_CONTROLS = re.compile(
    r"^(?:list|show|get|what\s+are)\s+(?:me\s+)?(?:the\s+|all\s+)?"
    r"(?:ui\s+|app\s+)?controls?\s+(?:in|of|for|on)\s+(?:the\s+)?"
    r"(?P<app>[\w .+#&-]{1,60}?)\s*$",
    re.IGNORECASE,
)

SCREEN_STATE = re.compile(
    r"^(?:get|show|read|what(?:'s|\s+is))\s+(?:me\s+)?(?:the\s+)?"
    r"(?:current\s+)?screen\s+state\s*$",
    re.IGNORECASE,
)

PRESS = (
    re.compile(
        r"^(?:press|hit|tap|push)\s+(?:the\s+)?(?P<key>.+?)"
        r"(?:\s+key|\s+button)?\s*$",
        re.IGNORECASE,
    ),
)

SHORTCUTS = (
    (re.compile(
        r"^(?:copy|copy\s+the)\s+(?:selected\s+text|selection|this\s+text)$",
        re.IGNORECASE), "ctrl+c"),
    (re.compile(r"^(?:paste|paste\s+it|paste\s+the\s+text)$", re.IGNORECASE),
     "ctrl+v"),
    (re.compile(r"^cut\s+(?:the\s+)?(?:selected\s+text|selection)$",
                re.IGNORECASE), "ctrl+x"),
    (re.compile(r"^select\s+all(?:\s+the\s+text)?$", re.IGNORECASE), "ctrl+a"),
    (re.compile(r"^undo(?:\s+that|\s+my\s+last\s+change)?$", re.IGNORECASE),
     "ctrl+z"),
    (re.compile(r"^redo(?:\s+that)?$", re.IGNORECASE), "ctrl+y"),
    (re.compile(
        r"^(?:switch|change)\s+(?:between\s+)?windows$|"
        r"^switch\s+to\s+the\s+next\s+window$|^next\s+window$",
        re.IGNORECASE), "alt+tab"),
    (re.compile(
        r"^(?:show|go\s+to)\s+the\s+desktop$|"
        r"^(?:minimi[sz]e|hide)\s+all\s+(?:windows|applications)$",
        re.IGNORECASE), "win+d"),
    (re.compile(
        r"^close\s+(?:this|the\s+current)\s+window$", re.IGNORECASE),
     "alt+f4"),
)

POSITION_QUESTION = (
    re.compile(
        r"^(?:where\s+(?:is|are)\s+(?:the\s+|my\s+)?"
        r"(?:mouse|mouse\s+(?:pointer|cursor)|cursor|pointer)"
        r"(?:\s+(?:now|at\s+the\s+moment|right\s+now))?"
        r"|what(?:'s|\s+is)\s+(?:the\s+|my\s+)?(?:mouse\s+)?"
        r"(?:position|cursor\s+position|mouse\s+position)"
        r"(?:of\s+the\s+mouse)?"
        r"|read\s+(?:the\s+|my\s+)?(?:mouse\s+)?(?:position|cursor\s+position)"
        r"|tell\s+me\s+(?:the\s+|my\s+)?(?:mouse|cursor)\s+position)\s*$",
        re.IGNORECASE,
    ),
)

SIZE_QUESTION = (
    re.compile(
        r"^(?:what(?:'s|\s+is)\s+(?:the\s+|my\s+)?screen"
        r"(?:\s+(?:size|resolution|dimensions?))?"
        r"|how\s+big\s+is\s+(?:the\s+|my\s+)?screen"
        r"|(?:screen|display)\s+(?:size|resolution|dimensions?)"
        r"|what(?:'s|\s+is)\s+(?:the\s+|my\s+)?(?:screen\s+)?resolution)\s*$",
        re.IGNORECASE,
    ),
)

READ_SCREEN = (
    re.compile(
        r"^(?:what(?:'s|\s+is)\s+(?:on|showing\s+on)\s+(?:the\s+|my\s+)?"
        r"screen(?:\s+right\s+now|\s+now)?"
        r"|what\s+(?:can|do)\s+you\s+see(?:\s+on\s+(?:the\s+|my\s+)?screen)?"
        r"|read\s+(?:the\s+|my\s+)?screen"
        r"|read\s+(?:what(?:'s|\s+is)\s+on\s+)?(?:the\s+|my\s+)?screen"
        r"|(?:can|could)\s+you\s+(?:see|read)\s+(?:the\s+|my\s+)?screen\s*"
        r"(?:right\s+now|now)?"
        r"|(?:see|check)\s+(?:the\s+|my\s+)?screen\s*"
        r"(?:right\s+now|now)?"
        r"|(?:take|capture|grab)\s+(?:a\s+)?screenshot(?:\s+of\s+(?:the\s+|my\s+)?screen)?"
        r"|describe\s+(?:the\s+|my\s+)?screen"
        r"|what\s+does\s+(?:the\s+|my\s+)?screen\s+say)\s*$",
        re.IGNORECASE,
    ),
)

READ_CONTENT = (
    re.compile(
        r"^(?:read|check|look\s+at|examine|analyse|analyze)\s+"
        r"(?:the\s+|this\s+|my\s+)?(?P<what>.+)$",
        re.IGNORECASE,
    ),
)

ERROR_QUESTION = (
    re.compile(
        r"^(?:what|which)\s+(?:error|errors|message)\s+"
        r"(?:is|are)\s+(?:displayed|shown|on\s+(?:the\s+)?screen)"
        r"|what\s+error\s+(?:do\s+you\s+see|is\s+there)"
        r"|is\s+there\s+an?\s+error(?:\s+on\s+(?:the\s+)?screen)?"
        r"|read\s+(?:the\s+|this\s+)?(?:terminal|console)\s+output"
        r"|what\s+does\s+(?:the\s+|this\s+)?(?:terminal|console)\s+say"
        r"\s*$",
        re.IGNORECASE,
    ),
)

CAPABILITY = re.compile(
    r"^(?:can|could|are|do|will)\s+you\s+(?:please\s+)?"
    r"(?:really\s+)?(?:move|control|use|click|type|see|read|look\s+at|"
    r"take|press|scroll|access|operate|touch)\b",
    re.IGNORECASE,
)

# Content read from the screen that is not a full-screen request.
READABLE_TARGETS = (
    "code", "terminal", "console", "error", "message", "text", "window",
    "editor", "output", "screen", "browser", "page", "chat", "log",
)

CONTROL_WORDS = frozenset((
    "mouse", "cursor", "pointer", "click", "double-click", "scroll",
    "type", "typing", "keyboard", "keys", "key", "screen", "screenshot",
    "ocr", "desktop", "press", "shortcut", "drag", "move",
))


OPEN_APP = re.compile(
    r"^(?:open|launch|start|focus|activate|bring\s+up|switch\s+to)\s+"
    r"(?:the\s+|my\s+)?(?P<application>[\w .+#&-]{1,60}?)\s*$",
    re.IGNORECASE,
)


SEQUENCE_SPLIT = re.compile(
    r"\s*(?:\?|!|\.)?\s*(?:if\s+so,?|and\s+then|then|and\s+also)\s+"
    r"|\s+and\s+(?=(?:type|move|click|scroll|read|open|focus|switch|see)\b)",
    re.IGNORECASE,
)


def parse_control_sequence(text):
    """Two or more control commands in one sentence, or None."""

    message = _sentence(strip_polite(strip_name(text)))

    if not message:
        return None

    parts = [part.strip() for part in SEQUENCE_SPLIT.split(message)]
    parts = [part for part in parts if part]

    if len(parts) < 2:
        return None

    commands = []
    focused_app = None

    for part in parts:
        command = parse_control_command(part)

        if command is None:
            # "open VS Code and type hello" starts with an application
            # action. It is only accepted inside a sequence, so a plain
            # "open Notepad" keeps its existing launch reply.
            opened = OPEN_APP.match(part)

            if opened is None or commands:
                return None

            focused_app = opened.group("application").strip()
            commands.append({
                "tool": "focus_application",
                "arguments": {"application": focused_app},
            })
            continue

        if (
            focused_app
            and commands
            and command.get("tool") == "type_text"
        ):
            # Type only into the app that was just focused and checked.
            command = {
                "tool": "type_text_in_application",
                "arguments": {
                    "text": command["arguments"].get("text", ""),
                    "application": focused_app,
                },
            }

        commands.append(command)

    return commands


def parse_control_command(text):
    """A computer-control command, or None for every other sentence."""

    message = _sentence(strip_polite(strip_name(text)))

    if not message:
        return None

    for pattern in MOVE:
        match = pattern.match(message)

        if match is None:
            continue

        if "corner" in match.groupdict() and match.group("corner"):
            corner = normalize_corner(match.group("corner"))

            if corner is not None:
                return {
                    "tool": "move_mouse_to_corner",
                    "arguments": {"corner": corner},
                }

            continue

        if match.groupdict().get("x") is not None:
            return {
                "tool": "move_mouse",
                "arguments": {
                    "x": match.group("x"),
                    "y": match.group("y"),
                },
            }

    for pattern in DRAG:
        match = pattern.match(message)

        if match is not None:
            return {
                "tool": "drag_mouse",
                "arguments": {
                    "x": int(match.group("x")),
                    "y": int(match.group("y")),
                },
            }

    for pattern in CLICK:
        match = pattern.match(message)

        if match is None:
            continue

        clicks = (match.groupdict().get("clicks") or "single").lower()
        button = (match.groupdict().get("button") or "left").lower()
        arguments = {
            "button": button,
            "clicks": {"single": 1, "double": 2, "triple": 3}[clicks],
        }

        if match.groupdict().get("x") is not None:
            arguments["x"] = int(match.group("x"))
            arguments["y"] = int(match.group("y"))

        return {"tool": "click_mouse", "arguments": arguments}

    match = CLICK_CONTROL.match(message)

    if match is None:
        match = CLICK_CONTROL_IN_APP.match(message)

    if match is not None:
        control = str(match.group("control") or "").strip()
        type_word = str(match.groupdict().get("type") or "").strip().lower()
        application = str(match.groupdict().get("app") or "").strip()

        if control:
            arguments = {"control_name": control}
            control_type = CONTROL_TYPE_WORDS.get(
                " ".join(type_word.split()), ""
            )

            if control_type:
                arguments["control_type"] = control_type

            if application:
                arguments["application"] = application

            return {"tool": "click_control", "arguments": arguments}

    match = LIST_CONTROLS.match(message)

    if match is not None:
        application = str(match.group("app") or "").strip()

        if application:
            return {
                "tool": "list_app_controls",
                "arguments": {"application": application},
            }

    for pattern in SCROLL:
        match = pattern.match(message)

        if match is None:
            continue

        arguments = {"direction": _direction(match.group("direction"))}

        if match.groupdict().get("amount"):
            arguments["amount"] = int(match.group("amount"))

        return {"tool": "scroll", "arguments": arguments}

    for pattern in ERROR_QUESTION:
        if pattern.match(message):
            return {"tool": "read_screen", "arguments": {}, "question": message}

    for pattern in READ_SCREEN:
        if pattern.match(message):
            return {"tool": "read_screen", "arguments": {}, "question": message}

    for pattern in POSITION_QUESTION:
        if pattern.match(message):
            return {"tool": "mouse_position", "arguments": {}}

    for pattern in SIZE_QUESTION:
        if pattern.match(message):
            return {"tool": "screen_size", "arguments": {}}

    if SCREEN_STATE.match(message):
        return {"tool": "get_screen_state", "arguments": {}}

    for pattern, keys in SHORTCUTS:
        if pattern.match(message):
            return {"tool": "hotkey", "arguments": {"keys": keys}}

    match = TYPE_IN_CONTROL.match(message)

    if match is not None:
        value = match.groupdict().get("quoted") or match.groupdict().get(
            "text"
        )
        value = str(value or "").strip()
        control = str(match.group("control") or "").strip()
        type_word = " ".join(str(match.group("type") or "").lower().split())
        control_type = CONTROL_TYPE_WORDS.get(type_word, "Edit") or "Edit"
        application = str(match.group("app") or "").strip()

        if value and control and control.lower() not in {
            "the field", "field", "the text box", "text box", "the box",
            "box", "the control", "control",
        }:
            arguments = {
                "control_name": control,
                "text": value,
                "control_type": control_type,
            }

            if application:
                arguments["application"] = application

            return {"tool": "type_in_control", "arguments": arguments}

    match = TYPE_IN_APP.match(message)

    if match is not None:
        value = match.groupdict().get("quoted") or match.groupdict().get(
            "text"
        )
        value = str(value or "").strip()
        application = str(match.group("app") or "").strip()

        if value and application:
            return {
                "tool": "type_text_in_application",
                "arguments": {"text": value, "application": application},
            }

    for pattern in TYPE:
        match = pattern.match(message)

        if match is not None:
            value = match.groupdict().get("quoted") or match.groupdict().get(
                "text"
            )
            value = str(value or "").strip()

            if value.lower().startswith(
                ("a function", "the function", "a script", "a program",
                 "a python", "some code", "the code")
            ):
                # "type a function that ..." is a code request, not typing.
                return None

            return {
                "tool": "type_text",
                "arguments": {"text": value},
            }

    for pattern in READ_CONTENT:
        match = pattern.match(message)

        if match is None:
            continue

        target = match.group("what").strip().lower()

        if any(word in target for word in READABLE_TARGETS):
            if "file" not in target and "folder" not in target:
                return {
                    "tool": "read_screen",
                    "arguments": {},
                    "question": message,
                }

    for pattern in PRESS:
        match = pattern.match(message)

        if match is None:
            continue

        key = match.group("key").strip().lower()

        if "+" in key or " and " in key:
            return {"tool": "hotkey", "arguments": {"keys": key}}

        modifiers = ("ctrl", "control", "alt", "shift", "win", "windows")

        if len(key.split()) > 1 and key.split()[0] in modifiers:
            return {"tool": "hotkey", "arguments": {"keys": key}}

        if " " in key and all(
            part in {
                "ctrl", "control", "alt", "shift", "win", "windows",
                "enter", "return", "tab", "escape", "esc", "space",
                "delete", "backspace", "home", "end",
            }
            for part in key.split()
        ):
            if any(part in {"ctrl", "control", "alt", "shift", "win",
                            "windows"} for part in key.split()):
                return {"tool": "hotkey", "arguments": {"keys": key}}

        if len(key.split()) <= 2:
            return {"tool": "press_key", "arguments": {"key": key}}

    return None


CONTROL_ACTION = re.compile(
    r"\b(?:move|put|place|click|double|scroll|type|enter|press|hit|tap|"
    r"read|see|capture|screenshot|describe|switch|focus|activate|drag|"
    r"control|use|open|launch|start|run|go\s+to|bring\s+up|"
    r"select|choose|check|uncheck|fill|set|clear|list|show|get)\b",
    re.IGNORECASE,
)

CONTROL_TARGET = re.compile(
    r"\b(?:mouse|cursor|pointer|screen|screenshot|keyboard|keys?|"
    r"shortcut|desktop|ocr|application|app|window|windows|program|"
    r"button|menu|menu\s+item|field|checkbox|check\s+box|radio\s+button|"
    r"tab|dialog|control|controls|option|list\s+item|link|text\s+box|"
    r"textbox|form)\b",
    re.IGNORECASE,
)


def looks_like_control_request(text):
    """True for a computer action, not a mention of a word such as 'type'.

    The tool pipeline uses this gate, so a normal question is not sent to
    the model as a possible tool call.
    """

    message = str(text or "")

    return bool(CONTROL_ACTION.search(message)) and bool(
        CONTROL_TARGET.search(message)
    )


def _loose_control_request(text):
    """True for a short loose control request such as 'do something with
    the mouse'. Only the direct controller uses this; normal questions do
    not come here."""

    message = str(text or "")
    words = set(re.findall(r"[a-z]+", message.lower()))

    return bool(words & CONTROL_WORDS) or looks_like_control_request(message)


def is_capability_question(text):
    return CAPABILITY.match(_sentence(strip_name(text))) is not None


FILE_OR_FOLDER_WORDS = frozenset((
    "file", "files", "folder", "folders", "directory", "directories",
    "downloads", "desktop", "pictures", "documents",
))


def _names_file_or_folder(text):
    words = set(re.findall(r"[a-z]+", str(text or "").lower()))

    return bool(words & FILE_OR_FOLDER_WORDS)


UNIFIED_TOOLS = frozenset((
    "move_mouse",
    "move_mouse_to_corner",
    "click_mouse",
    "drag_mouse",
    "scroll",
    "mouse_position",
    "screen_size",
    "type_text",
    "type_text_in_application",
    "focus_application",
    "press_key",
    "hotkey",
    "get_screen_state",
    "list_app_controls",
    "click_control",
    "type_in_control",
    "click_visible",
))


FILE_WRITE_INTENT = re.compile(
    r"\b(?:write|save|put|create)\b[^.]{0,80}\b(?:file|files|folder|folders|documents|downloads|desktop|pictures)\b"
    r"|\b(?:write|save|put)\b[^.]{0,40}\.[A-Za-z0-9]{1,8}\b",
    re.IGNORECASE,
)


def _looks_like_file_write(message):
    """True when the sentence asks JARVIS to create or edit a file."""

    return bool(FILE_WRITE_INTENT.search(str(message or "")))


class ControlController:
    """Runs real computer-control tools from a spoken request."""

    def __init__(
        self,
        llm=None,
        mouse=None,
        keyboard=None,
        screen=None,
        ocr=None,
        registry=None,
        executor=None,
    ):

        self.llm = llm

        # When the unified executor is given, mouse and keyboard actions run
        # through the tool registry: schema checks, permissions and the audit
        # log apply to a direct command too.
        self.executor = executor
        self.mouse = mouse if mouse is not None else MouseControl()
        self.keyboard = (
            keyboard if keyboard is not None else KeyboardControl()
        )
        self.screen = screen if screen is not None else ScreenCapture()
        self.ocr = ocr if ocr is not None else OcrEngine()

        self.registry = (
            registry
            if registry is not None
            else default_registry(
                mouse=self.mouse,
                keyboard=self.keyboard,
                screen=self.screen,
                ocr=self.ocr,
            )
        )

        # A risky tool call that waits for "confirm".
        self.pending = None
        self.current_turn_id = ""
        self.last_execution = None

    # ------------------------------------------------------------------

    def _record_execution(self, result, name):
        """Keep the structured result of the last executor call."""

        execution = getattr(result, "execution", None)
        if callable(execution):
            self.last_execution = execution(
                turn_id=str(getattr(self, "current_turn_id", "") or ""),
                capability=str(name or ""),
                operation=str(name or ""),
            )

    def _set_pending(self, data):
        """Store a waiting confirmation with the time it was asked."""

        data["at"] = time.monotonic()
        self.pending = data

    def _pending_expired(self):
        pending = self.pending

        if pending is None:
            return False

        timeout = float(
            getattr(Settings, "CONTROL_PENDING_TIMEOUT_SECONDS", 120) or 0
        )

        if timeout <= 0:
            return False

        started = float(pending.get("at") or 0.0)

        if started <= 0:
            # A pending record without a time stamp is treated as fresh.
            return False

        return (time.monotonic() - started) > timeout

    def screen_capability_reply(self):
        """An honest answer about screen capture, OCR and vision."""

        if not Settings.SCREEN_CAPTURE_ENABLED:
            return SCREEN_CAPABILITY_OFF

        checker = getattr(self.ocr, "available", None)

        try:
            ocr_ready = bool(checker()) if callable(checker) else True
        except Exception:
            ocr_ready = False

        return SCREEN_CAPABILITY_OCR if ocr_ready else SCREEN_CAPABILITY_NO_OCR

    def handle(self, text, turn_id=None):
        """A reply, or None when the sentence is not about computer control."""

        self.current_turn_id = str(
            turn_id or getattr(self, "current_turn_id", "") or ""
        )
        self.last_execution = None
        message = _clean(strip_name(text))

        if not message:
            return None

        if self.pending is not None:
            if self._pending_expired():
                # An old confirmation must not authorize a new request.
                self.pending = None
            else:
                return self._confirmation_reply(message)

        if not Settings.COMPUTER_CONTROL_ENABLED:
            return None

        # "write the game to a file in Documents" is a file task, not
        # keyboard typing. The file controller and the tool pipeline own it.
        if _looks_like_file_write(message):
            return None

        sequence = parse_control_sequence(message)

        if sequence is not None:
            return self._run_sequence(sequence)

        command = parse_control_command(message)

        if command is not None:
            if (
                command.get("tool") == "read_screen"
                and is_capability_question(message)
            ):
                # "Can you see my screen?" is a capability question.
                # It never captures a picture.
                return self.screen_capability_reply()

            if (
                command.get("tool") == "read_screen"
                and not Settings.SCREEN_CAPTURE_ENABLED
            ):
                return SCREEN_CAPABILITY_OFF

            return self._run(command)

        # A real capability question gets an explanation, never an action.
        # A sentence that names a file or folder is a request, not a
        # capability question, so the file controller can answer it.
        if is_capability_question(message) and not _names_file_or_folder(
            message
        ):
            return CAPABILITY_REPLY

        # With the unified executor, a loose request goes to the shared tool
        # pipeline later, so the model selects from the registered tools.
        if (
            Settings.CONTROL_LLM_TOOLS
            and self.llm is not None
            and self.executor is None
            and _loose_control_request(message)
        ):
            model_command = self._choose_tool(message)

            if model_command is not None:
                return self._run(model_command)

            return CLARIFICATION

        return None

    # ------------------------------------------------------------------

    def _run_sequence(self, commands):
        """Run actions in order and stop at the first failure."""

        replies = []
        total = len(commands)

        for index, command in enumerate(commands):
            ok, reply = self._run_step(command)

            if reply:
                replies.append(reply)

            if not ok:
                if self.pending is not None and index < total - 1:
                    # A confirmation is waiting. Keep the other steps for
                    # after the answer.
                    self.pending["sequence_rest"] = commands[index + 1:]
                elif index < total - 1:
                    replies.append("I stopped because that action failed.")
                break

        return "\n".join(replies)

    def _run_step(self, command):
        """(ok, reply) for one step of a multi-action request."""

        name = command.get("tool")
        arguments = command.get("arguments") or {}
        question = command.get("question") or ""

        if name == "read_screen":
            return self._screen_step(question)

        if self.executor is not None:
            try:
                call = self._unified_call(name, arguments)
            except ControlError as error:
                return False, str(error)

            if call is not None and self.executor.registry.has(call[0]):
                result = self.executor.execute(call[0], call[1])
                self._record_execution(result, call[0])

                if result.needs_confirmation:
                    self._set_pending({
                        "executor": True,
                        "tool": call[0],
                        "arguments": call[1],
                    })

                return result.ok, result.message

        try:
            _spec, result = self.registry.execute(name, arguments)
        except (
            NeedsConfirmation, ToolError, ControlError, ControlUnavailable,
            OcrUnavailable,
        ) as error:
            return False, str(error)

        return True, str(result.get("message") or "Done.")

    def _screen_step(self, question):
        """Read the screen for a multi-action request."""

        if (
            self.executor is not None
            and self.executor.registry.has("extract_screen_text")
        ):
            result = self.executor.execute("extract_screen_text", {})
            self._record_execution(result, "extract_screen_text")

            if result.needs_confirmation:
                self._set_pending({
                    "executor": True,
                    "tool": "extract_screen_text",
                    "arguments": {},
                    "screen": True,
                    "question": question,
                })

                return False, result.message

            if not result.ok:
                return False, result.message

            return True, self._explain_screen(
                (result.data or {}).get("text", ""), question
            )

        try:
            _spec, result = self.registry.execute("read_screen", {})
        except (
            NeedsConfirmation, ToolError, ControlError, ControlUnavailable,
            OcrUnavailable,
        ) as error:
            return False, str(error)

        return True, self._explain_screen(
            (result.get("data") or {}).get("text", ""), question
        )

    # ------------------------------------------------------------------

    def _run(self, command):
        name = command.get("tool")
        arguments = command.get("arguments") or {}
        question = command.get("question") or ""

        if (
            self.executor is not None
            and name == "read_screen"
            and self.executor.registry.has("extract_screen_text")
        ):
            return self._run_screen_tool(question)

        if self.executor is not None and name in UNIFIED_TOOLS:
            try:
                call = self._unified_call(name, arguments)
            except ControlError as error:
                return str(error)

            # Only use the shared executor when it really has the tool. A
            # test or a custom executor may not.
            if call is not None and self.executor.registry.has(call[0]):
                return self._run_through_executor(call)

            if call is None:
                return "I can click a mouse button once or twice."

        try:
            spec, result = self.registry.execute(name, arguments)
        except NeedsConfirmation as waiting:
            self._set_pending({
                "tool": waiting.name,
                "arguments": waiting.arguments,
            })

            return waiting.question
        except OcrUnavailable:
            return OCR_UNAVAILABLE
        except (ToolError, ControlError, ControlUnavailable) as error:
            return str(error)
        except OSError:
            return (
                "I could not control the mouse or keyboard. Windows refused "
                "the action, or no desktop is available."
            )

        if name == "read_screen":
            return self._explain_screen(
                (result.get("data") or {}).get("text", ""), question
            )

        return str(result.get("message") or "Done.")

    def _run_screen_tool(self, question):
        """One screenshot and one OCR pass through the shared executor."""

        result = self.executor.execute("extract_screen_text", {})
        self._record_execution(result, "extract_screen_text")

        if result.needs_confirmation:
            self._set_pending({
                "executor": True,
                "tool": "extract_screen_text",
                "arguments": {},
                "screen": True,
                "question": question,
            })

            return result.message

        if not result.ok:
            return result.message

        return self._explain_screen(
            (result.data or {}).get("text", ""), question
        )

    def _run_through_executor(self, call):
        tool_name, tool_arguments = call
        result = self.executor.execute(tool_name, tool_arguments)
        self._record_execution(result, tool_name)

        if result.needs_confirmation:
            self._set_pending({
                "executor": True,
                "tool": tool_name,
                "arguments": tool_arguments,
            })

        return result.message

    def _unified_call(self, name, arguments):
        """(tool name, arguments) for the unified registry, or None."""

        if name == "move_mouse":
            return (
                "move_mouse",
                {"x": arguments.get("x"), "y": arguments.get("y")},
            )

        if name == "move_mouse_to_corner":
            x, y = self.mouse.point_for_corner(arguments.get("corner"))

            return "move_mouse", {"x": x, "y": y}

        if name == "drag_mouse":
            return (
                "drag_mouse",
                {
                    "x": arguments.get("x"),
                    "y": arguments.get("y"),
                    "button": arguments.get("button") or "left",
                },
            )

        if name == "click_mouse":
            button = arguments.get("button") or "left"
            clicks = int(arguments.get("clicks") or 1)

            if clicks == 1:
                if button == "right":
                    return "right_click", {}

                return "click_mouse", {"button": button}

            if clicks == 2:
                return "double_click", {"button": button}

            return None

        if name == "scroll":
            amount = arguments.get("amount")

            return "scroll_mouse", {
                "direction": arguments.get("direction") or "down",
                "amount": abs(int(amount))
                if amount is not None
                else abs(Settings.CONTROL_SCROLL_AMOUNT),
            }

        if name == "mouse_position":
            return "get_mouse_position", {}

        if name == "screen_size":
            return "get_screen_size", {}

        if name == "type_text":
            return "type_text", {"text": arguments.get("text") or ""}

        if name == "type_text_in_application":
            return "type_text_in_application", {
                "text": arguments.get("text") or "",
                "application": arguments.get("application") or "",
            }

        if name == "focus_application":
            return "focus_application", {
                "application": arguments.get("application") or "",
            }

        if name == "press_key":
            return "press_key", {"key": arguments.get("key") or ""}

        if name == "hotkey":
            keys = arguments.get("keys") or ""

            if isinstance(keys, (list, tuple)):
                keys = "+".join(str(part) for part in keys)

            return "press_shortcut", {"keys": str(keys)}

        if name == "get_screen_state":
            return "get_screen_state", {}

        if name == "list_app_controls":
            return "list_app_controls", {
                "application": arguments.get("application") or "",
            }

        if name == "click_control":
            call_arguments = {
                "control_name": arguments.get("control_name") or "",
            }

            if arguments.get("application"):
                call_arguments["application"] = arguments["application"]

            if arguments.get("control_type"):
                call_arguments["control_type"] = arguments["control_type"]

            if arguments.get("index") is not None:
                call_arguments["index"] = arguments["index"]

            return "click_control", call_arguments

        if name == "type_in_control":
            call_arguments = {
                "control_name": arguments.get("control_name") or "",
                "text": arguments.get("text") or "",
            }

            if arguments.get("application"):
                call_arguments["application"] = arguments["application"]

            if arguments.get("control_type"):
                call_arguments["control_type"] = arguments["control_type"]

            if arguments.get("index") is not None:
                call_arguments["index"] = arguments["index"]

            return "type_in_control", call_arguments

        if name == "click_visible":
            return "click_visible", {
                "description": arguments.get("description") or "",
            }

        return None

    def _confirmation_reply(self, message):
        normalized = " ".join(
            "".join(
                character if character.isalnum() else " "
                for character in message.lower()
            ).split()
        )

        command = self.pending
        self.pending = None

        if normalized in AFFIRMATIVE:
            if command.get("executor"):
                result = self.executor.execute(
                    command["tool"], command["arguments"], confirmed=True
                )
                self._record_execution(result, command["tool"])

                if command.get("screen") and result.ok:
                    reply = self._explain_screen(
                        (result.data or {}).get("text", ""),
                        command.get("question") or "",
                    )
                    rest = command.get("sequence_rest") or []

                    if rest:
                        more = self._run_sequence(rest)

                        return reply + ("\n" + more if more else "")

                    return reply

                rest = command.get("sequence_rest") or []

                if rest and result.ok:
                    more = self._run_sequence(rest)

                    return result.message + ("\n" + more if more else "")

                return result.message

            try:
                spec, result = self.registry.execute(
                    command["tool"], command["arguments"], confirmed=True
                )
            except OcrUnavailable:
                return OCR_UNAVAILABLE
            except (ToolError, ControlError, ControlUnavailable) as error:
                return str(error)
            except OSError:
                return (
                    "I could not control the mouse or keyboard. Windows "
                    "refused the action."
                )

            return str(result.get("message") or "Done.")

        if normalized in NEGATIVE:
            from tools.lifecycle import CANCELLED, ExecutionResult

            name = str(command.get("tool") or "")
            self.last_execution = ExecutionResult(
                turn_id=self.current_turn_id,
                capability=name,
                operation=name,
                status=CANCELLED,
                message="Okay, I cancelled that.",
                error_category="cancelled",
            )
            return "Okay, I cancelled that."

        # Keep waiting only for a clear answer.
        self.pending = command

        return None

    # ------------------------------------------------------------------
    # the model as a tool chooser
    # ------------------------------------------------------------------

    def _choose_tool(self, message):
        """A registered tool call from the model, or None."""

        example = json.dumps(
            {"tool": "tool_name", "arguments": {"name": "value"}}
        )
        no_tool = json.dumps({"tool": None})

        system = (
            "You choose one computer-control tool for a Windows computer. "
            "Reply with JSON only, in this exact form: "
            + example
            + ". Use only the tools and argument names in the list. "
            "If no tool fits, reply "
            + no_tool
            + ". Never write code, shell commands or PowerShell.\n"
            "Examples: 'move the mouse to the top right corner' -> "
            '{"tool": "move_mouse_to_corner", "arguments": '
            '{"corner": "top right"}}. '
            "'where is my pointer' -> "
            '{"tool": "mouse_position", "arguments": {}}.\n\n'
            "Tools:\n"
            + self.registry.describe()
        )

        try:
            answer = self.llm.generate(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": message},
                ],
                temperature=0.0,
            )
        except Exception:
            return None

        data = self._parse_json(answer)

        if not isinstance(data, dict):
            return None

        name = data.get("tool")

        if not name:
            return None

        arguments = data.get("arguments") or {}

        try:
            self.registry.validate(name, arguments)
        except ToolError:
            return None

        return {"tool": name, "arguments": arguments, "question": message}

    @staticmethod
    def _parse_json(answer):
        text = str(answer or "").strip()

        if text.startswith("```"):
            text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
            text = re.sub(r"\s*```$", "", text)

        start = text.find("{")
        end = text.rfind("}")

        if start == -1 or end == -1 or end < start:
            return None

        try:
            return json.loads(text[start:end + 1])
        except (ValueError, TypeError):
            return None

    # ------------------------------------------------------------------
    # screen reading and explanation
    # ------------------------------------------------------------------

    def _explain_screen(self, text, question):
        text = str(text or "").strip()

        if not text:
            return (
                "I captured the screen, but I did not find readable text in "
                "the picture."
            )

        if self.llm is None:
            return "Here is the text I read from the screen:\n" + text

        system = (
            "You are JARVIS. The text below was read from the user's screen "
            "with OCR. Answer the user's question with only this text. You "
            "cannot see a picture, so do not describe images, colours or "
            "layout. If the text is unclear or cut, say so."
        )

        prompt = (
            (question or "What is on the screen?")
            + "\n\nScreen text:\n"
            + text
        )

        try:
            answer = self.llm.generate(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.2,
            )
        except Exception:
            spoken = text

            if len(spoken) > Settings.CONTROL_SCREEN_SPOKEN_CHARS:
                spoken = (
                    spoken[: Settings.CONTROL_SCREEN_SPOKEN_CHARS].rstrip()
                    + "... The text is long, so I read only the start."
                )

            return "Here is the text I read from the screen:\n" + spoken

        reply = str(answer or "").strip()

        if reply and not denies_screen_read(reply):
            return reply

        spoken = text

        if len(spoken) > Settings.CONTROL_SCREEN_SPOKEN_CHARS:
            spoken = (
                spoken[: Settings.CONTROL_SCREEN_SPOKEN_CHARS].rstrip()
                + "... The text is long, so I read only the start."
            )

        return (
            "Screen capture and OCR succeeded. Here is the text I read "
            "from the screen:\n" + spoken
        )

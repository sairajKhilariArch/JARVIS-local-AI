"""
Combined desktop controller for JARVIS.

Two layers work together in one place:

- Layer 2 (default): the Windows UI Automation control tree. It reads real
  controls (buttons, menu items, edit fields, tabs and links) by name and
  acts on them without moving the mouse. It uses comtypes, which is already
  installed, and loads UI Automation only when it is first needed.
- Layer 1 (fallback): raw mouse and keyboard input through the existing
  MouseControl and KeyboardControl classes. Focus is verified again right
  before any raw input, and the mouse is checked before it clicks.

Every action verifies what changed when the screen gives it something to
check. If it cannot verify the result, the reply says so. Risky controls
(send, delete, submit, install, links and finance or mail apps) and typing
into sensitive apps ask for confirmation first. Password fields are always
refused. The optional vision fallback uses the existing local LM Studio
model: one screenshot, one set of coordinates, then the picture is deleted.

`ComputerUseAgent.run_task` is a small decide-act loop with a 15 step cap.
`build_computer_use_registry` registers the structural tools and, when a
screen and vision service are attached, the vision fallback tool.
"""

import json
import re
import sys
import threading
from dataclasses import dataclass, field

from computer_control.app_focus import (
    AppFocus,
    ApplicationTargetError,
    canonical_name,
)
from computer_control.clipboard import (
    EMPTY as CLIPBOARD_EMPTY,
    TEXT as CLIPBOARD_TEXT,
)
from computer_control.control_errors import ControlError, ControlUnavailable
from computer_control.keyboard import KeyboardControl, normalize_keys
from computer_control.mouse import MouseControl
from computer_control.window_backend import WindowError
from computer_control.window_manager import WindowManager
from config.settings import Settings
from tools.errors import InvalidArguments, ToolFailed
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter
from tools.selection import clean_json


PERMISSION = "computer"

STRUCTURAL_TOOLS = (
    "get_screen_state",
    "list_app_controls",
    "click_control",
    "type_in_control",
)

VISION_TOOL = "click_visible"

TOOL_NAMES = STRUCTURAL_TOOLS + (VISION_TOOL,)

# UI Automation control type ids and their readable names.
CONTROL_TYPE_NAMES = {
    50000: "Button",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Hyperlink",
    50007: "ListItem",
    50011: "MenuItem",
    50013: "RadioButton",
    50015: "Slider",
    50016: "Spinner",
    50019: "TabItem",
    50020: "Text",
    50024: "TreeItem",
    50029: "DataItem",
    50030: "Document",
    50031: "SplitButton",
    50032: "Window",
    50033: "Pane",
    50034: "Image",
    50037: "Custom",
}

# The control types the model can see and act on. Plain text, panes and
# images are left out so the list stays useful.
INTERACTIVE_TYPE_IDS = frozenset((
    50000,  # Button
    50002,  # CheckBox
    50003,  # ComboBox
    50004,  # Edit
    50005,  # Hyperlink
    50007,  # ListItem
    50011,  # MenuItem
    50013,  # RadioButton
    50019,  # TabItem
    50024,  # TreeItem
    50029,  # DataItem
    50030,  # Document
    50031,  # SplitButton
))

EDITABLE_TYPES = frozenset((
    "Edit", "Document", "ComboBox", "Custom", "Spinner",
))

_TYPE_ALIASES = {
    "button": "button",
    "btn": "button",
    "checkbox": "checkbox",
    "check box": "checkbox",
    "check": "checkbox",
    "tickbox": "checkbox",
    "combobox": "combobox",
    "combo": "combobox",
    "combo box": "combobox",
    "dropdown": "combobox",
    "drop down": "combobox",
    "edit": "edit",
    "editbox": "edit",
    "edit box": "edit",
    "textbox": "edit",
    "text box": "edit",
    "textfield": "edit",
    "text field": "edit",
    "field": "edit",
    "input": "edit",
    "input box": "edit",
    "inputbox": "edit",
    "box": "edit",
    "hyperlink": "hyperlink",
    "link": "hyperlink",
    "listitem": "listitem",
    "list item": "listitem",
    "option": "listitem",
    "item": "listitem",
    "menuitem": "menuitem",
    "menu item": "menuitem",
    "menu": "menuitem",
    "radiobutton": "radiobutton",
    "radio button": "radiobutton",
    "radio": "radiobutton",
    "tabitem": "tabitem",
    "tab": "tabitem",
    "treeitem": "treeitem",
    "tree item": "treeitem",
    "dataitem": "dataitem",
    "data item": "dataitem",
    "splitbutton": "splitbutton",
    "split button": "splitbutton",
    "document": "document",
}

_METHOD_LABELS = {
    "invoke": "UI Automation invoke",
    "toggle": "UI Automation toggle",
    "select": "UI Automation select",
    "expand": "UI Automation expand",
    "collapse": "UI Automation collapse",
    "scroll": "UI Automation scroll",
    "value_pattern": "UI Automation value pattern",
    "clipboard": "clipboard paste",
    "keyboard": "keyboard typing",
    "mouse": "checked mouse click",
    "vision": "local vision fallback",
}

# Control names that should never run without an explicit yes.
RISKY_CONTROL = re.compile(
    r"\b(?:send|delete|remove|erase|discard|submit|confirm|pay|buy|"
    r"purchase|order|checkout|transfer|install|uninstall|reset|format|"
    r"overwrite|replace|sign\s+out|log\s+out|log\s+off|shut\s+down|"
    r"shutdown|restart|close|exit|quit|allow|accept|continue|proceed)\b",
    re.IGNORECASE,
)

# Apps where typing or clicking changes money, mail or accounts.
SENSITIVE_APP = re.compile(
    r"\b(?:bank|banking|finance|financial|wallet|paypal|payment|payments|"
    r"checkout|broker|brokerage|trading|crypto|tax|irs|accounting|"
    r"quickbooks|stripe|gmail|outlook|mail|thunderbird|email)\b",
    re.IGNORECASE,
)

SENSITIVE_FIELD = re.compile(
    r"\b(?:amount|account|iban|routing|card|credit|balance|payee|"
    r"recipient|ssn|social\s+security)\b",
    re.IGNORECASE,
)

PASSWORD_HINT = re.compile(
    r"\b(?:password|passwd|passcode|passphrase|pin)\b",
    re.IGNORECASE,
)

DANGEROUS_KEYS = frozenset(("delete", "del", "enter", "return"))

TASK_ACTIONS = frozenset((
    "get_screen_state",
    "open_app",
    "list_controls",
    "click_control",
    "type_in_control",
    "type_text",
    "key_combo",
    "press_key",
    "click_visible",
))

TASK_SYSTEM = (
    "You control a Windows computer for JARVIS, one step at a time. "
    "Reply with ONE JSON object and nothing else: "
    '{"action": "<action>", "arguments": {...}, "thought": "short reason"} '
    'or {"action": "done", "summary": "what is complete"}. '
    "Allowed actions and arguments:\n"
    "- get_screen_state {}: read the focused window and its controls.\n"
    "- open_app {application}\n"
    "- list_controls {application, query?, control_type?}\n"
    "- click_control {application?, control_name, control_type?, index?}\n"
    "- type_in_control {application?, control_name, text, control_type?}\n"
    "- type_text {application?, text}\n"
    "- key_combo {application?, keys}\n"
    "- press_key {application?, key}\n"
    "- click_visible {description} (slow vision fallback; asks confirmation)\n"
    "Prefer keyboard shortcuts and named UI Automation controls. "
    "Read the screen state and list controls before clicking an unknown "
    "control. Never invent control names. Never write code, shell commands "
    "or PowerShell. Only say done after the screen state shows the goal is "
    "complete."
)


class ControlConfirmationRequired(ControlError):
    """The action is risky, so the user must say yes first."""

    def __init__(self, question):
        super().__init__(question)
        self.question = str(question or "")


_DPI_AWARENESS_SET = False


def enable_dpi_awareness():
    """Best-effort per-monitor DPI awareness for Windows coordinates.

    Screenshot and mouse coordinates on a scaled display can be wrong
    unless the process is DPI aware. This uses only ctypes (no new package)
    and never raises: if Windows refuses the change, the current awareness
    stays in place. It is safe to call more than once.
    """

    global _DPI_AWARENESS_SET

    if _DPI_AWARENESS_SET:
        return True

    if not sys.platform.startswith("win"):
        _DPI_AWARENESS_SET = True

        return False

    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    except Exception:
        return False

    _DPI_AWARENESS_SET = True

    return True


# ----------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------


def normalize_control_type(value):
    """'Text Box' / 'TextBox' / 'edit' -> a lower-case type key."""

    text = str(value or "").strip().lower()
    text = text.replace("_", " ").replace("-", " ")
    text = " ".join(text.split())

    if not text:
        return ""

    if text in ("control", "controls", "any", "element"):
        return ""

    if text in _TYPE_ALIASES:
        return _TYPE_ALIASES[text]

    joined = text.replace(" ", "")

    for key, name in _TYPE_ALIASES.items():
        if key.replace(" ", "") == joined:
            return name

    return joined


def normalize_control_name(value):
    """A control name that is easy to compare.

    Ampersands (menu accelerators), a trailing ellipsis and extra spaces do
    not change the name. Case does not matter.
    """

    text = str(value or "").strip().strip("\"'")
    text = text.replace("&", "").replace("\u2026", "...")
    text = re.sub(r"\.{2,}$", "", text)
    text = " ".join(text.split())

    return text.lower()


def _preview(value, limit=60):
    text = str(value or "")

    if len(text) <= limit:
        return text

    return text[: limit - 3] + "..."


def _label(control):
    name = control.name or control.automation_id or "unnamed control"

    return f"'{name}' ({control.control_type})"


def select_control(controls, name, control_type="", index=None):
    """Pick one control by name and optional type, or raise ControlError."""

    wanted = normalize_control_name(name)

    if not wanted:
        raise ControlError(
            "Which control should I use? Please give its name."
        )

    wanted_type = normalize_control_type(control_type)
    pool = [
        control for control in controls
        if not wanted_type
        or normalize_control_type(control.control_type) == wanted_type
    ]

    exact = [
        control for control in pool
        if normalize_control_name(control.name) == wanted
        or (
            control.automation_id
            and normalize_control_name(control.automation_id) == wanted
        )
    ]

    matches = exact

    if not matches:
        matches = [
            control for control in pool
            if wanted in normalize_control_name(control.name)
        ]

    type_note = f" of type {control_type}" if wanted_type else ""

    if not matches:
        raise ControlError(
            f"I could not find a control named '{name}'{type_note} in "
            "that window. List the controls first and use a real name."
        )

    if len(matches) == 1:
        if index is not None and int(index) != 0:
            raise ControlError(
                f"I found only one control named '{name}'{type_note}, so "
                "index must be 0."
            )

        return matches[0]

    if index is not None:
        position = int(index)

        if position < 0 or position >= len(matches):
            raise ControlError(
                f"I found {len(matches)} controls named '{name}'{type_note}. "
                f"The index {position} is out of range."
            )

        return matches[position]

    examples = ", ".join(
        f"{_label(control)} at index {position}"
        for position, control in enumerate(matches[:5])
    )

    raise ControlError(
        f"I found {len(matches)} controls matching '{name}'{type_note}: "
        f"{examples}. Please give the control type, the exact name, or the "
        "index."
    )


def _control_is_password(control):
    if getattr(control, "password", False):
        return True

    text = " ".join((
        str(getattr(control, "name", "") or ""),
        str(getattr(control, "automation_id", "") or ""),
        str(getattr(control, "class_name", "") or ""),
    ))

    return bool(PASSWORD_HINT.search(text))


# ----------------------------------------------------------------------
# UI Automation layer (comtypes, loaded lazily)
# ----------------------------------------------------------------------


@dataclass
class UiControl:
    """One real control read from a window's accessibility tree."""

    id: int
    control_type: str
    type_id: int
    name: str = ""
    value: str = ""
    automation_id: str = ""
    class_name: str = ""
    enabled: bool = True
    offscreen: bool = False
    password: bool = False
    bounds: dict = field(default_factory=dict)
    element: object = field(default=None, repr=False, compare=False)

    def center(self):
        left = int(self.bounds.get("left", 0) or 0)
        top = int(self.bounds.get("top", 0) or 0)
        width = int(self.bounds.get("width", 0) or 0)
        height = int(self.bounds.get("height", 0) or 0)

        return (left + width // 2, top + height // 2)

    def has_area(self):
        return (
            int(self.bounds.get("width", 0) or 0) > 0
            and int(self.bounds.get("height", 0) or 0) > 0
        )

    def to_dict(self, include_value=True, value_limit=500):
        data = {
            "id": self.id,
            "type": self.control_type,
            "name": self.name,
            "enabled": bool(self.enabled),
            "password": bool(self.password),
        }

        if include_value and not self.password:
            data["value"] = _preview(self.value, value_limit)

        if self.automation_id:
            data["automation_id"] = self.automation_id

        if self.bounds:
            data["bounds"] = {
                key: int(self.bounds.get(key, 0) or 0)
                for key in ("left", "top", "width", "height")
            }

        return data


class UiAutomation:
    """Thin comtypes wrapper around Windows UI Automation.

    The COM library is loaded on first use, so importing JARVIS and running
    tests without a desktop never touches UI Automation.
    """

    def __init__(self):
        self._module = None
        self._uia = None
        self._lock = threading.Lock()

    def _ensure(self):
        if self._module is not None and self._uia is not None:
            return self._module, self._uia

        with self._lock:
            if self._module is not None and self._uia is not None:
                return self._module, self._uia

            try:
                import comtypes.client

                module = comtypes.client.GetModule("UIAutomationCore.dll")
                uia = comtypes.client.CreateObject(
                    module.CUIAutomation, interface=module.IUIAutomation
                )
            except Exception as error:
                raise ControlUnavailable(
                    "UI Automation is not available on this computer, so I "
                    "cannot read app controls. Keyboard shortcuts and the "
                    "vision fallback still work."
                ) from error

            self._module = module
            self._uia = uia

            return module, uia

    def available(self):
        try:
            self._ensure()

            return True
        except ControlUnavailable:
            return False

    # ------------------------------------------------------------------

    @staticmethod
    def _safe_bool(element, name, default=False):
        try:
            return bool(getattr(element, name))
        except Exception:
            return default

    @staticmethod
    def _rect(element):
        try:
            rect = element.CurrentBoundingRectangle
            left = int(rect.left)
            top = int(rect.top)
            right = int(rect.right)
            bottom = int(rect.bottom)
        except Exception:
            return {"left": 0, "top": 0, "width": 0, "height": 0}

        return {
            "left": left,
            "top": top,
            "width": max(0, right - left),
            "height": max(0, bottom - top),
        }

    def _element_pattern(self, element, kind):
        """The COM pattern interface for `kind`, or None when absent."""

        module = self._module

        if module is None or element is None:
            return None

        kinds = {
            "invoke": (
                "UIA_IsInvokePatternAvailablePropertyId",
                "UIA_InvokePatternId",
                "IUIAutomationInvokePattern",
            ),
            "toggle": (
                "UIA_IsTogglePatternAvailablePropertyId",
                "UIA_TogglePatternId",
                "IUIAutomationTogglePattern",
            ),
            "select": (
                "UIA_IsSelectionItemPatternAvailablePropertyId",
                "UIA_SelectionItemPatternId",
                "IUIAutomationSelectionItemPattern",
            ),
            "expand": (
                "UIA_IsExpandCollapsePatternAvailablePropertyId",
                "UIA_ExpandCollapsePatternId",
                "IUIAutomationExpandCollapsePattern",
            ),
            "value": (
                "UIA_IsValuePatternAvailablePropertyId",
                "UIA_ValuePatternId",
                "IUIAutomationValuePattern",
            ),
            "scroll": (
                "UIA_IsScrollItemPatternAvailablePropertyId",
                "UIA_ScrollItemPatternId",
                "IUIAutomationScrollItemPattern",
            ),
        }

        availability, pattern_id, interface = kinds[kind]

        try:
            if not element.GetCurrentPropertyValue(getattr(module, availability)):
                return None

            unknown = element.GetCurrentPattern(getattr(module, pattern_id))

            return unknown.QueryInterface(getattr(module, interface))
        except Exception:
            return None

    def _value_of(self, element):
        pattern = self._element_pattern(element, "value")

        if pattern is None:
            return ""

        try:
            return str(pattern.CurrentValue or "")
        except Exception:
            return ""

    def read_value(self, control):
        if control is None or getattr(control, "password", False):
            return ""

        return self._value_of(getattr(control, "element", None))

    def control_state(self, control):
        state = {
            "value": None,
            "toggle": None,
            "selected": None,
            "expanded": None,
        }
        element = getattr(control, "element", None)

        if element is None:
            return state

        if not getattr(control, "password", False):
            pattern = self._element_pattern(element, "value")

            if pattern is not None:
                try:
                    state["value"] = str(pattern.CurrentValue or "")
                except Exception:
                    pass

        for kind, prop, key in (
            ("toggle", "CurrentToggleState", "toggle"),
            ("select", "CurrentIsSelected", "selected"),
            ("expand", "CurrentExpandCollapseState", "expanded"),
        ):
            pattern = self._element_pattern(element, kind)

            if pattern is None:
                continue

            try:
                state[key] = getattr(pattern, prop)
            except Exception:
                pass

        return state

    @staticmethod
    def _click_order(control_type):
        kind = normalize_control_type(control_type)

        if kind == "checkbox":
            return ("toggle", "invoke", "select", "expand")

        if kind in ("radiobutton", "tabitem", "listitem", "dataitem",
                    "treeitem"):
            return ("select", "invoke", "toggle", "expand")

        if kind in ("menuitem", "combobox"):
            return ("expand", "invoke", "select")

        return ("invoke", "toggle", "select", "expand")

    def scroll_into_view(self, control):
        pattern = self._element_pattern(
            getattr(control, "element", None), "scroll"
        )

        if pattern is None:
            return False

        try:
            pattern.ScrollIntoView()

            return True
        except Exception:
            return False

    def click(self, control):
        """Use the best UI Automation pattern. None means no pattern ran."""

        element = getattr(control, "element", None)

        if element is None:
            return None

        if getattr(control, "offscreen", False):
            self.scroll_into_view(control)

        for kind in self._click_order(getattr(control, "control_type", "")):
            pattern = self._element_pattern(element, kind)

            if pattern is None:
                continue

            try:
                if kind == "invoke":
                    pattern.Invoke()

                    return "invoke"

                if kind == "toggle":
                    pattern.Toggle()

                    return "toggle"

                if kind == "select":
                    pattern.Select()

                    return "select"

                if kind == "expand":
                    state = int(pattern.CurrentExpandCollapseState)

                    if state == 1:
                        pattern.Collapse()

                        return "collapse"

                    pattern.Expand()

                    return "expand"
            except Exception:
                continue

        return None

    def set_value(self, control, text):
        """(method, True) when the value pattern accepted the text."""

        if getattr(control, "password", False):
            raise ControlError("I will not type into a password field.")

        pattern = self._element_pattern(
            getattr(control, "element", None), "value"
        )

        if pattern is None:
            return None, False

        try:
            if bool(pattern.CurrentIsReadOnly):
                return None, False
        except Exception:
            pass

        try:
            pattern.SetValue(str(text))

            return "value_pattern", True
        except Exception:
            return None, False

    def controls(self, handle, include_offscreen=False, limit=None):
        """Interactive controls under a window handle, in tree order."""

        module, uia = self._ensure()

        try:
            root = uia.ElementFromHandle(int(handle))

            if root is None:
                raise RuntimeError("no root element")

            scope = getattr(module, "TreeScope_Descendants", 4)
            found = root.FindAll(scope, uia.CreateTrueCondition())
            total = int(getattr(found, "Length", 0) or 0)
        except ControlError:
            raise
        except ControlUnavailable:
            raise
        except Exception as error:
            raise ControlError(
                "I could not read the controls in that window. It may be "
                "busy or may not support UI Automation."
            ) from error

        result = []
        scan_limit = min(total, 2000)

        for position in range(scan_limit):
            try:
                element = found.GetElement(position)
                type_id = int(element.CurrentControlType)

                if type_id not in INTERACTIVE_TYPE_IDS:
                    continue

                control_type = CONTROL_TYPE_NAMES.get(type_id, "Control")
                offscreen = self._safe_bool(element, "CurrentIsOffscreen")

                if offscreen and not include_offscreen:
                    continue

                name = str(getattr(element, "CurrentName", "") or "").strip()
                password = self._safe_bool(element, "CurrentIsPassword")
                value = "" if password else self._value_of(element)

                if (
                    not name
                    and not value
                    and control_type not in ("Edit", "Document", "ComboBox")
                ):
                    continue

                control = UiControl(
                    id=len(result),
                    control_type=control_type,
                    type_id=type_id,
                    name=name,
                    value=value,
                    automation_id=str(
                        getattr(element, "CurrentAutomationId", "") or ""
                    ),
                    class_name=str(
                        getattr(element, "CurrentClassName", "") or ""
                    ),
                    enabled=self._safe_bool(
                        element, "CurrentIsEnabled", True
                    ),
                    offscreen=offscreen,
                    password=password,
                    bounds=self._rect(element),
                    element=element,
                )
                result.append(control)

                if limit is not None and len(result) >= int(limit):
                    break
            except Exception:
                continue

        return result


# ----------------------------------------------------------------------
# The combined controller
# ----------------------------------------------------------------------


class ComputerUseAgent:
    """Raw input, UI Automation, verification and safety in one class."""

    def __init__(
        self,
        focus=None,
        windows=None,
        mouse=None,
        keyboard=None,
        uia=None,
        clipboard=None,
        screen=None,
        ocr=None,
        vision=None,
        llm=None,
        sleeper=None,
        max_steps=None,
    ):
        self.focus = focus if focus is not None else AppFocus()
        self.windows = windows
        if self.windows is None:
            self.windows = getattr(self.focus, "windows", None)
        if self.windows is None:
            self.windows = WindowManager()
        self.mouse = mouse if mouse is not None else MouseControl()
        self.keyboard = keyboard if keyboard is not None else KeyboardControl()
        self.uia = uia if uia is not None else UiAutomation()
        self.clipboard = clipboard
        self.screen = screen
        self.ocr = ocr
        self.vision = vision
        self.llm = llm
        self.sleeper = sleeper
        self.max_steps = int(
            max_steps
            if max_steps is not None
            else getattr(Settings, "COMPUTER_USE_MAX_STEPS", 15)
        )
        self._aborted = threading.Event()

        # Set DPI awareness before any raw input or screenshot coordinate.
        enable_dpi_awareness()

    # ------------------------------------------------------------------
    # Stop / kill-switch
    # ------------------------------------------------------------------

    def abort(self):
        self._aborted.set()

    stop = abort

    def clear_abort(self):
        self._aborted.clear()

    def _check_abort(self):
        if self._aborted.is_set():
            raise ControlError("Stopped.")

    # ------------------------------------------------------------------
    # Delay helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _seconds(name, default):
        value = getattr(Settings, name, default)

        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            return float(default)

    def _pause(self, seconds):
        if seconds <= 0 or self.sleeper is None:
            return

        try:
            self.sleeper(seconds)
        except Exception:
            pass

    def _pause_delay(self):
        return self._seconds("COMPUTER_USE_PAUSE_SECONDS", 0.15)

    def _verify_delay(self):
        return self._seconds("COMPUTER_USE_VERIFY_DELAY_SECONDS", 0.25)

    # ------------------------------------------------------------------
    # Window and focus helpers
    # ------------------------------------------------------------------

    def _window_for(self, application):
        name = str(application or "").strip()

        if name:
            try:
                return self.focus.open_or_focus(name)
            except ApplicationTargetError as error:
                raise ControlError(str(error)) from error
            except WindowError as error:
                raise ControlError(str(error)) from error

        foreground = None

        try:
            if self.windows is not None:
                foreground = self.windows.foreground()
        except Exception as error:
            raise ControlError(
                "Windows did not report which window is in front."
            ) from error

        if foreground is None:
            raise ControlError(
                "I do not see a window in front. Please open the app first."
            )

        return foreground

    def _require_foreground(self, window, action="send input"):
        checker = getattr(self.focus, "check", None)

        if callable(checker):
            try:
                checker(window)

                return window
            except (ApplicationTargetError, WindowError) as error:
                raise ControlError(str(error)) from error
            except ControlError:
                raise
            except Exception as error:
                raise ControlError(
                    "I could not confirm which window is in front, so I did "
                    "not send any input."
                ) from error

        if self.windows is not None:
            try:
                current = self.windows.foreground()
            except Exception:
                current = None

            if (
                current is not None
                and int(current.handle) != int(window.handle)
            ):
                raise ControlError(
                    f"Windows is no longer showing "
                    f"'{getattr(window, 'title', '')}', so I did not send "
                    "any input."
                )

        return window

    def _find_existing_window(self, application):
        """Read-only window lookup. It never launches or focuses an app."""

        name = str(application or "").strip()

        if not name:
            if self.windows is None:
                return None

            return self.windows.foreground()

        finder = getattr(self.focus, "find", None)

        if callable(finder):
            return finder(name)

        if self.windows is not None:
            return self.windows.find(name)

        return None

    def _scan(self, window, include_offscreen=True, limit=None):
        try:
            return self.uia.controls(
                window.handle,
                include_offscreen=include_offscreen,
                limit=limit,
            )
        except ControlError:
            raise
        except ControlUnavailable as error:
            raise ControlError(str(error)) from error
        except Exception as error:
            raise ControlError(
                "I could not read the controls in that window."
            ) from error

    # ------------------------------------------------------------------
    # Observation and verification
    # ------------------------------------------------------------------

    def _screen_observation(self):
        data = {
            "foreground_handle": None,
            "foreground_title": "",
            "window_titles": [],
        }

        if self.windows is None:
            return data

        try:
            foreground = self.windows.foreground()

            if foreground is not None:
                data["foreground_handle"] = getattr(
                    foreground, "handle", None
                )
                data["foreground_title"] = getattr(foreground, "title", "")
        except Exception:
            pass

        try:
            data["window_titles"] = sorted(
                str(getattr(window, "title", "") or "")
                for window in self.windows.list_windows()
            )
        except Exception:
            pass

        return data

    @staticmethod
    def _screen_changes(before, after):
        changes = []

        if (
            before.get("foreground_handle")
            != after.get("foreground_handle")
        ):
            changes.append("the window in front changed")

        if before.get("window_titles") != after.get("window_titles"):
            changes.append("the open windows changed")

        return changes

    def _control_observation(self, control):
        try:
            state = self.uia.control_state(control) or {}
        except Exception:
            state = {}

        return state if isinstance(state, dict) else {}

    def _click_observations(self, window, control):
        return {
            "screen": self._screen_observation(),
            "control": self._control_observation(control),
            "window_title": str(getattr(window, "title", "") or ""),
        }

    def _click_changes(self, before, after):
        changes = self._screen_changes(
            before.get("screen") or {}, after.get("screen") or {}
        )
        old_state = before.get("control") or {}
        new_state = after.get("control") or {}

        for key, label in (
            ("value", "the control value changed"),
            ("toggle", "the control was toggled"),
            ("selected", "the control selection changed"),
            ("expanded", "the control expanded or collapsed"),
        ):
            old = old_state.get(key)
            new = new_state.get(key)

            if old != new and (old is not None or new is not None):
                changes.append(label)

        title = before.get("window_title") or ""
        old_titles = (before.get("screen") or {}).get("window_titles") or []
        new_titles = (after.get("screen") or {}).get("window_titles") or []

        if title and title in old_titles and title not in new_titles:
            changes.append("the target window closed")

        return list(dict.fromkeys(changes))

    # ------------------------------------------------------------------
    # Safety checks
    # ------------------------------------------------------------------

    def _control_click_is_risky(self, application, window, control):
        if normalize_control_type(control.control_type) == "hyperlink":
            return True

        name = control.name or ""

        if RISKY_CONTROL.search(name) or SENSITIVE_FIELD.search(name):
            return True

        window_text = (
            f"{getattr(window, 'title', '')} "
            f"{getattr(window, 'process_name', '')}"
        )

        if SENSITIVE_APP.search(application or ""):
            return True

        return bool(SENSITIVE_APP.search(window_text))

    @staticmethod
    def _click_question(application, control_name):
        where = (
            f" in '{application}'" if application else " in the window in front"
        )

        return (
            f"Clicking '{control_name}'{where} may send, delete, submit, "
            "install, or open a link. Say confirm to go ahead."
        )

    def click_control_needs_confirmation(
        self, application="", control_name="", control_type="", index=None
    ):
        """True when clicking this control should ask for a clear yes."""

        name = str(control_name or "")
        app = str(application or "")

        if normalize_control_type(control_type) == "hyperlink":
            return True

        if RISKY_CONTROL.search(name) or SENSITIVE_FIELD.search(name):
            return True

        if SENSITIVE_APP.search(app):
            return True

        try:
            target = self._find_existing_window(app)

            if target is not None:
                window_text = (
                    f"{getattr(target, 'title', '')} "
                    f"{getattr(target, 'process_name', '')}"
                )

                if SENSITIVE_APP.search(window_text):
                    return True

                controls = self.uia.controls(
                    target.handle, include_offscreen=True
                )
                control = select_control(
                    controls, name, control_type, index
                )

                if normalize_control_type(control.control_type) == "hyperlink":
                    return True

                if RISKY_CONTROL.search(control.name or ""):
                    return True

                if SENSITIVE_FIELD.search(control.name or ""):
                    return True
        except Exception:
            pass

        return False

    def type_needs_confirmation(
        self, application="", control_name="", control_type="", window=None
    ):
        """True when typing here changes money, mail or an account."""

        app = str(application or "")
        name = str(control_name or "")

        if SENSITIVE_APP.search(app) or SENSITIVE_FIELD.search(name):
            return True

        target = window

        if target is None:
            try:
                target = self._find_existing_window(app)
            except Exception:
                target = None

        if target is not None:
            window_text = (
                f"{getattr(target, 'title', '')} "
                f"{getattr(target, 'process_name', '')}"
            )

            if SENSITIVE_APP.search(window_text):
                return True

        return False

    # ------------------------------------------------------------------
    # Text and clipboard helpers
    # ------------------------------------------------------------------

    def _checked_text(self, text):
        checker = getattr(self.keyboard, "check_text", None)

        if callable(checker):
            try:
                return checker(text)
            except ControlError:
                raise
            except Exception as error:
                raise ControlError(str(error)) from error

        value = str(text if text is not None else "")
        value = value.replace("\r\n", "\n").replace("\r", "\n")

        if not value.strip():
            raise ControlError("Please say what text I should type.")

        limit = int(getattr(Settings, "CONTROL_MAX_TYPED_CHARS", 400) or 400)

        if len(value) > limit:
            raise ControlError(
                "That text is too long to type. Please give fewer characters."
            )

        return value

    def _insert_text(self, value, window):
        """Paste through the clipboard when possible, else type the keys."""

        clipboard = self.clipboard

        if clipboard is not None:
            previous = None

            try:
                previous = clipboard.read()
            except Exception:
                previous = None

            try:
                clipboard.write(value)
                self._require_foreground(window, "paste")
                self.keyboard.hotkey("ctrl+v")
                self._pause(0.15)
                self._restore_clipboard(clipboard, previous)

                return "clipboard"
            except ControlError:
                self._restore_clipboard(clipboard, previous)

                raise
            except Exception:
                self._restore_clipboard(clipboard, previous)

        self._require_foreground(window, "type")
        self.keyboard.type_text(value)

        return "keyboard"

    @staticmethod
    def _restore_clipboard(clipboard, previous):
        if previous is None:
            return

        try:
            kind, old_text = previous
        except (TypeError, ValueError):
            return

        try:
            if kind == CLIPBOARD_TEXT:
                clipboard.write(old_text)
            elif kind == CLIPBOARD_EMPTY:
                clipboard.write("")
        except Exception:
            pass

    @staticmethod
    def _method_label(method):
        return _METHOD_LABELS.get(method, str(method or "input"))

    # ------------------------------------------------------------------
    # Public structural actions
    # ------------------------------------------------------------------

    def get_screen_state(self):
        """Focused app, open windows and a short list of key controls."""

        self._check_abort()
        focused = None

        try:
            if self.windows is not None:
                focused = self.windows.foreground()
        except Exception:
            focused = None

        windows = []

        try:
            if self.windows is not None:
                windows = list(self.windows.list_windows())
        except Exception:
            windows = []

        rows = [
            {
                "title": str(getattr(window, "title", "") or ""),
                "process": str(getattr(window, "process_name", "") or ""),
            }
            for window in windows
            if getattr(window, "title", "")
        ]
        rows = rows[:15]

        focused_row = None

        if focused is not None:
            focused_row = {
                "title": str(getattr(focused, "title", "") or ""),
                "process": str(getattr(focused, "process_name", "") or ""),
            }

        state_limit = int(
            getattr(Settings, "COMPUTER_USE_STATE_CONTROLS", 12) or 12
        )
        controls = []
        uia_error = ""

        if focused is not None:
            try:
                found = self._scan(
                    focused, include_offscreen=False, limit=state_limit
                )
                controls = [
                    {
                        "id": control.id,
                        "type": control.control_type,
                        "name": control.name,
                        "enabled": bool(control.enabled),
                    }
                    for control in found[:state_limit]
                ]
            except (ControlError, ControlUnavailable) as error:
                uia_error = str(error)

        data = {
            "focused": focused_row,
            "windows": rows,
            "controls": controls,
            "uia_available": not bool(uia_error),
            "uia_error": uia_error,
        }

        parts = []

        if focused_row is not None:
            process = (
                f" ({focused_row['process']})"
                if focused_row["process"]
                else ""
            )
            parts.append(
                f"The window in front is '{focused_row['title']}'{process}."
            )
        else:
            parts.append("I do not see a window in front.")

        if rows:
            titles = ", ".join(f"'{row['title']}'" for row in rows[:8])
            more = "..." if len(rows) > 8 else ""
            parts.append(f"Open windows: {titles}{more}.")

        if controls:
            names = ", ".join(
                f"{control['name'] or 'control ' + str(control['id'])} "
                f"({control['type']})"
                for control in controls[:10]
            )
            more = "..." if len(controls) > 10 else ""
            parts.append(f"Key controls: {names}{more}.")
        elif focused_row is not None and uia_error:
            parts.append("I could not read its controls with UI Automation.")

        return {"message": " ".join(parts), "data": data}

    def list_controls(
        self,
        application="",
        query="",
        control_type="",
        limit=None,
    ):
        """List named controls in an application window."""

        self._check_abort()
        window = self._window_for(application)
        wanted_type = normalize_control_type(control_type)
        needle = str(query or "").strip().lower()
        scan_limit = int(
            getattr(Settings, "COMPUTER_USE_MAX_CONTROLS", 60) or 60
        )
        controls = self._scan(
            window, include_offscreen=False, limit=scan_limit
        )
        selected = []

        for control in controls:
            if (
                wanted_type
                and normalize_control_type(control.control_type) != wanted_type
            ):
                continue

            if needle:
                haystack = " ".join((
                    control.name,
                    control.value,
                    control.automation_id,
                    control.control_type,
                )).lower()

                if needle not in haystack:
                    continue

            selected.append(control)

        total = len(selected)
        result_limit = int(
            limit
            if limit is not None
            else getattr(Settings, "COMPUTER_USE_LIST_LIMIT", 25) or 25
        )
        result_limit = max(1, min(result_limit, 80))
        selected = selected[:result_limit]
        rows = [control.to_dict() for control in selected]
        window_title = str(getattr(window, "title", "") or "")

        if not rows:
            message = (
                f"I found no matching controls in '{window_title}'. The app "
                "may not expose UI Automation controls. Try describe_screen "
                "or a keyboard shortcut instead."
            )
        else:
            examples = ", ".join(
                f"'{control.name or control.automation_id or 'unnamed'}' "
                f"({control.control_type})"
                for control in selected[:15]
            )
            more = (
                f", and {total - 15} more" if total > 15 else ""
            )
            message = (
                f"I found {total} control{'s' if total != 1 else ''} in "
                f"'{window_title}': {examples}{more}."
            )

        return {
            "message": message,
            "data": {
                "application": (
                    canonical_name(application) if application else ""
                ),
                "window": window_title,
                "total": total,
                "controls": rows,
            },
        }

    def click_control(
        self,
        application="",
        control_name="",
        control_type="",
        index=None,
        confirmed=False,
    ):
        """Click a named control: UI Automation first, checked mouse second."""

        self._check_abort()
        name = str(control_name or "").strip()

        if not name:
            raise ControlError("Which control should I click? Please give its name.")

        window = self._window_for(application)
        controls = self._scan(window, include_offscreen=True)
        control = select_control(controls, name, control_type, index)

        if not control.enabled:
            raise ControlError(
                f"The control '{control.name or name}' is disabled."
            )

        if (
            not confirmed
            and self._control_click_is_risky(application, window, control)
        ):
            raise ControlConfirmationRequired(
                self._click_question(application, control.name or name)
            )

        self._require_foreground(window, "click")
        before = self._click_observations(window, control)
        method = self.uia.click(control)
        point = None

        if method is None:
            method = "mouse"
            point = self._raw_click_control(window, control, name)

        self._pause(self._verify_delay())
        after = self._click_observations(window, control)
        changes = self._click_changes(before, after)
        verified = bool(changes)
        label = control.name or name
        method_label = self._method_label(method)
        window_title = str(getattr(window, "title", "") or "")

        if verified:
            message = (
                f"Clicked '{label}' ({control.control_type}) in "
                f"'{window_title}' using {method_label}. I saw that "
                f"{', '.join(changes)}."
            )
        else:
            message = (
                f"I clicked '{label}' ({control.control_type}) in "
                f"'{window_title}' using {method_label}, but I could not see "
                "a change to confirm it."
            )

        data = {
            "application": canonical_name(application) if application else "",
            "window": window_title,
            "control": control.to_dict(),
            "method": method,
            "verified": verified,
            "changes": changes,
        }

        if point is not None:
            data["point"] = {"x": point[0], "y": point[1]}

        return {"message": message, "data": data}

    def _raw_click_control(self, window, control, requested_name):
        if getattr(control, "offscreen", False):
            self.uia.scroll_into_view(control)

            if getattr(control, "offscreen", False):
                raise ControlError(
                    f"The control '{control.name or requested_name}' is not "
                    "on the screen, so I cannot click it with the mouse."
                )

        if not control.has_area():
            raise ControlError(
                f"I could not click '{control.name or requested_name}'. It "
                "has no clickable area on the screen."
            )

        x, y = control.center()

        try:
            x, y = self.mouse.check_point(x, y)
        except ControlError:
            raise
        except Exception as error:
            raise ControlError(str(error)) from error

        self._require_foreground(window, "click")
        self.mouse.click(x, y, button="left", clicks=1)

        return (x, y)

    def type_in_control(
        self,
        application="",
        control_name="",
        text="",
        control_type="",
        index=None,
        clear_first=True,
        confirmed=False,
    ):
        """Put text into a named edit field and verify it was received."""

        self._check_abort()
        name = str(control_name or "").strip()

        if not name:
            raise ControlError(
                "Which field should I type into? Please give its name."
            )

        value = self._checked_text(text)
        window = self._window_for(application)
        controls = self._scan(window, include_offscreen=True)
        control = select_control(controls, name, control_type, index)

        if _control_is_password(control):
            raise ControlError(
                "I will not type into a password field. Please type it "
                "yourself."
            )

        if control.control_type not in EDITABLE_TYPES:
            raise ControlError(
                f"The control '{control.name or name}' "
                f"({control.control_type}) does not accept typed text."
            )

        if (
            not confirmed
            and self.type_needs_confirmation(
                application, control.name or name, control.control_type,
                window=window,
            )
        ):
            raise ControlConfirmationRequired(
                f"Typing into '{control.name or name}' in "
                f"'{getattr(window, 'title', '')}' may change an account, "
                "a payment or a message. Say confirm to go ahead."
            )

        self._require_foreground(window, "type")
        clear_first = bool(clear_first)
        current = ""

        if not clear_first:
            try:
                current = self.uia.read_value(control) or ""
            except Exception:
                current = ""

        target_text = value if clear_first else current + value
        method = None
        sent = False

        try:
            method, sent = self.uia.set_value(control, target_text)
        except ControlError:
            raise
        except Exception:
            method, sent = None, False

        if sent:
            self._pause(self._verify_delay())
            readback = self.uia.read_value(control)

            if readback == target_text:
                return self._text_result(
                    application, window, control, value, "value_pattern",
                    True, name,
                )

        # Layer 1 fallback: click the real control, then paste or type.
        if getattr(control, "offscreen", False):
            self.uia.scroll_into_view(control)

            if getattr(control, "offscreen", False):
                raise ControlError(
                    f"The field '{control.name or name}' is not on the "
                    "screen, so I cannot click it."
                )

        self._require_foreground(window, "type")
        self._raw_click_control(window, control, name)
        self._pause(self._pause_delay())
        self._require_foreground(window, "type")

        if clear_first:
            self.keyboard.hotkey("ctrl+a")
            self._pause(0.05)

        method = self._insert_text(value, window)
        self._pause(self._verify_delay())
        readback = self.uia.read_value(control)
        verified = readback == target_text

        if not verified:
            try:
                fresh = select_control(
                    self._scan(window, include_offscreen=True),
                    control.name or name,
                    control.control_type,
                    index,
                )
                readback = self.uia.read_value(fresh)
                verified = readback == target_text
            except Exception:
                pass

        return self._text_result(
            application, window, control, value, method, verified, name
        )

    def _text_result(
        self, application, window, control, typed_text, method, verified,
        requested_name="",
    ):
        label = control.name or requested_name
        preview = _preview(typed_text, 60)
        method_label = self._method_label(method)
        window_title = str(getattr(window, "title", "") or "")

        if verified:
            message = (
                f"Typed '{preview}' into '{label}' ({control.control_type}) "
                f"in '{window_title}' using {method_label} and verified it."
            )
        else:
            message = (
                f"I typed '{preview}' into '{label}' ({control.control_type}) "
                f"in '{window_title}' using {method_label}, but I could not "
                "verify the field content."
            )

        return {
            "message": message,
            "data": {
                "application": (
                    canonical_name(application) if application else ""
                ),
                "window": window_title,
                "control": control.to_dict(
                    include_value=not _control_is_password(control)
                ),
                "method": method,
                "verified": bool(verified),
                "characters": len(typed_text),
            },
        }

    # ------------------------------------------------------------------
    # Public raw and app actions
    # ------------------------------------------------------------------

    def open_app(self, application):
        """Open or focus an app and verify it is in front."""

        self._check_abort()
        name = str(application or "").strip()

        if not name:
            raise ControlError("Which application should I open?")

        window = self._window_for(name)

        return {
            "message": (
                f"Switched to '{getattr(window, 'title', '')}' "
                f"({canonical_name(name)})."
            ),
            "data": {
                "application": canonical_name(name),
                "title": str(getattr(window, "title", "") or ""),
                "process": str(getattr(window, "process_name", "") or ""),
                "focused": True,
            },
        }

    def type_text(self, application="", text="", confirmed=True):
        """Type into the focused window after a focus check."""

        self._check_abort()
        value = self._checked_text(text)
        window = self._window_for(application)
        self._require_foreground(window, "type")
        before = self._screen_observation()
        method = self._insert_text(value, window)
        self._pause(self._verify_delay())
        changes = self._screen_changes(before, self._screen_observation())
        verified = bool(changes)
        preview = _preview(value, 60)
        window_title = str(getattr(window, "title", "") or "")
        message = (
            f"Typed '{preview}' in '{window_title}' using "
            f"{self._method_label(method)}."
        )

        if verified:
            message += f" I saw that {', '.join(changes)}."

        return {
            "message": message,
            "data": {
                "application": (
                    canonical_name(application) if application else ""
                ),
                "window": window_title,
                "characters": len(value),
                "method": method,
                "verified": verified,
                "focused": True,
            },
        }

    def key_combo(self, keys, application="", confirmed=False):
        """Press a keyboard shortcut after a focus check."""

        self._check_abort()
        needs = False

        try:
            checker = getattr(self.keyboard, "needs_confirmation", None)

            if callable(checker):
                needs = bool(checker(keys))
            else:
                normalized = tuple(normalize_keys(keys))
                needs = normalized in (
                    ("alt", "f4"), ("win", "l"), ("alt", "shift", "delete"),
                )
        except ControlError:
            raise
        except Exception:
            needs = False

        if needs and not confirmed:
            raise ControlConfirmationRequired(
                "That shortcut can close a window or lock the computer. Say "
                "confirm to run it."
            )

        window = self._window_for(application)
        self._require_foreground(window, "press keys")
        before = self._screen_observation()
        names = self.keyboard.hotkey(keys)
        self._pause(self._verify_delay())
        changes = self._screen_changes(before, self._screen_observation())
        window_title = str(getattr(window, "title", "") or "")

        if isinstance(names, (tuple, list)):
            spoken = " plus ".join(str(part) for part in names)
        else:
            spoken = str(names or keys)

        message = f"Pressed {spoken} in '{window_title}'."

        if changes:
            message += f" I saw that {', '.join(changes)}."

        return {
            "message": message,
            "data": {
                "application": (
                    canonical_name(application) if application else ""
                ),
                "window": window_title,
                "keys": spoken,
                "verified": bool(changes),
                "changes": changes,
                "focused": True,
            },
        }

    def press_key(self, key, application="", confirmed=False):
        """Press one key after a focus check. Enter and Delete need a yes."""

        self._check_abort()
        raw = " ".join(str(key or "").strip().lower().split())

        if not raw:
            raise ControlError("Which key should I press?")

        if raw in DANGEROUS_KEYS and not confirmed:
            raise ControlConfirmationRequired(
                f"Pressing '{raw}' may submit or delete something. Say "
                "confirm to press it."
            )

        window = self._window_for(application)
        self._require_foreground(window, "press keys")
        before = self._screen_observation()
        name = self.keyboard.press(raw)
        self._pause(self._verify_delay())
        changes = self._screen_changes(before, self._screen_observation())
        window_title = str(getattr(window, "title", "") or "")
        message = f"Pressed {name or raw} in '{window_title}'."

        if changes:
            message += f" I saw that {', '.join(changes)}."

        return {
            "message": message,
            "data": {
                "application": (
                    canonical_name(application) if application else ""
                ),
                "window": window_title,
                "key": str(name or raw),
                "verified": bool(changes),
                "changes": changes,
                "focused": True,
            },
        }

    # ------------------------------------------------------------------
    # Vision fallback (local model only)
    # ------------------------------------------------------------------

    def vision_click(self, description, confirmed=False):
        """Find one element by sight with the local model, then click it."""

        self._check_abort()
        desc = " ".join(str(description or "").split())

        if not desc:
            raise ControlError("What should I look for on the screen?")

        if not getattr(Settings, "SCREEN_CAPTURE_ENABLED", True):
            raise ControlError("Screen capture is turned off in the settings.")

        if self.screen is None or self.vision is None:
            raise ControlError(
                "The local vision fallback is not available right now."
            )

        if not confirmed:
            raise ControlConfirmationRequired(
                "I will take one screenshot, ask the local vision model to "
                "find that element, and click it. Say confirm to go ahead."
            )

        capture = None

        try:
            try:
                capture = self.screen.capture()
            except ControlError:
                raise
            except Exception as error:
                raise ControlError(
                    "I could not capture the screen for the vision fallback."
                ) from error

            width = int(getattr(capture, "width", 0) or 0)
            height = int(getattr(capture, "height", 0) or 0)

            if width <= 0 or height <= 0:
                raise ControlError(
                    "I could not read the screenshot size, so I did not click."
                )

            try:
                model_id, _status = self.vision.resolve_model()
            except Exception as error:
                raise ControlError(
                    "I could not check for a local vision model."
                ) from error

            if not model_id:
                raise ControlError(
                    "No local vision model is loaded in LM Studio, so I "
                    "cannot locate things by sight. Use the app controls or "
                    "a keyboard shortcut instead."
                )

            prompt = (
                "This is a screenshot of a Windows desktop, "
                f"{width} by {height} pixels. Find the UI element described "
                f"as: {desc}. Reply with JSON only: "
                '{"found": true, "x": <pixel>, "y": <pixel>, "thought": "..."} '
                'or {"found": false, "thought": "..."}. Use absolute pixel '
                "coordinates inside the image. Do not guess."
            )

            try:
                answer = self.vision.client.analyse(
                    str(getattr(capture, "path", "")),
                    question=prompt,
                    model=model_id,
                )
            except Exception as error:
                message = str(error).strip()

                if not message:
                    message = "The local vision model did not answer."

                raise ControlError(message) from error

            data = clean_json(answer)

            if not isinstance(data, dict) or data.get("found") is False:
                raise ControlError(
                    f"I could not find '{_preview(desc, 60)}' on the screen."
                )

            try:
                x = int(data.get("x"))
                y = int(data.get("y"))
            except (TypeError, ValueError):
                raise ControlError(
                    "The vision model did not give usable coordinates."
                ) from None

            if not (0 <= x < width and 0 <= y < height):
                raise ControlError(
                    "The vision model pointed outside the screenshot, so I "
                    "did not click."
                )

            try:
                x, y = self.mouse.check_point(x, y)
            except ControlError:
                raise
            except Exception as error:
                raise ControlError(str(error)) from error

            before = self._screen_observation()
            self.mouse.click(x, y, button="left", clicks=1)
            self._pause(self._verify_delay())
            changes = self._screen_changes(before, self._screen_observation())
            verified = bool(changes)

            if verified:
                message = (
                    f"I clicked at {x}, {y} for '{_preview(desc, 60)}' with "
                    f"the local vision model and saw that "
                    f"{', '.join(changes)}."
                )
            else:
                message = (
                    f"I clicked at {x}, {y} for '{_preview(desc, 60)}' with "
                    "the local vision model, but I could not confirm a "
                    "visible change."
                )

            return {
                "message": message,
                "data": {
                    "description": desc,
                    "x": x,
                    "y": y,
                    "width": width,
                    "height": height,
                    "model": str(model_id),
                    "method": "vision",
                    "verified": verified,
                    "changes": changes,
                },
            }
        finally:
            if capture is not None:
                try:
                    self.screen.discard(capture)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Decide-act loop
    # ------------------------------------------------------------------

    def action_needs_confirmation(self, action, arguments):
        arguments = arguments if isinstance(arguments, dict) else {}
        app = str(arguments.get("application") or arguments.get("app") or "")

        if action == "click_control":
            return self.click_control_needs_confirmation(
                app,
                str(
                    arguments.get("control_name")
                    or arguments.get("control")
                    or ""
                ),
                str(arguments.get("control_type") or ""),
                arguments.get("index"),
            )

        if action == "type_in_control":
            return self.type_needs_confirmation(
                app,
                str(
                    arguments.get("control_name")
                    or arguments.get("control")
                    or ""
                ),
                str(arguments.get("control_type") or ""),
            )

        if action == "click_visible":
            return True

        if action == "key_combo":
            keys = arguments.get("keys") or ""

            try:
                checker = getattr(self.keyboard, "needs_confirmation", None)

                return bool(checker(keys)) if callable(checker) else False
            except Exception:
                return True

        if action == "press_key":
            key = str(
                arguments.get("key") or arguments.get("keys") or ""
            ).strip().lower()

            return key in DANGEROUS_KEYS

        return False

    def execute_action(self, action, arguments, confirmed=False):
        """Run one action from the decide-act loop, with checked arguments."""

        arguments = arguments if isinstance(arguments, dict) else {}

        def value(name):
            return arguments.get(name) if arguments.get(name) is not None else ""

        def app_name():
            return str(arguments.get("application") or arguments.get("app") or "")

        if action == "get_screen_state":
            return self.get_screen_state()

        if action == "open_app":
            return self.open_app(app_name())

        if action == "list_controls":
            return self.list_controls(
                application=app_name(),
                query=str(value("query")),
                control_type=str(value("control_type")),
            )

        if action == "click_control":
            index = arguments.get("index")

            return self.click_control(
                application=app_name(),
                control_name=str(
                    arguments.get("control_name")
                    or arguments.get("control")
                    or ""
                ),
                control_type=str(value("control_type")),
                index=None if index is None else index,
                confirmed=confirmed,
            )

        if action == "type_in_control":
            index = arguments.get("index")

            return self.type_in_control(
                application=app_name(),
                control_name=str(
                    arguments.get("control_name")
                    or arguments.get("control")
                    or ""
                ),
                text=arguments.get("text", ""),
                control_type=str(value("control_type")),
                index=None if index is None else index,
                confirmed=confirmed,
            )

        if action == "type_text":
            return self.type_text(
                application=app_name(),
                text=arguments.get("text", ""),
                confirmed=confirmed,
            )

        if action == "key_combo":
            keys = arguments.get("keys") or ""

            if isinstance(keys, (list, tuple)):
                keys = "+".join(str(part) for part in keys)

            return self.key_combo(
                str(keys),
                application=app_name(),
                confirmed=confirmed,
            )

        if action == "press_key":
            key = arguments.get("key") or arguments.get("keys") or ""

            return self.press_key(
                str(key),
                application=app_name(),
                confirmed=confirmed,
            )

        if action == "click_visible":
            description = (
                arguments.get("description")
                or arguments.get("target")
                or arguments.get("text")
                or ""
            )

            return self.vision_click(str(description), confirmed=confirmed)

        raise ControlError("That action is not allowed.")

    def _decide_next(self, goal, state, history, step, limit, model):
        state_data = state.get("data") if isinstance(state, dict) else {}
        state_text = json.dumps(state_data, ensure_ascii=False, default=str)

        if len(state_text) > 5000:
            state_text = state_text[:5000] + "..."

        lines = []

        for entry in history[-6:]:
            outcome = "ok" if entry.get("ok") else "error"
            lines.append(
                f"step {entry.get('step')}: {entry.get('action')} -> "
                f"{outcome}: {entry.get('message', '')}"
            )

        prompt = (
            f"Goal: {goal}\nStep {step} of {limit}.\n"
            f"Screen state: {state_text}\n"
            "Recent steps:\n" + ("\n".join(lines) or "none")
        )

        try:
            answer = model.generate(
                [
                    {"role": "system", "content": TASK_SYSTEM},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.0,
            )
        except Exception:
            return None

        data = clean_json(answer)

        if not isinstance(data, dict):
            return None

        action = str(data.get("action") or data.get("tool") or "").strip()

        if action == "done":
            return {
                "action": "done",
                "summary": str(data.get("summary") or data.get("thought") or ""),
            }

        if action not in TASK_ACTIONS:
            return None

        arguments = data.get("arguments")

        if arguments is None:
            arguments = {}

        if not isinstance(arguments, dict):
            return None

        return {
            "action": action,
            "arguments": arguments,
            "thought": str(data.get("thought") or ""),
        }

    def run_task(
        self,
        goal,
        max_steps=None,
        should_stop=None,
        confirm=None,
        llm=None,
    ):
        """See the screen, pick one action, run it, and repeat.

        Stops at `max_steps` (15 by default), on a kill-switch, on a repeated
        failed action, or when the model says done. Risky steps need a yes.
        `confirm(question, action, arguments)` returns True to go ahead.
        """

        if self._aborted.is_set():
            return {
                "message": "Stopped.",
                "data": {"status": "aborted", "steps": 0},
            }

        goal_text = " ".join(str(goal or "").split())

        if not goal_text:
            return {
                "message": "Please tell me what task to do.",
                "data": {"status": "invalid"},
            }

        model = llm if llm is not None else self.llm

        if model is None:
            return {
                "message": (
                    "I need the local language model to plan this computer "
                    "task."
                ),
                "data": {"status": "unavailable"},
            }

        try:
            limit = int(max_steps if max_steps is not None else self.max_steps)
        except (TypeError, ValueError):
            limit = int(self.max_steps)

        limit = max(1, limit)
        history = []
        failed = set()
        last_message = ""

        for step in range(1, limit + 1):
            if self._aborted.is_set():
                return {
                    "message": "Stopped.",
                    "data": {"status": "aborted", "steps": step - 1},
                }

            if callable(should_stop):
                try:
                    if should_stop():
                        return {
                            "message": "Stopped.",
                            "data": {
                                "status": "aborted",
                                "steps": step - 1,
                            },
                        }
                except Exception:
                    pass

            state = self.get_screen_state()
            decision = self._decide_next(
                goal_text, state, history, step, limit, model
            )

            if decision is None:
                tail = (" " + last_message.strip()) if last_message else ""

                return {
                    "message": (
                        "I could not choose a safe next action, so I stopped."
                        + tail
                    ),
                    "data": {
                        "status": "invalid_action",
                        "steps": step - 1,
                    },
                }

            action = decision["action"]

            if action == "done":
                return {
                    "message": decision.get("summary") or "Done.",
                    "data": {
                        "status": "done",
                        "steps": step - 1,
                        "thought": decision.get("thought", ""),
                    },
                }

            arguments = decision["arguments"]
            signature = action + "|" + json.dumps(
                arguments, sort_keys=True, ensure_ascii=True, default=str
            )

            if signature in failed:
                return {
                    "message": (
                        "I stopped because the same action failed and I "
                        "would only repeat it. " + last_message
                    ),
                    "data": {"status": "blocked", "steps": step - 1},
                }

            question = (
                "That action may send, delete, submit, install or change "
                "something important. Say confirm to go ahead."
            )

            if self.action_needs_confirmation(action, arguments):
                if confirm is None:
                    return {
                        "message": question,
                        "data": {
                            "status": "confirmation_required",
                            "action": action,
                            "arguments": arguments,
                            "steps": step - 1,
                        },
                    }

                try:
                    allowed = bool(confirm(question, action, arguments))
                except TypeError:
                    try:
                        allowed = bool(confirm(question))
                    except Exception:
                        allowed = False
                except Exception:
                    allowed = False

                if not allowed:
                    return {
                        "message": "Okay, I cancelled that.",
                        "data": {"status": "cancelled", "steps": step - 1},
                    }

            try:
                result = self.execute_action(
                    action, arguments, confirmed=True
                )
            except ControlConfirmationRequired as error:
                last_message = str(error)
                failed.add(signature)
                history.append({
                    "step": step, "action": action,
                    "arguments": arguments, "ok": False,
                    "message": last_message,
                })
                continue
            except (ControlError, ControlUnavailable, WindowError) as error:
                last_message = str(error)
                failed.add(signature)
                history.append({
                    "step": step, "action": action,
                    "arguments": arguments, "ok": False,
                    "message": last_message,
                })
                continue
            except Exception:
                last_message = "That action failed."
                failed.add(signature)
                history.append({
                    "step": step, "action": action,
                    "arguments": arguments, "ok": False,
                    "message": last_message,
                })
                continue

            last_message = str((result or {}).get("message") or "")
            history.append({
                "step": step, "action": action,
                "arguments": arguments, "ok": True,
                "message": last_message,
            })

        return {
            "message": (
                f"I stopped after {limit} steps. The last result was: "
                f"{last_message}"
            ),
            "data": {"status": "step_limit", "steps": limit},
        }


# ----------------------------------------------------------------------
# Unified tool registry
# ----------------------------------------------------------------------


def _checked(function):
    """Turn a control error into a clear, safe tool error."""

    def wrapper(**arguments):
        try:
            return function(**arguments)
        except (ApplicationTargetError, WindowError) as error:
            raise InvalidArguments(str(error)) from error
        except (ControlError, ControlUnavailable) as error:
            raise InvalidArguments(str(error)) from error
        except OSError as error:
            raise ToolFailed(
                "Windows refused the desktop action. Check that a desktop "
                "is available."
            ) from error

    wrapper.__name__ = getattr(function, "__name__", "tool")

    return wrapper


def build_computer_use_registry(
    registry=None,
    agent=None,
    permission=PERMISSION,
):
    """Register structural desktop tools, plus vision if one is attached."""

    registry = registry if registry is not None else ToolRegistry()
    agent = agent if agent is not None else ComputerUseAgent()

    def get_screen_state():
        return agent.get_screen_state()

    def list_app_controls(
        application=None, query=None, control_type=None, limit=25
    ):
        return agent.list_controls(
            application=application or "",
            query=query or "",
            control_type=control_type or "",
            limit=limit,
        )

    def click_control(
        application=None, control_name=None, control_type=None, index=None
    ):
        return agent.click_control(
            application=application or "",
            control_name=control_name or "",
            control_type=control_type or "",
            index=index,
            confirmed=True,
        )

    def type_in_control(
        application=None,
        control_name=None,
        text=None,
        control_type=None,
        index=None,
        clear_first=True,
    ):
        return agent.type_in_control(
            application=application or "",
            control_name=control_name or "",
            text=text,
            control_type=control_type or "",
            index=index,
            clear_first=bool(clear_first),
            confirmed=True,
        )

    registry.register(Tool(
        name="get_screen_state",
        description=(
            "Read the focused window title, the open windows and a short "
            "list of key UI controls (buttons, menu items, edit fields). "
            "Takes no screenshot and moves nothing. Start here before acting "
            "in an app."
        ),
        handler=_checked(get_screen_state),
        parameters=(),
        permissions=(permission,),
        category="desktop",
    ))

    registry.register(Tool(
        name="list_app_controls",
        description=(
            "List named UI Automation controls (buttons, menu items, edit "
            "fields, tabs and links) in an application window. Brings the "
            "app to the front, opening it if needed. Use these names with "
            "click_control or type_in_control."
        ),
        handler=_checked(list_app_controls),
        parameters=(
            Parameter(
                "application", "string",
                "The application name, for example Notepad or Calculator",
                required=False, max_length=60,
            ),
            Parameter(
                "query", "string",
                "Optional text to filter controls by name or value",
                required=False, max_length=80,
            ),
            Parameter(
                "control_type", "string",
                "Optional control type, for example Button or Edit",
                required=False, max_length=30,
            ),
            Parameter(
                "limit", "integer",
                "Largest number of controls to return (1 to 80)",
                required=False, default=25, minimum=1, maximum=80,
            ),
        ),
        permissions=(permission,),
        category="desktop",
    ))

    registry.register(Tool(
        name="click_control",
        description=(
            "Click a named control in an app with Windows UI Automation, "
            "with a checked mouse click at the control's centre as a "
            "fallback. Prefer a keyboard shortcut such as press_shortcut "
            "ctrl+s when it does the same job. Risky controls (send, "
            "delete, submit, buy, install, links) ask for confirmation "
            "first and the result is checked afterwards."
        ),
        handler=_checked(click_control),
        parameters=(
            Parameter(
                "control_name", "string",
                "The control name, for example Save or Search",
                min_length=1, max_length=120,
            ),
            Parameter(
                "application", "string",
                "The application name, for example Notepad",
                required=False, max_length=60,
            ),
            Parameter(
                "control_type", "string",
                "Optional control type, for example Button or Edit",
                required=False, max_length=30,
            ),
            Parameter(
                "index", "integer",
                "Optional index when several controls have the same name",
                required=False, minimum=0, maximum=50,
            ),
        ),
        permissions=(permission,),
        category="desktop",
        destructive=True,
        confirm_message=(
            "That control may send, delete, submit, install or open a "
            "link. Say confirm to click it."
        ),
        confirm_if=lambda arguments: agent.click_control_needs_confirmation(
            arguments.get("application") or "",
            arguments.get("control_name") or "",
            arguments.get("control_type") or "",
            arguments.get("index"),
        ),
    ))

    registry.register(Tool(
        name="type_in_control",
        description=(
            "Put text into a named edit field or document in an app. Uses "
            "the UI Automation value pattern, else a checked mouse click "
            "and clipboard paste. Never types into a password field. "
            "Does not press Enter or submit."
        ),
        handler=_checked(type_in_control),
        parameters=(
            Parameter(
                "control_name", "string",
                "The field name, for example File name or Message",
                min_length=1, max_length=120,
            ),
            Parameter(
                "text", "string",
                "The text to put into the field",
                min_length=1,
                max_length=Settings.CONTROL_MAX_TYPED_CHARS,
            ),
            Parameter(
                "application", "string",
                "The application name, for example Notepad",
                required=False, max_length=60,
            ),
            Parameter(
                "control_type", "string",
                "Optional control type, for example Edit",
                required=False, max_length=30,
            ),
            Parameter(
                "index", "integer",
                "Optional index when several fields have the same name",
                required=False, minimum=0, maximum=50,
            ),
            Parameter(
                "clear_first", "boolean",
                "Replace the current text (true, default) or add to it",
                required=False, default=True,
            ),
        ),
        permissions=(permission,),
        category="desktop",
        destructive=True,
        confirm_message=(
            "Typing there may change a message, a payment or an account. "
            "Say confirm to type it."
        ),
        confirm_if=lambda arguments: agent.type_needs_confirmation(
            arguments.get("application") or "",
            arguments.get("control_name") or "",
            arguments.get("control_type") or "",
        ),
    ))

    if agent.screen is not None and agent.vision is not None:
        def click_visible(description=None):
            return agent.vision_click(description or "", confirmed=True)

        registry.register(Tool(
            name=VISION_TOOL,
            description=(
                "Vision fallback for apps with no usable UI Automation "
                "controls: takes one screenshot, asks the local vision "
                "model where the described element is, and clicks those "
                "coordinates. Asks confirmation first and deletes the "
                "screenshot. Use only when list_app_controls fails."
            ),
            handler=_checked(click_visible),
            parameters=(
                Parameter(
                    "description", "string",
                    "What to click, described by its look or label",
                    min_length=1, max_length=200,
                ),
            ),
            permissions=(permission, "screen"),
            category="desktop",
            destructive=True,
            confirm_message=(
                "I will take one screenshot, ask the local vision model to "
                "find that element, and click those coordinates. Say "
                "confirm to go ahead."
            ),
        ))

    return registry


__all__ = (
    "CONTROL_TYPE_NAMES",
    "ComputerUseAgent",
    "ControlConfirmationRequired",
    "INTERACTIVE_TYPE_IDS",
    "PERMISSION",
    "STRUCTURAL_TOOLS",
    "TOOL_NAMES",
    "UiAutomation",
    "UiControl",
    "VISION_TOOL",
    "build_computer_use_registry",
    "enable_dpi_awareness",
    "normalize_control_name",
    "normalize_control_type",
    "select_control",
)

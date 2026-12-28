"""
Combined desktop controller tests.

Every mouse, keyboard, window, clipboard, UI Automation, screen and vision
call is faked. Nothing moves the real cursor, types on the computer or
contacts LM Studio. The parser and registry tests use the same fakes.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from computer_control.app_focus import AppFocus, ApplicationTargetError
from computer_control.app_launcher import LaunchResult
from computer_control.clipboard import EMPTY as CLIPBOARD_EMPTY
from computer_control.clipboard import TEXT as CLIPBOARD_TEXT
from computer_control.computer_use import (
    ComputerUseAgent,
    ControlConfirmationRequired,
    UiControl,
    build_computer_use_registry,
    enable_dpi_awareness,
    normalize_control_name,
    normalize_control_type,
    select_control,
)
from computer_control.control_commands import (
    ControlController,
    looks_like_control_request,
    parse_control_command,
    parse_control_sequence,
)
from computer_control.control_errors import ControlError
from computer_control.keyboard import KeyboardControl
from computer_control.mouse import MouseControl
from computer_control.ocr import OcrEngine
from computer_control.screen import Capture, ScreenCapture
from computer_control.window_backend import WindowInfo
from computer_control.window_manager import WindowManager
from config.applications import ApplicationRegistry
from config.settings import Settings
from tools.audit import ToolAuditLog
from tools.errors import InvalidArguments
from tools.executor import ToolExecutor
from tools.permissions import PermissionPolicy
from tools.registry import ToolRegistry


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class FakeMouseBackend:
    def __init__(self, size=(1920, 1080), position=(10, 20)):
        self._size = size
        self._position = position
        self.calls = []
        self.on_click = None

    def size(self):
        return self._size

    def position(self):
        return self._position

    def move_to(self, x, y):
        self.calls.append(("move", x, y))
        self._position = (x, y)

    def click(self, x, y, button="left", clicks=1):
        self.calls.append(("click", x, y, button, clicks))
        self._position = (x, y)

        if callable(self.on_click):
            self.on_click(x, y, button, clicks)

    def drag_to(self, x, y, button="left"):
        self.calls.append(("drag", x, y, button))
        self._position = (x, y)

    def scroll(self, amount):
        self.calls.append(("scroll", amount))


class FakeKeyboardBackend:
    def __init__(self):
        self.calls = []
        self.on_hotkey = None
        self.on_type = None

    def type_text(self, text):
        self.calls.append(("type", text))

        if callable(self.on_type):
            self.on_type(text)

    def press(self, key):
        self.calls.append(("press", key))

    def hotkey(self, keys):
        keys = tuple(keys)
        self.calls.append(("hotkey", keys))

        if callable(self.on_hotkey):
            self.on_hotkey(keys)


class FakeWindowBackend:
    def __init__(self, windows=(), front=None):
        self.windows = list(windows)
        self.front = front if front is not None else (
            self.windows[0] if self.windows else None
        )
        self.focus_calls = []
        self.closed = []

    def list_windows(self):
        return list(self.windows)

    def foreground(self):
        return self.front

    def focus(self, window):
        self.focus_calls.append(window.handle)
        self.front = window

    def minimize(self, window):
        pass

    def maximize(self, window):
        pass

    def restore(self, window):
        pass

    def close(self, window):
        self.closed.append(window.handle)
        self.windows = [
            item for item in self.windows if item.handle != window.handle
        ]

        if self.front is not None and self.front.handle == window.handle:
            self.front = self.windows[0] if self.windows else None


class FakeLauncher:
    def __init__(self):
        self.opened = []

    def open_app(self, key):
        self.opened.append(key)

        return LaunchResult(False, "not opened in this test")


class FakeClipboard:
    def __init__(self, kind=CLIPBOARD_TEXT, text="old clipboard"):
        self.kind = kind
        self.text = text
        self.writes = []
        self.reads = 0

    def read(self):
        self.reads += 1

        return self.kind, self.text

    def write(self, text):
        self.writes.append(text)
        self.text = str(text)
        self.kind = CLIPBOARD_TEXT if self.text != "" else CLIPBOARD_EMPTY

    def clear(self):
        self.write("")


class FakeUIA:
    def __init__(self, controls=None):
        self.controls_by_handle = {900: list(controls or [])}
        self.click_method = "invoke"
        self.on_click = None
        self.value_rejects = False
        self.clicked = []
        self.set_values = []
        self.scrolled = []
        self.scans = []
        self.states = {}

    def controls(self, handle, include_offscreen=False, limit=None):
        self.scans.append((handle, include_offscreen, limit))
        items = self.controls_by_handle.get(handle, [])

        if not include_offscreen:
            items = [item for item in items if not item.offscreen]

        if limit is not None:
            items = items[:limit]

        return list(items)

    def read_value(self, control):
        return "" if control.password else control.value

    def control_state(self, control):
        extra = self.states.get(control.id, {})

        return {
            "value": None if control.password else control.value,
            "toggle": extra.get("toggle"),
            "selected": extra.get("selected"),
            "expanded": extra.get("expanded"),
        }

    def click(self, control):
        if self.click_method is None:
            return None

        self.clicked.append(control.name)

        if callable(self.on_click):
            self.on_click(control)

        return self.click_method

    def set_value(self, control, text):
        self.set_values.append((control.name, text))

        if self.value_rejects:
            return None, False

        control.value = text

        return "value_pattern", True

    def scroll_into_view(self, control):
        self.scrolled.append(control.name)

        return True


class FakeScreenBackend:
    def size(self):
        return 1920, 1080

    def grab(self, all_screens=False):  # pragma: no cover - never reached
        raise OSError("the test never captures the screen")

    def save(self, image, path):  # pragma: no cover - never reached
        pass


class FakeOcrReader:
    def read(self, path):  # pragma: no cover - never reached
        return ""


class FakeScreen:
    def __init__(self):
        self.capture_calls = 0
        self.discarded = []

    def capture(self):
        self.capture_calls += 1

        return Capture(
            Path(tempfile.gettempdir()) / "jarvis_test_screen.png",
            1920,
            1080,
        )

    def discard(self, capture):
        self.discarded.append(capture.path)

        return True


class FakeVisionClient:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def analyse(self, image_path, question=None, model=None):
        self.calls.append((image_path, question, model))

        if isinstance(self.answer, Exception):
            raise self.answer

        return self.answer


class FakeVision:
    def __init__(self, answer=None, model="qwen2.5-vl-7b"):
        self.model = model
        self.client = FakeVisionClient(
            answer
            if answer is not None
            else '{"found": true, "x": 140, "y": 215, "thought": "save"}'
        )

    def resolve_model(self):
        return self.model, "ready" if self.model else "unloaded"


class ScriptedModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0
        self.messages = []

    def generate(self, messages, temperature=None):
        self.calls += 1
        self.messages.append([dict(message) for message in messages])

        if not self.replies:
            return '{"action": "done", "summary": "Finished."}'

        return self.replies.pop(0)


def make_control(
    control_id,
    control_type,
    name,
    value="",
    bounds=None,
    enabled=True,
    password=False,
    offscreen=False,
    automation_id="",
    class_name="",
):
    bounds = bounds or {
        "left": 100 + control_id * 10,
        "top": 50,
        "width": 40,
        "height": 20,
    }

    return UiControl(
        id=control_id,
        control_type=control_type,
        type_id=0,
        name=name,
        value=value,
        bounds=bounds,
        enabled=enabled,
        password=password,
        offscreen=offscreen,
        automation_id=automation_id,
        class_name=class_name,
    )


def default_controls():
    return [
        make_control(
            0, "Button", "Save",
            bounds={"left": 100, "top": 200, "width": 80, "height": 30},
        ),
        make_control(1, "Button", "Send"),
        make_control(
            2, "Edit", "Name",
            bounds={"left": 300, "top": 100, "width": 200, "height": 25},
        ),
        make_control(3, "Button", "Apply", enabled=False),
        make_control(4, "Hyperlink", "Help"),
        make_control(5, "Edit", "Password", password=True, class_name="Edit"),
        make_control(
            6, "MenuItem", "File",
            bounds={"left": 10, "top": 10, "width": 50, "height": 20},
        ),
        make_control(7, "Edit", "Hidden", offscreen=True),
    ]


def make_agent(
    controls=None,
    windows=None,
    clipboard=None,
    uia=None,
    screen=None,
    vision=None,
    llm=None,
):
    window = WindowInfo(900, "Untitled - Notepad", "notepad.exe", 1234)
    windows = list(windows) if windows is not None else [window]
    backend = FakeWindowBackend(windows, front=windows[0])
    wm = WindowManager(backend=backend)
    launcher = FakeLauncher()
    focus = AppFocus(
        windows=wm,
        launcher=launcher,
        registry=ApplicationRegistry(),
        sleeper=lambda seconds: None,
        wait=0,
        poll=0,
    )
    mouse_backend = FakeMouseBackend()
    keyboard_backend = FakeKeyboardBackend()
    mouse = MouseControl(backend=mouse_backend)
    keyboard = KeyboardControl(backend=keyboard_backend)
    uia = uia if uia is not None else FakeUIA(
        controls if controls is not None else default_controls()
    )
    agent = ComputerUseAgent(
        focus=focus,
        windows=wm,
        mouse=mouse,
        keyboard=keyboard,
        uia=uia,
        clipboard=clipboard,
        screen=screen,
        ocr=OcrEngine(reader=FakeOcrReader()),
        vision=vision,
        llm=llm,
        sleeper=lambda seconds: None,
    )

    return SimpleNamespace(
        agent=agent,
        backend=backend,
        wm=wm,
        focus=focus,
        mouse_backend=mouse_backend,
        keyboard_backend=keyboard_backend,
        uia=uia,
        window=window,
        launcher=launcher,
    )


def find_control(uia, name):
    for control in uia.controls_by_handle[900]:
        if control.name == name:
            return control

    raise AssertionError(f"no fake control named {name}")


def make_executor(registry, granted=("computer", "screen")):
    return ToolExecutor(
        registry,
        policy=PermissionPolicy(granted=frozenset(granted)),
        audit=ToolAuditLog(limit=50),
    )


# ----------------------------------------------------------------------
# Helpers and selection
# ----------------------------------------------------------------------


class HelperTests(unittest.TestCase):

    def test_dpi_awareness_setup_is_best_effort_and_repeatable(self):
        from computer_control import computer_use

        with patch.object(computer_use, "_DPI_AWARENESS_SET", False), patch.object(
            computer_use.sys, "platform", "linux"
        ):
            self.assertFalse(enable_dpi_awareness())
            self.assertTrue(enable_dpi_awareness())

    def test_normalizes_control_types(self):
        self.assertEqual(normalize_control_type("Button"), "button")
        self.assertEqual(normalize_control_type("text box"), "edit")
        self.assertEqual(normalize_control_type("TextBox"), "edit")
        self.assertEqual(normalize_control_type("check box"), "checkbox")
        self.assertEqual(normalize_control_type("Combo Box"), "combobox")
        self.assertEqual(normalize_control_type("Link"), "hyperlink")
        self.assertEqual(normalize_control_type("menu item"), "menuitem")
        self.assertEqual(normalize_control_type("control"), "")

    def test_normalizes_control_names(self):
        self.assertEqual(normalize_control_name("&Save..."), "save")
        self.assertEqual(normalize_control_name("  File   name: "), "file name:")
        self.assertEqual(normalize_control_name("SAVE"), "save")

    def test_selects_exact_before_partial_and_uses_type(self):
        controls = [
            make_control(0, "Button", "Save as"),
            make_control(1, "Button", "Save"),
        ]

        chosen = select_control(controls, "save")

        self.assertEqual(chosen.id, 1)

        partial = select_control(controls, "as")

        self.assertEqual(partial.id, 0)

        with_type = controls + [make_control(2, "Edit", "Save")]

        self.assertEqual(select_control(with_type, "save", "button").id, 1)
        self.assertEqual(select_control(with_type, "save", "text box").id, 2)

    def test_ambiguous_names_ask_for_type_or_index(self):
        controls = [
            make_control(0, "Button", "Save"),
            make_control(1, "Button", "Save"),
        ]

        with self.assertRaises(ControlError) as caught:
            select_control(controls, "Save")

        self.assertIn("2 controls", str(caught.exception))
        self.assertEqual(select_control(controls, "Save", index=1).id, 1)

        with self.assertRaises(ControlError):
            select_control(controls, "Save", index=5)

    def test_missing_control_has_a_clear_message(self):
        with self.assertRaises(ControlError) as caught:
            select_control([make_control(0, "Button", "Save")], "Print")

        self.assertIn("could not find", str(caught.exception))


# ----------------------------------------------------------------------
# Screen state and control lists
# ----------------------------------------------------------------------


class ScreenStateTests(unittest.TestCase):

    def test_reports_focused_window_windows_and_controls(self):
        ctx = make_agent()

        result = ctx.agent.get_screen_state()

        data = result["data"]
        self.assertEqual(data["focused"]["title"], "Untitled - Notepad")
        self.assertEqual(data["windows"][0]["title"], "Untitled - Notepad")
        names = [control["name"] for control in data["controls"]]
        self.assertIn("Save", names)
        self.assertIn("Name", names)
        self.assertNotIn("Hidden", names)
        self.assertTrue(data["uia_available"])
        self.assertIn("Untitled - Notepad", result["message"])
        self.assertIn("Save (Button)", result["message"])
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(ctx.keyboard_backend.calls, [])

    def test_no_foreground_window_is_reported_honestly(self):
        window = WindowInfo(900, "Untitled - Notepad", "notepad.exe", 1)
        ctx = make_agent(windows=[window])
        ctx.backend.front = None
        ctx.uia.click_method = None

        result = ctx.agent.get_screen_state()

        self.assertIsNone(result["data"]["focused"])
        self.assertIn("do not see a window in front", result["message"])


class ListControlsTests(unittest.TestCase):

    def test_lists_visible_controls_and_hides_password_value(self):
        ctx = make_agent()

        result = ctx.agent.list_controls("notepad")

        rows = result["data"]["controls"]
        names = [row["name"] for row in rows]
        self.assertEqual(
            names, ["Save", "Send", "Name", "Apply", "Help", "Password", "File"]
        )
        self.assertNotIn("Hidden", names)
        password = [row for row in rows if row["name"] == "Password"][0]
        self.assertTrue(password["password"])
        self.assertNotIn("value", password)
        self.assertIn("I found 7 controls", result["message"])

    def test_filters_by_query_and_type(self):
        ctx = make_agent()

        result = ctx.agent.list_controls(
            "notepad", query="pass", control_type="text box"
        )

        self.assertEqual(
            [row["name"] for row in result["data"]["controls"]], ["Password"]
        )

        empty = ctx.agent.list_controls("notepad", query="does not exist")
        self.assertIn("no matching controls", empty["message"])


# ----------------------------------------------------------------------
# Clicking controls
# ----------------------------------------------------------------------


class ClickControlTests(unittest.TestCase):

    def test_invokes_control_without_mouse_and_verifies_change(self):
        ctx = make_agent()
        ctx.uia.on_click = lambda control: setattr(control, "value", "clicked")

        result = ctx.agent.click_control(
            "notepad", "Save", "Button"
        )

        self.assertEqual(ctx.uia.clicked, ["Save"])
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(result["data"]["method"], "invoke")
        self.assertTrue(result["data"]["verified"])
        self.assertIn("the control value changed", result["message"])
        self.assertEqual(ctx.keyboard_backend.calls, [])

    def test_falls_back_to_checked_mouse_click_at_control_centre(self):
        ctx = make_agent()
        ctx.uia.click_method = None
        checks = []
        original_check = ctx.agent.focus.check

        def counted(window):
            checks.append(window.handle)

            return original_check(window)

        ctx.agent.focus.check = counted

        result = ctx.agent.click_control("notepad", "Save", "Button")

        self.assertEqual(
            ctx.mouse_backend.calls, [("click", 140, 215, "left", 1)]
        )
        self.assertEqual(result["data"]["method"], "mouse")
        self.assertEqual(result["data"]["point"], {"x": 140, "y": 215})
        self.assertFalse(result["data"]["verified"])
        self.assertIn("could not see a change", result["message"])
        self.assertGreaterEqual(len(checks), 2)
        self.assertEqual(ctx.backend.focus_calls, [900])

    def test_unverified_focus_blocks_the_mouse_fallback(self):
        ctx = make_agent()
        ctx.uia.click_method = None
        ctx.agent.focus.open_or_focus = lambda name: ctx.window

        def refuse(window):
            raise ApplicationTargetError(
                "Windows is no longer showing 'Untitled - Notepad', so I "
                "did not type anything."
            )

        ctx.agent.focus.check = refuse

        with self.assertRaises(ControlError) as caught:
            ctx.agent.click_control("notepad", "Save", "Button")

        self.assertIn("no longer showing", str(caught.exception))
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(ctx.uia.clicked, [])

    def test_off_screen_control_cannot_fall_back_to_mouse(self):
        ctx = make_agent()
        ctx.uia.click_method = None
        hidden = find_control(ctx.uia, "Hidden")
        hidden.offscreen = False

        ctx.uia.controls_by_handle[900].append(
            make_control(20, "Button", "Off screen", offscreen=True)
        )

        with self.assertRaises(ControlError) as caught:
            ctx.agent.click_control("notepad", "Off screen", "Button")

        self.assertIn("not on the screen", str(caught.exception))
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(ctx.uia.scrolled, ["Off screen"])

    def test_disabled_control_is_refused(self):
        ctx = make_agent()

        with self.assertRaises(ControlError) as caught:
            ctx.agent.click_control("notepad", "Apply", "Button")

        self.assertIn("disabled", str(caught.exception))
        self.assertEqual(ctx.uia.clicked, [])
        self.assertEqual(ctx.mouse_backend.calls, [])

    def test_risky_control_needs_confirmation(self):
        ctx = make_agent()
        ctx.uia.on_click = lambda control: setattr(control, "value", "sent")

        with self.assertRaises(ControlConfirmationRequired) as caught:
            ctx.agent.click_control("notepad", "Send", "Button")

        self.assertIn("confirm", str(caught.exception).lower())
        self.assertEqual(ctx.uia.clicked, [])

        result = ctx.agent.click_control(
            "notepad", "Send", "Button", confirmed=True
        )

        self.assertEqual(ctx.uia.clicked, ["Send"])
        self.assertTrue(result["data"]["verified"])

    def test_risk_check_covers_links_sensitive_names_and_apps(self):
        ctx = make_agent()

        self.assertFalse(
            ctx.agent.click_control_needs_confirmation(
                "notepad", "Save", "Button"
            )
        )
        self.assertTrue(
            ctx.agent.click_control_needs_confirmation(
                "notepad", "Help", "Hyperlink"
            )
        )
        self.assertTrue(
            ctx.agent.click_control_needs_confirmation(
                "notepad", "Delete", "Button"
            )
        )
        self.assertTrue(
            ctx.agent.click_control_needs_confirmation(
                "paypal", "Continue", "Button"
            )
        )
        self.assertTrue(
            ctx.agent.click_control_needs_confirmation(
                "notepad", "Amount", "Edit"
            )
        )

        # The real control type and the window title are checked too.
        uia = FakeUIA([
            make_control(0, "Hyperlink", "Details"),
        ])
        ctx.uia.controls_by_handle[900] = uia.controls_by_handle[900]
        self.assertTrue(
            ctx.agent.click_control_needs_confirmation(
                "notepad", "Details"
            )
        )

    def test_sensitive_window_title_needs_confirmation(self):
        mail = WindowInfo(901, "Inbox - Gmail - Chrome", "chrome.exe", 77)
        ctx = make_agent(windows=[mail], controls=[])

        self.assertTrue(
            ctx.agent.click_control_needs_confirmation(
                "chrome", "Archive", "Button"
            )
        )
        self.assertTrue(
            ctx.agent.type_needs_confirmation("chrome", "Subject", "Edit")
        )


# ----------------------------------------------------------------------
# Typing into controls
# ----------------------------------------------------------------------


class TypeInControlTests(unittest.TestCase):

    def test_value_pattern_sets_text_and_verifies_it(self):
        ctx = make_agent()

        result = ctx.agent.type_in_control(
            "notepad", "Name", "hello world", "Edit"
        )

        self.assertEqual(ctx.uia.set_values, [("Name", "hello world")])
        self.assertEqual(find_control(ctx.uia, "Name").value, "hello world")
        self.assertEqual(ctx.keyboard_backend.calls, [])
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(result["data"]["method"], "value_pattern")
        self.assertTrue(result["data"]["verified"])
        self.assertIn("verified", result["message"])

    def test_password_field_is_never_typed(self):
        ctx = make_agent()

        with self.assertRaises(ControlError) as caught:
            ctx.agent.type_in_control(
                "notepad", "Password", "secret", confirmed=True
            )

        self.assertIn("password field", str(caught.exception))
        self.assertEqual(ctx.uia.set_values, [])
        self.assertEqual(ctx.keyboard_backend.calls, [])
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(find_control(ctx.uia, "Password").value, "")

    def test_password_hint_in_name_is_refused_without_listing_first(self):
        ctx = make_agent()
        ctx.uia.controls_by_handle[900].append(
            make_control(30, "Edit", "PIN code")
        )

        with self.assertRaises(ControlError) as caught:
            ctx.agent.type_in_control("notepad", "PIN code", "1234")

        self.assertIn("password field", str(caught.exception))
        self.assertEqual(ctx.uia.set_values, [])

    def test_read_only_field_falls_back_to_clipboard_paste(self):
        ctx = make_agent(clipboard=FakeClipboard(CLIPBOARD_TEXT, "keep me"))
        ctx.uia.value_rejects = True
        field = find_control(ctx.uia, "Name")

        def paste(keys):
            if keys == ("ctrl", "v"):
                field.value = ctx.agent.clipboard.text

        ctx.keyboard_backend.on_hotkey = paste

        result = ctx.agent.type_in_control(
            "notepad", "Name", "hello", "Edit"
        )

        self.assertEqual(
            ctx.keyboard_backend.calls,
            [("hotkey", ("ctrl", "a")), ("hotkey", ("ctrl", "v"))],
        )
        self.assertEqual(
            ctx.mouse_backend.calls,
            [("click", 400, 112, "left", 1)],
        )
        self.assertEqual(ctx.agent.clipboard.text, "keep me")
        self.assertEqual(
            ctx.agent.clipboard.writes, ["hello", "keep me"]
        )
        self.assertEqual(result["data"]["method"], "clipboard")
        self.assertTrue(result["data"]["verified"])
        self.assertIn("verified", result["message"])

    def test_fallback_uses_keyboard_when_no_clipboard_is_attached(self):
        ctx = make_agent()
        ctx.uia.value_rejects = True
        field = find_control(ctx.uia, "Name")
        ctx.keyboard_backend.on_type = lambda text: setattr(
            field, "value", text
        )

        result = ctx.agent.type_in_control("notepad", "Name", "hello")

        self.assertEqual(ctx.keyboard_backend.calls, [
            ("hotkey", ("ctrl", "a")),
            ("type", "hello"),
        ])
        self.assertEqual(result["data"]["method"], "keyboard")
        self.assertTrue(result["data"]["verified"])

    def test_sensitive_app_typing_needs_confirmation(self):
        mail = WindowInfo(900, "Inbox - Gmail - Chrome", "chrome.exe", 77)
        ctx = make_agent(windows=[mail])

        with self.assertRaises(ControlConfirmationRequired):
            ctx.agent.type_in_control("gmail", "Name", "hello", "Edit")

        self.assertEqual(ctx.uia.set_values, [])

        result = ctx.agent.type_in_control(
            "gmail", "Name", "hello", "Edit", confirmed=True
        )

        self.assertTrue(result["data"]["verified"])

    def test_wrong_control_type_is_refused(self):
        ctx = make_agent()

        with self.assertRaises(ControlError) as caught:
            ctx.agent.type_in_control("notepad", "Save", "hello", "Button")

        self.assertIn("does not accept typed text", str(caught.exception))
        self.assertEqual(ctx.uia.set_values, [])

    def test_clear_first_false_appends_with_value_pattern(self):
        ctx = make_agent()
        find_control(ctx.uia, "Name").value = "old "

        result = ctx.agent.type_in_control(
            "notepad", "Name", "new", "Edit", clear_first=False
        )

        self.assertEqual(ctx.uia.set_values, [("Name", "old new")])
        self.assertEqual(find_control(ctx.uia, "Name").value, "old new")
        self.assertTrue(result["data"]["verified"])


# ----------------------------------------------------------------------
# Confirmation and tool registry
# ----------------------------------------------------------------------


class ToolRegistryTests(unittest.TestCase):

    def test_registers_structural_tools(self):
        ctx = make_agent()
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)

        self.assertEqual(
            set(registry.names()),
            {
                "get_screen_state",
                "list_app_controls",
                "click_control",
                "type_in_control",
            },
        )
        click_tool = registry.get("click_control")
        self.assertTrue(click_tool.destructive)
        self.assertEqual(click_tool.permissions, ("computer",))
        self.assertEqual(
            set(click_tool.schema()["required"]), {"control_name"}
        )

    def test_risky_click_waits_for_confirmation_then_runs(self):
        ctx = make_agent()
        ctx.uia.on_click = lambda control: setattr(control, "value", "sent")
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)
        executor = make_executor(registry)

        waiting = executor.execute(
            "click_control",
            {"control_name": "Send", "application": "notepad"},
        )

        self.assertTrue(waiting.needs_confirmation)
        self.assertIn("confirm", waiting.message.lower())
        self.assertEqual(ctx.uia.clicked, [])

        done = executor.execute(
            "click_control",
            {"control_name": "Send", "application": "notepad"},
            confirmed=True,
        )

        self.assertTrue(done.ok)
        self.assertEqual(ctx.uia.clicked, ["Send"])
        self.assertIn("Clicked 'Send'", done.message)

    def test_safe_click_runs_without_confirmation(self):
        ctx = make_agent()
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)
        executor = make_executor(registry)

        result = executor.execute(
            "click_control",
            {"control_name": "Save", "control_type": "Button",
             "application": "notepad"},
        )

        self.assertTrue(result.ok)
        self.assertEqual(ctx.uia.clicked, ["Save"])

    def test_password_tool_is_refused_without_touching_the_field(self):
        ctx = make_agent()
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)
        executor = make_executor(registry)

        result = executor.execute(
            "type_in_control",
            {
                "control_name": "Password",
                "text": "secret",
                "application": "notepad",
            },
        )

        self.assertFalse(result.ok)
        self.assertIn("password field", result.message.lower())
        self.assertEqual(ctx.uia.set_values, [])
        self.assertEqual(ctx.keyboard_backend.calls, [])
        self.assertEqual(find_control(ctx.uia, "Password").value, "")

    def test_type_tool_checks_sensitive_app_confirmation(self):
        mail = WindowInfo(900, "Inbox - Gmail - Chrome", "chrome.exe", 77)
        ctx = make_agent(windows=[mail])
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)
        executor = make_executor(registry)

        waiting = executor.execute(
            "type_in_control",
            {
                "control_name": "Name",
                "text": "hello",
                "application": "gmail",
            },
        )

        self.assertTrue(waiting.needs_confirmation)
        self.assertEqual(ctx.uia.set_values, [])

        done = executor.execute(
            "type_in_control",
            {
                "control_name": "Name",
                "text": "hello",
                "application": "gmail",
            },
            confirmed=True,
        )

        self.assertTrue(done.ok)
        self.assertTrue(done.data["verified"])

    def test_list_and_screen_state_tools_run_with_permission(self):
        ctx = make_agent()
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)
        executor = make_executor(registry, granted=("computer",))

        state = executor.execute("get_screen_state", {})
        listed = executor.execute(
            "list_app_controls", {"application": "notepad"}
        )

        self.assertTrue(state.ok)
        self.assertIn("Untitled - Notepad", state.message)
        self.assertTrue(listed.ok)
        self.assertIn("Save", listed.message)

    def test_permission_is_enforced(self):
        ctx = make_agent()
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)
        executor = make_executor(registry, granted=("read_only",))

        result = executor.execute("get_screen_state", {})

        self.assertFalse(result.ok)
        self.assertIn("computer", result.message)
        self.assertEqual(ctx.uia.clicked, [])

    def test_bad_arguments_are_rejected_by_the_schema(self):
        ctx = make_agent()
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)
        executor = make_executor(registry)

        result = executor.execute(
            "click_control", {"control_name": "", "application": "notepad"}
        )

        self.assertFalse(result.ok)
        self.assertEqual(ctx.uia.clicked, [])


# ----------------------------------------------------------------------
# Vision fallback
# ----------------------------------------------------------------------


class VisionFallbackTests(unittest.TestCase):

    def make_ctx(self, answer=None, model="qwen2.5-vl-7b"):
        screen = FakeScreen()
        vision = FakeVision(answer=answer, model=model)
        ctx = make_agent(screen=screen, vision=vision)
        ctx.screen = screen
        ctx.vision = vision

        return ctx

    def test_confirmation_is_required_before_capturing(self):
        ctx = self.make_ctx()

        with self.assertRaises(ControlConfirmationRequired):
            ctx.agent.vision_click("the Save button")

        self.assertEqual(ctx.screen.capture_calls, 0)
        self.assertEqual(ctx.mouse_backend.calls, [])

    def test_click_follows_confirmed_local_coordinates_and_deletes_shot(self):
        ctx = self.make_ctx()

        result = ctx.agent.vision_click("the Save button", confirmed=True)

        self.assertEqual(ctx.screen.capture_calls, 1)
        self.assertEqual(
            ctx.mouse_backend.calls, [("click", 140, 215, "left", 1)]
        )
        self.assertEqual(len(ctx.screen.discarded), 1)
        self.assertEqual(ctx.vision.client.calls[0][2], "qwen2.5-vl-7b")
        self.assertEqual(result["data"]["method"], "vision")
        self.assertFalse(result["data"]["verified"])
        self.assertIn("could not confirm", result["message"])

    def test_vision_click_reports_observed_change(self):
        ctx = self.make_ctx()
        new_window = WindowInfo(950, "Saved", "notepad.exe", 77)

        def click(x, y, button, clicks):
            ctx.backend.windows.append(new_window)
            ctx.backend.front = new_window

        ctx.mouse_backend.on_click = click

        result = ctx.agent.vision_click("the Save button", confirmed=True)

        self.assertTrue(result["data"]["verified"])
        self.assertIn("the open windows changed", result["message"])

    def test_missing_local_model_fails_honestly(self):
        ctx = self.make_ctx(model="")

        with self.assertRaises(ControlError) as caught:
            ctx.agent.vision_click("the Save button", confirmed=True)

        self.assertIn("No local vision model", str(caught.exception))
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(len(ctx.screen.discarded), 1)

    def test_out_of_bounds_coordinates_are_not_clicked(self):
        ctx = self.make_ctx(
            answer='{"found": true, "x": 5000, "y": 200, "thought": "no"}'
        )

        with self.assertRaises(ControlError) as caught:
            ctx.agent.vision_click("the Save button", confirmed=True)

        self.assertIn("outside the screenshot", str(caught.exception))
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(len(ctx.screen.discarded), 1)

    def test_not_found_answer_is_reported(self):
        ctx = self.make_ctx(answer='{"found": false, "thought": "no"}')

        with self.assertRaises(ControlError) as caught:
            ctx.agent.vision_click("the Save button", confirmed=True)

        self.assertIn("could not find", str(caught.exception))
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(len(ctx.screen.discarded), 1)

    def test_vision_tool_is_registered_only_with_screen_and_vision(self):
        ctx = make_agent()
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)
        self.assertNotIn("click_visible", registry.names())

        vision_ctx = self.make_ctx()
        vision_ctx.agent.screen = vision_ctx.screen
        vision_ctx.agent.vision = vision_ctx.vision
        registry = build_computer_use_registry(
            ToolRegistry(), agent=vision_ctx.agent
        )

        self.assertIn("click_visible", registry.names())
        tool = registry.get("click_visible")
        self.assertEqual(set(tool.permissions), {"computer", "screen"})

        no_screen = make_executor(registry, granted=("computer",))
        denied = no_screen.execute(
            "click_visible", {"description": "the Save button"}
        )
        self.assertFalse(denied.ok)
        self.assertIn("screen", denied.message)
        self.assertEqual(vision_ctx.screen.capture_calls, 0)

        executor = make_executor(registry)
        waiting = executor.execute(
            "click_visible", {"description": "the Save button"}
        )
        self.assertTrue(waiting.needs_confirmation)
        self.assertEqual(vision_ctx.screen.capture_calls, 0)

        done = executor.execute(
            "click_visible",
            {"description": "the Save button"},
            confirmed=True,
        )
        self.assertTrue(done.ok)
        self.assertEqual(
            vision_ctx.mouse_backend.calls,
            [("click", 140, 215, "left", 1)],
        )
        self.assertEqual(len(vision_ctx.screen.discarded), 1)


# ----------------------------------------------------------------------
# Decide-act loop
# ----------------------------------------------------------------------


class RunTaskTests(unittest.TestCase):

    def test_task_clicks_save_then_reports_done(self):
        ctx = make_agent()
        ctx.uia.on_click = lambda control: setattr(control, "value", "saved")
        model = ScriptedModel([
            '{"action": "get_screen_state", "arguments": {}}',
            '{"action": "click_control", "arguments": '
            '{"application": "notepad", "control_name": "Save", '
            '"control_type": "Button"}}',
            '{"action": "done", "summary": "Saved the note."}',
        ])

        result = ctx.agent.run_task("save the note", llm=model)

        self.assertEqual(result["data"]["status"], "done")
        self.assertEqual(result["data"]["steps"], 2)
        self.assertEqual(result["message"], "Saved the note.")
        self.assertEqual(ctx.uia.clicked, ["Save"])
        self.assertEqual(model.calls, 3)

    def test_task_prompt_lists_only_safe_actions(self):
        ctx = make_agent()
        model = ScriptedModel([])

        ctx.agent.run_task("do a thing", llm=model)

        self.assertEqual(model.calls, 1)
        system = model.messages[0][0]["content"]
        user = model.messages[0][1]["content"]
        self.assertIn("click_control", system)
        self.assertIn("Never write code", system)
        self.assertNotIn("run_shell", system)
        self.assertIn("Goal: do a thing", user)
        self.assertIn("Screen state", user)

    def test_risky_task_action_waits_for_confirmation(self):
        ctx = make_agent()
        model = ScriptedModel([
            '{"action": "click_control", "arguments": '
            '{"application": "notepad", "control_name": "Send", '
            '"control_type": "Button"}}',
        ])

        result = ctx.agent.run_task("send it", llm=model)

        self.assertEqual(result["data"]["status"], "confirmation_required")
        self.assertIn("confirm", result["message"].lower())
        self.assertEqual(ctx.uia.clicked, [])

        ctx = make_agent()
        ctx.uia.on_click = lambda control: setattr(control, "value", "sent")
        confirmations = []

        def confirm(question, action, arguments):
            confirmations.append((question, action, arguments))

            return True

        model = ScriptedModel([
            '{"action": "click_control", "arguments": '
            '{"application": "notepad", "control_name": "Send", '
            '"control_type": "Button"}}',
            '{"action": "done", "summary": "Sent."}',
        ])

        result = ctx.agent.run_task("send it", llm=model, confirm=confirm)

        self.assertEqual(result["data"]["status"], "done")
        self.assertEqual(len(confirmations), 1)
        self.assertEqual(ctx.uia.clicked, ["Send"])

    def test_task_stops_instead_of_repeating_a_failed_action(self):
        ctx = make_agent()
        model = ScriptedModel([
            '{"action": "click_control", "arguments": '
            '{"application": "notepad", "control_name": "Missing", '
            '"control_type": "Button"}}',
            '{"action": "click_control", "arguments": '
            '{"application": "notepad", "control_name": "Missing", '
            '"control_type": "Button"}}',
        ])

        result = ctx.agent.run_task("click the missing button", llm=model)

        self.assertEqual(result["data"]["status"], "blocked")
        self.assertIn("repeat", result["message"])
        self.assertEqual(ctx.uia.clicked, [])
        self.assertEqual(model.calls, 2)

    def test_task_honours_the_step_limit(self):
        ctx = make_agent()
        model = ScriptedModel(
            ['{"action": "get_screen_state", "arguments": {}}'] * 10
        )

        result = ctx.agent.run_task("look forever", llm=model, max_steps=3)

        self.assertEqual(result["data"]["status"], "step_limit")
        self.assertEqual(result["data"]["steps"], 3)
        self.assertEqual(model.calls, 3)

    def test_task_default_limit_is_fifteen(self):
        self.assertEqual(Settings.COMPUTER_USE_MAX_STEPS, 15)
        ctx = make_agent()
        self.assertEqual(ctx.agent.max_steps, 15)
        model = ScriptedModel(
            ['{"action": "get_screen_state", "arguments": {}}'] * 20
        )

        result = ctx.agent.run_task("look forever", llm=model)

        self.assertEqual(result["data"]["status"], "step_limit")
        self.assertEqual(result["data"]["steps"], 15)
        self.assertEqual(model.calls, 15)

    def test_task_stops_on_kill_switch_and_stop_callback(self):
        ctx = make_agent()
        model = ScriptedModel(
            ['{"action": "get_screen_state", "arguments": {}}'] * 5
        )
        ctx.agent.abort()

        result = ctx.agent.run_task("anything", llm=model)

        self.assertEqual(result["data"]["status"], "aborted")
        self.assertEqual(model.calls, 0)

        with self.assertRaises(ControlError) as caught:
            ctx.agent.get_screen_state()
        self.assertIn("Stopped", str(caught.exception))

        ctx = make_agent()
        model = ScriptedModel(
            ['{"action": "get_screen_state", "arguments": {}}'] * 5
        )

        result = ctx.agent.run_task(
            "anything", llm=model, should_stop=lambda: True
        )

        self.assertEqual(result["data"]["status"], "aborted")
        self.assertEqual(model.calls, 0)

    def test_task_refuses_unknown_or_bad_actions(self):
        ctx = make_agent()
        bad = ScriptedModel([
            '{"action": "run_shell", "arguments": {"command": "dir"}}',
        ])

        result = ctx.agent.run_task("run a shell command", llm=bad)

        self.assertEqual(result["data"]["status"], "invalid_action")
        self.assertEqual(ctx.mouse_backend.calls, [])
        self.assertEqual(ctx.keyboard_backend.calls, [])

        broken = ScriptedModel(["not json at all"])

        result = ctx.agent.run_task("do it", llm=broken)

        self.assertEqual(result["data"]["status"], "invalid_action")
        self.assertEqual(ctx.uia.clicked, [])

    def test_task_without_a_model_fails_honestly(self):
        ctx = make_agent()

        result = ctx.agent.run_task("do it")

        self.assertEqual(result["data"]["status"], "unavailable")
        self.assertIn("local language model", result["message"])


# ----------------------------------------------------------------------
# Direct commands and the shared executor
# ----------------------------------------------------------------------


class ParserTests(unittest.TestCase):

    def test_click_control_phrases(self):
        self.assertEqual(
            parse_control_command("click the save button in notepad"),
            {
                "tool": "click_control",
                "arguments": {
                    "control_name": "save",
                    "control_type": "Button",
                    "application": "notepad",
                },
            },
        )
        self.assertEqual(
            parse_control_command("click Save in Notepad"),
            {
                "tool": "click_control",
                "arguments": {
                    "control_name": "Save",
                    "application": "Notepad",
                },
            },
        )
        self.assertEqual(
            parse_control_command("click the file menu in notepad"),
            {
                "tool": "click_control",
                "arguments": {
                    "control_name": "file",
                    "control_type": "MenuItem",
                    "application": "notepad",
                },
            },
        )

    def test_existing_mouse_click_phrases_are_unchanged(self):
        self.assertEqual(
            parse_control_command("click here"),
            {"tool": "click_mouse", "arguments": {"button": "left", "clicks": 1}},
        )
        self.assertEqual(
            parse_control_command("double click"),
            {"tool": "click_mouse", "arguments": {"button": "left", "clicks": 2}},
        )
        self.assertEqual(
            parse_control_command("click at 500, 600"),
            {
                "tool": "click_mouse",
                "arguments": {
                    "button": "left", "clicks": 1, "x": 500, "y": 600,
                },
            },
        )

    def test_type_in_control_phrases(self):
        self.assertEqual(
            parse_control_command("type hello in the name field in notepad"),
            {
                "tool": "type_in_control",
                "arguments": {
                    "control_name": "name",
                    "text": "hello",
                    "control_type": "Edit",
                    "application": "notepad",
                },
            },
        )
        self.assertEqual(
            parse_control_command('type "hello world" in the name field'),
            {
                "tool": "type_in_control",
                "arguments": {
                    "control_name": "name",
                    "text": "hello world",
                    "control_type": "Edit",
                },
            },
        )

    def test_existing_type_in_app_phrase_is_unchanged(self):
        self.assertEqual(
            parse_control_command("type hello world in VS Code"),
            {
                "tool": "type_text_in_application",
                "arguments": {"text": "hello world", "application": "VS Code"},
            },
        )
        self.assertEqual(
            parse_control_command("Type hi on VS Code"),
            {
                "tool": "type_text_in_application",
                "arguments": {"text": "hi", "application": "VS Code"},
            },
        )

    def test_list_controls_and_screen_state_phrases(self):
        self.assertEqual(
            parse_control_command("list controls in notepad"),
            {
                "tool": "list_app_controls",
                "arguments": {"application": "notepad"},
            },
        )
        self.assertEqual(
            parse_control_command("what are the controls in notepad"),
            {
                "tool": "list_app_controls",
                "arguments": {"application": "notepad"},
            },
        )
        self.assertEqual(
            parse_control_command("get screen state"),
            {"tool": "get_screen_state", "arguments": {}},
        )
        self.assertEqual(
            parse_control_command("what is the screen state"),
            {"tool": "get_screen_state", "arguments": {}},
        )

    def test_gate_accepts_control_phrases_and_skips_normal_questions(self):
        self.assertTrue(
            looks_like_control_request("click the save button in notepad")
        )
        self.assertTrue(
            looks_like_control_request(
                "type hello in the name field in notepad"
            )
        )
        self.assertTrue(looks_like_control_request("list controls in notepad"))
        self.assertTrue(looks_like_control_request("get screen state"))
        self.assertFalse(looks_like_control_request("tell me a joke"))
        self.assertFalse(
            looks_like_control_request("what is a good name for a project?")
        )

    def test_sequence_keeps_the_new_control_steps(self):
        sequence = parse_control_sequence(
            "open notepad and click the save button in notepad"
        )

        self.assertEqual(sequence, [
            {
                "tool": "focus_application",
                "arguments": {"application": "notepad"},
            },
            {
                "tool": "click_control",
                "arguments": {
                    "control_name": "save",
                    "control_type": "Button",
                    "application": "notepad",
                },
            },
        ])


class DirectControllerTests(unittest.TestCase):

    def make_controller(self):
        ctx = make_agent()
        registry = build_computer_use_registry(ToolRegistry(), agent=ctx.agent)
        executor = make_executor(registry)
        controller = ControlController(
            mouse=ctx.agent.mouse,
            keyboard=ctx.agent.keyboard,
            screen=ScreenCapture(backend=FakeScreenBackend()),
            ocr=OcrEngine(reader=FakeOcrReader()),
            executor=executor,
        )

        return ctx, controller

    def test_click_control_command_uses_shared_executor(self):
        ctx, controller = self.make_controller()

        reply = controller.handle("click the save button in notepad")

        self.assertEqual(ctx.uia.clicked, ["Save"])
        self.assertIn("clicked 'save'", reply.lower())
        self.assertEqual(controller.last_execution.capability, "click_control")

    def test_risky_direct_click_asks_then_runs_on_confirm(self):
        ctx, controller = self.make_controller()
        ctx.uia.on_click = lambda control: setattr(control, "value", "sent")

        first = controller.handle("click the send button in notepad")

        self.assertIn("confirm", first.lower())
        self.assertEqual(ctx.uia.clicked, [])

        second = controller.handle("confirm")

        self.assertEqual(ctx.uia.clicked, ["Send"])
        self.assertIn("Clicked 'Send'", second)

    def test_password_field_direct_command_types_nothing(self):
        ctx, controller = self.make_controller()

        reply = controller.handle(
            "type secret in the password field in notepad"
        )

        self.assertIn("password field", reply.lower())
        self.assertEqual(ctx.uia.set_values, [])
        self.assertEqual(ctx.keyboard_backend.calls, [])

    def test_list_controls_and_screen_state_direct_commands(self):
        ctx, controller = self.make_controller()

        listed = controller.handle("list controls in notepad")
        state = controller.handle("get screen state")

        self.assertIn("I found 7 controls", listed)
        self.assertIn("Untitled - Notepad", state)
        self.assertEqual(ctx.mouse_backend.calls, [])

    def test_type_in_named_field_direct_command(self):
        ctx, controller = self.make_controller()

        reply = controller.handle("type hello in the name field in notepad")

        self.assertIn("hello", reply)
        self.assertEqual(find_control(ctx.uia, "Name").value, "hello")


# ----------------------------------------------------------------------
# Focus helper and raw shortcut checks
# ----------------------------------------------------------------------


class RawActionTests(unittest.TestCase):

    def test_key_combo_checks_focus_and_blocks_dangerous_shortcut(self):
        ctx = make_agent()

        with self.assertRaises(ControlConfirmationRequired):
            ctx.agent.key_combo("alt+f4")

        self.assertEqual(ctx.keyboard_backend.calls, [])

        result = ctx.agent.key_combo("ctrl+s")

        self.assertEqual(ctx.keyboard_backend.calls, [("hotkey", ("ctrl", "s"))])
        self.assertIn("ctrl plus s", result["message"])
        self.assertTrue(result["data"]["focused"])

    def test_press_enter_and_delete_need_confirmation(self):
        ctx = make_agent()

        for key in ("enter", "delete"):
            with self.assertRaises(ControlConfirmationRequired):
                ctx.agent.press_key(key)

        self.assertEqual(ctx.keyboard_backend.calls, [])

        result = ctx.agent.press_key("tab")

        self.assertEqual(ctx.keyboard_backend.calls, [("press", "tab")])
        self.assertIn("tab", result["message"])

    def test_type_text_uses_clipboard_and_restores_it(self):
        clipboard = FakeClipboard(CLIPBOARD_TEXT, "keep me")
        ctx = make_agent(clipboard=clipboard)

        result = ctx.agent.type_text("notepad", "hello")

        self.assertEqual(ctx.keyboard_backend.calls, [("hotkey", ("ctrl", "v"))])
        self.assertEqual(clipboard.text, "keep me")
        self.assertEqual(clipboard.writes, ["hello", "keep me"])
        self.assertEqual(result["data"]["method"], "clipboard")
        self.assertEqual(result["data"]["application"], "notepad")

    def test_open_app_switches_and_verifies(self):
        ctx = make_agent()

        result = ctx.agent.open_app("notepad")

        self.assertEqual(ctx.backend.front.handle, 900)
        self.assertIn("Untitled - Notepad", result["message"])
        self.assertTrue(result["data"]["focused"])


if __name__ == "__main__":
    unittest.main()

"""
Mouse and keyboard tool tests.

Every Windows call is faked. These tests never move the real mouse, never
type on the computer and never open a window. The model is faked too.
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.voice_assistant as voice_assistant
from app.assistant import JARVIS
from app.text_chat import TextChat
from computer_control.control_commands import ControlController
from computer_control.keyboard import KeyboardControl
from computer_control.mouse import MouseControl
from computer_control.ocr import OcrEngine
from computer_control.screen import ScreenCapture
from computer_control.toolset import (
    KEYBOARD_TOOLS,
    MOUSE_TOOLS,
    build_mouse_keyboard_registry,
)
from config.settings import Settings
from tools.audit import ToolAuditLog
from tools.executor import ToolExecutor
from tools.permissions import PermissionPolicy
from tools.pipeline import ToolPipeline
from tools.registry import ToolRegistry


class FakeMouseBackend:
    def __init__(self, size=(1920, 1080), position=(10, 20)):
        self._size = size
        self._position = position
        self.calls = []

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

    def drag_to(self, x, y, button="left"):
        self.calls.append(("drag", x, y, button))
        self._position = (x, y)

    def scroll(self, amount):
        self.calls.append(("scroll", amount))


class FakeKeyboardBackend:
    def __init__(self):
        self.calls = []

    def type_text(self, text):
        self.calls.append(("type", text))

    def press(self, key):
        self.calls.append(("press", key))

    def hotkey(self, keys):
        self.calls.append(("hotkey", tuple(keys)))


class FakeScreenBackend:
    def __init__(self):
        self.grabbed = 0

    def size(self):
        return 1920, 1080

    def grab(self, all_screens=False):
        self.grabbed += 1
        raise OSError("the test never captures the screen")

    def save(self, image, path):  # pragma: no cover - not reached
        pass


class FakeOcrReader:
    def read(self, path):  # pragma: no cover - not reached
        return "text"


class FakeLLM:
    def __init__(self, reply="A normal answer."):
        self.reply = reply
        self.calls = []
        self.chat_calls = []

    def generate(self, messages, temperature=None):
        self.calls.append([dict(message) for message in messages])

        return self.reply

    def chat(self, messages, temperature=None, tools=None):
        self.chat_calls.append([dict(message) for message in messages])

        return {"role": "assistant", "content": self.reply}


def make_tools(size=(1920, 1080), granted=None, audit=None):
    mouse_backend = FakeMouseBackend(size=size)
    keyboard_backend = FakeKeyboardBackend()

    mouse = MouseControl(backend=mouse_backend)
    keyboard = KeyboardControl(backend=keyboard_backend)
    registry = build_mouse_keyboard_registry(
        ToolRegistry(), mouse=mouse, keyboard=keyboard
    )

    audit = audit if audit is not None else ToolAuditLog(limit=50)
    policy = PermissionPolicy(
        granted=frozenset(granted if granted is not None else {"computer"})
    )

    executor = ToolExecutor(registry, policy=policy, audit=audit)

    return (
        registry,
        executor,
        audit,
        mouse,
        keyboard,
        mouse_backend,
        keyboard_backend,
    )


def make_control(executor, mouse, keyboard):
    return ControlController(
        mouse=mouse,
        keyboard=keyboard,
        screen=ScreenCapture(backend=FakeScreenBackend()),
        ocr=OcrEngine(reader=FakeOcrReader()),
        executor=executor,
    )


def make_jarvis(size=(1920, 1080), granted=None):
    (registry, executor, audit, mouse, keyboard,
     mouse_backend, keyboard_backend) = make_tools(
        size=size, granted=granted
    )

    pipeline = ToolPipeline(
        llm=FakeLLM("The action was done."),
        registry=registry,
        executor=executor,
        audit=audit,
    )
    control = make_control(executor, mouse, keyboard)

    jarvis = JARVIS(
        files=None,
        clipboard=None,
        windows=None,
        system=None,
        web=None,
        weather=None,
        news=None,
        monitoring=None,
        tasks=None,
        launch=None,
        projects=None,
        code=None,
        modifications=None,
        workflows=None,
        history=None,
        control=control,
        tools=pipeline,
    )

    return jarvis, audit, mouse_backend, keyboard_backend


# ----------------------------------------------------------------------
# 1. registration and schemas
# ----------------------------------------------------------------------


class RegistrationTests(unittest.TestCase):

    def setUp(self):
        (self.registry, self.executor, self.audit, self.mouse,
         self.keyboard, self.mouse_backend, self.keyboard_backend) = (
            make_tools()
        )

    def test_all_tools_registered(self):
        self.assertEqual(
            set(self.registry.names()),
            set(MOUSE_TOOLS) | set(KEYBOARD_TOOLS),
        )
        self.assertEqual(len(self.registry), 11)

    def test_move_schema(self):
        schema = self.registry.get("move_mouse").schema()

        self.assertEqual(schema["required"], ["x", "y"])
        self.assertEqual(schema["properties"]["x"]["type"], "integer")
        self.assertEqual(schema["properties"]["x"]["minimum"], 0)
        self.assertFalse(schema["additionalProperties"])

    def test_click_schema(self):
        schema = self.registry.get("click_mouse").schema()

        self.assertEqual(schema["required"], [])
        self.assertEqual(
            schema["properties"]["button"]["enum"],
            ["left", "right", "middle"],
        )
        self.assertEqual(
            schema["properties"]["button"]["default"], "left"
        )

    def test_scroll_schema(self):
        schema = self.registry.get("scroll_mouse").schema()

        self.assertEqual(
            schema["properties"]["direction"]["enum"], ["up", "down"]
        )
        self.assertEqual(schema["properties"]["amount"]["maximum"], 20)

    def test_type_text_schema(self):
        schema = self.registry.get("type_text").schema()

        self.assertEqual(schema["required"], ["text"])
        self.assertEqual(
            schema["properties"]["text"]["maxLength"],
            Settings.CONTROL_MAX_TYPED_CHARS,
        )

    def test_shortcut_is_destructive_with_a_condition(self):
        tool = self.registry.get("press_shortcut")

        self.assertTrue(tool.destructive)
        self.assertTrue(callable(tool.confirm_if))
        self.assertIn("confirm", tool.confirm_message.lower())

    def test_categories(self):
        self.assertEqual(self.registry.categories(), ("keyboard", "mouse"))

    def test_openai_tool_list(self):
        tools = self.registry.openai_tools()

        self.assertEqual(len(tools), 11)
        self.assertTrue(all(item["type"] == "function" for item in tools))


# ----------------------------------------------------------------------
# 2. mouse execution
# ----------------------------------------------------------------------


class MouseToolTests(unittest.TestCase):

    def setUp(self):
        (self.registry, self.executor, self.audit, self.mouse,
         self.keyboard, self.mouse_backend, self.keyboard_backend) = (
            make_tools()
        )

    def test_move_mouse(self):
        result = self.executor.execute("move_mouse", {"x": 500, "y": 300})

        self.assertTrue(result.ok)
        self.assertEqual(result.message, "Moved the mouse to 500, 300.")
        self.assertIn(("move", 500, 300), self.mouse_backend.calls)

    def test_move_mouse_from_text_numbers(self):
        result = self.executor.execute("move_mouse", {"x": "700", "y": "400"})

        self.assertTrue(result.ok)
        self.assertIn(("move", 700, 400), self.mouse_backend.calls)

    def test_move_off_screen_is_refused(self):
        result = self.executor.execute("move_mouse", {"x": 5000, "y": 300})

        self.assertFalse(result.ok)
        self.assertIn("off the screen", result.message)
        self.assertEqual(self.mouse_backend.calls, [])

    def test_negative_coordinate_is_refused_by_the_schema(self):
        result = self.executor.execute("move_mouse", {"x": -1, "y": 10})

        self.assertFalse(result.ok)
        self.assertEqual(result.code, "invalid_arguments")
        self.assertEqual(self.mouse_backend.calls, [])

    def test_missing_coordinate(self):
        result = self.executor.execute("move_mouse", {"x": 10})

        self.assertEqual(result.code, "invalid_arguments")
        self.assertEqual(self.mouse_backend.calls, [])

    def test_click_left(self):
        result = self.executor.execute("click_mouse", {"button": "left"})

        self.assertTrue(result.ok)
        self.assertIn("Clicked the left", result.message)
        self.assertIn(("click", 10, 20, "left", 1), self.mouse_backend.calls)

    def test_click_right_tool(self):
        result = self.executor.execute("right_click", {})

        self.assertTrue(result.ok)
        self.assertIn("Right-clicked", result.message)
        self.assertIn(("click", 10, 20, "right", 1), self.mouse_backend.calls)

    def test_click_middle(self):
        self.executor.execute("click_mouse", {"button": "middle"})

        self.assertIn(("click", 10, 20, "middle", 1), self.mouse_backend.calls)

    def test_invalid_button(self):
        result = self.executor.execute("click_mouse", {"button": "fourth"})

        self.assertEqual(result.code, "invalid_arguments")
        self.assertIn("one of", result.message)
        self.assertEqual(self.mouse_backend.calls, [])

    def test_drag(self):
        result = self.executor.execute(
            "drag_mouse", {"x": 500, "y": 300, "button": "left"}
        )

        self.assertTrue(result.ok)
        self.assertIn(
            ("drag", 500, 300, "left"), self.mouse_backend.calls
        )
        self.assertIn("Dragged", result.message)

    def test_double_click(self):
        result = self.executor.execute("double_click", {"button": "left"})

        self.assertTrue(result.ok)
        self.assertIn("Double-clicked", result.message)
        self.assertIn(("click", 10, 20, "left", 2), self.mouse_backend.calls)

    def test_scroll_down(self):
        result = self.executor.execute(
            "scroll_mouse", {"direction": "down", "amount": 4}
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.message, "Scrolled down 4 steps.")
        self.assertIn(("scroll", -4), self.mouse_backend.calls)

    def test_scroll_up_default_amount(self):
        result = self.executor.execute("scroll_mouse", {"direction": "up"})

        self.assertIn(("scroll", 3), self.mouse_backend.calls)
        self.assertIn("up 3 steps", result.message)

    def test_invalid_scroll_direction(self):
        result = self.executor.execute(
            "scroll_mouse", {"direction": "sideways"}
        )

        self.assertEqual(result.code, "invalid_arguments")
        self.assertEqual(self.mouse_backend.calls, [])

    def test_scroll_amount_limits(self):
        for amount in (0, 21):
            result = self.executor.execute(
                "scroll_mouse", {"direction": "up", "amount": amount}
            )

            self.assertEqual(result.code, "invalid_arguments", amount)

        self.assertEqual(self.mouse_backend.calls, [])

    def test_position(self):
        result = self.executor.execute("get_mouse_position", {})

        self.assertTrue(result.ok)
        self.assertEqual(result.message, "The mouse is at 10, 20.")
        self.assertEqual(result.data, {"x": 10, "y": 20})

    def test_screen_size(self):
        result = self.executor.execute("get_screen_size", {})

        self.assertEqual(result.message, "The screen is 1920 by 1080 pixels.")


# ----------------------------------------------------------------------
# 3. keyboard execution
# ----------------------------------------------------------------------


class KeyboardToolTests(unittest.TestCase):

    def setUp(self):
        (self.registry, self.executor, self.audit, self.mouse,
         self.keyboard, self.mouse_backend, self.keyboard_backend) = (
            make_tools()
        )

    def test_type_text(self):
        result = self.executor.execute("type_text", {"text": "Hello World"})

        self.assertTrue(result.ok)
        self.assertIn("Typed: Hello World", result.message)
        self.assertIn(("type", "Hello World"), self.keyboard_backend.calls)

    def test_type_empty_text(self):
        result = self.executor.execute("type_text", {"text": "   "})

        self.assertFalse(result.ok)
        self.assertEqual(self.keyboard_backend.calls, [])

    def test_type_too_long(self):
        with patch.object(Settings, "CONTROL_MAX_TYPED_CHARS", 10):
            result = self.executor.execute("type_text", {"text": "x" * 50})

        self.assertEqual(result.code, "invalid_arguments")
        self.assertEqual(self.keyboard_backend.calls, [])

    def test_press_key(self):
        result = self.executor.execute("press_key", {"key": "Enter"})

        self.assertTrue(result.ok)
        self.assertEqual(result.message, "Pressed enter.")
        self.assertIn(("press", "enter"), self.keyboard_backend.calls)

    def test_invalid_key(self):
        result = self.executor.execute("press_key", {"key": "launch"})

        self.assertFalse(result.ok)
        self.assertIn("I do not know that key", result.message)
        self.assertEqual(self.keyboard_backend.calls, [])

    def test_shortcut(self):
        result = self.executor.execute("press_shortcut", {"keys": "ctrl+c"})

        self.assertTrue(result.ok)
        self.assertEqual(result.message, "Pressed ctrl plus c.")
        self.assertIn(("hotkey", ("ctrl", "c")), self.keyboard_backend.calls)

    def test_shortcut_win_d(self):
        self.executor.execute("press_shortcut", {"keys": "win+d"})

        self.assertIn(("hotkey", ("win", "d")), self.keyboard_backend.calls)

    def test_invalid_shortcut(self):
        result = self.executor.execute(
            "press_shortcut", {"keys": "ctrl+nonsense"}
        )

        self.assertFalse(result.ok)
        self.assertEqual(self.keyboard_backend.calls, [])

    def test_dangerous_shortcut_asks_first(self):
        result = self.executor.execute(
            "press_shortcut", {"keys": "alt+f4"}
        )

        self.assertEqual(result.status, "confirmation_required")
        self.assertIn("confirm", result.message.lower())
        self.assertEqual(self.keyboard_backend.calls, [])

    def test_dangerous_shortcut_after_confirm(self):
        result = self.executor.execute(
            "press_shortcut", {"keys": "alt+f4"}, confirmed=True
        )

        self.assertTrue(result.ok)
        self.assertIn(("hotkey", ("alt", "f4")), self.keyboard_backend.calls)

    def test_win_l_asks_first(self):
        result = self.executor.execute(
            "press_shortcut", {"keys": "win+l"}
        )

        self.assertEqual(result.status, "confirmation_required")

    def test_safe_shortcut_does_not_ask(self):
        result = self.executor.execute(
            "press_shortcut", {"keys": "ctrl+v"}
        )

        self.assertTrue(result.ok)


# ----------------------------------------------------------------------
# 4. permissions, errors and the master switch
# ----------------------------------------------------------------------


class SafetyTests(unittest.TestCase):

    def test_permission_denied_without_the_scope(self):
        (registry, executor, audit, mouse, keyboard,
         mouse_backend, keyboard_backend) = make_tools(granted=("read_only",))

        result = executor.execute("move_mouse", {"x": 10, "y": 10})

        self.assertFalse(result.ok)
        self.assertEqual(result.code, "permission_denied")
        self.assertEqual(mouse_backend.calls, [])

    def test_permission_denied_for_keyboard(self):
        (registry, executor, audit, mouse, keyboard,
         mouse_backend, keyboard_backend) = make_tools(granted=())

        result = executor.execute("type_text", {"text": "hello"})

        self.assertEqual(result.code, "permission_denied")
        self.assertEqual(keyboard_backend.calls, [])

    def test_tool_execution_error_is_safe(self):
        class Broken:
            def move_to(self, x, y):
                raise OSError("no desktop")

        mouse = MouseControl(backend=Broken())
        keyboard = KeyboardControl(backend=FakeKeyboardBackend())
        registry = build_mouse_keyboard_registry(
            ToolRegistry(), mouse=mouse, keyboard=keyboard
        )
        executor = ToolExecutor(
            registry, policy=PermissionPolicy(granted=frozenset({"computer"}))
        )

        result = executor.execute("move_mouse", {"x": 10, "y": 10})

        self.assertFalse(result.ok)
        self.assertEqual(result.code, "failed")
        self.assertNotIn("no desktop", result.message)
        self.assertNotIn("Traceback", result.message)

    def test_audit_records_a_mouse_call(self):
        (registry, executor, audit, mouse, keyboard,
         mouse_backend, keyboard_backend) = make_tools()

        executor.execute("move_mouse", {"x": 40, "y": 50})

        record = audit.last()
        self.assertEqual(record.tool, "move_mouse")
        self.assertEqual(record.status, "ok")
        self.assertEqual(record.arguments, {"x": 40, "y": 50})

    def test_audit_records_a_confirmation(self):
        (registry, executor, audit, mouse, keyboard,
         mouse_backend, keyboard_backend) = make_tools()

        executor.execute("press_shortcut", {"keys": "alt+f4"})

        self.assertEqual(audit.last().status, "confirmation_required")

    def test_master_switch_off_keeps_tools_out(self):
        with patch.object(Settings, "COMPUTER_CONTROL_ENABLED", False):
            jarvis = JARVIS()

        self.assertIsNone(jarvis.control)
        names = jarvis.tool_system.registry.names()
        self.assertNotIn("move_mouse", names)
        self.assertNotIn("press_shortcut", names)

    def test_master_switch_on_registers_tools(self):
        jarvis = JARVIS()

        self.assertIsNotNone(jarvis.control)
        self.assertIn("move_mouse", jarvis.tool_system.registry.names())
        self.assertIn("press_shortcut", jarvis.tool_system.registry.names())

    def test_no_shell_tool_exists(self):
        (registry, executor, audit, mouse, keyboard,
         mouse_backend, keyboard_backend) = make_tools()

        for name in (
            "run_command", "shell", "powershell", "exec", "eval", "python",
        ):
            result = executor.execute(name, {"command": "dir"})

            self.assertEqual(result.code, "unknown_tool", name)


# ----------------------------------------------------------------------
# 5. assistant, text and voice
# ----------------------------------------------------------------------


class AssistantToolTests(unittest.TestCase):

    def test_spoken_move_command_runs_the_tool(self):
        jarvis, audit, mouse, keyboard = make_jarvis()

        reply = jarvis.ask("Jarvis, move the mouse to 500, 300")

        self.assertEqual(reply, "Moved the mouse to 500, 300.")
        self.assertIn(("move", 500, 300), mouse.calls)
        self.assertEqual(audit.last().tool, "move_mouse")

    def test_spoken_drag_command_runs_the_tool(self):
        jarvis, audit, mouse, keyboard = make_jarvis()

        reply = jarvis.ask("Jarvis, drag the mouse to 500, 300")

        self.assertIn("Dragged", reply)
        self.assertIn(("drag", 500, 300, "left"), mouse.calls)
        self.assertEqual(audit.last().tool, "drag_mouse")

    def test_spoken_click(self):
        jarvis, audit, mouse, keyboard = make_jarvis()

        reply = jarvis.ask("click here")

        self.assertIn("Clicked the left mouse button", reply)
        self.assertIn(("click", 10, 20, "left", 1), mouse.calls)

    def test_typed_move_command(self):
        jarvis, audit, mouse, keyboard = make_jarvis()
        chat = TextChat(assistant=jarvis)

        reply = chat.send("move the mouse to 250, 150")

        self.assertEqual(reply, "Moved the mouse to 250, 150.")
        self.assertIn(("move", 250, 150), mouse.calls)

    def test_typed_keys(self):
        jarvis, audit, mouse, keyboard = make_jarvis()
        chat = TextChat(assistant=jarvis)

        chat.send("type hello")

        self.assertIn(("type", "hello"), keyboard.calls)

    def test_voice_module_uses_the_same_assistant(self):
        self.assertIs(voice_assistant.JARVIS, JARVIS)

        jarvis, audit, mouse, keyboard = make_jarvis()

        self.assertIs(jarvis.control.executor, jarvis.tool_system.executor)

    def test_off_screen_command_reports_the_failure(self):
        jarvis, audit, mouse, keyboard = make_jarvis()

        reply = jarvis.ask("move the mouse to 9000, 10")

        self.assertIn("off the screen", reply)
        self.assertEqual(mouse.calls, [])

    def test_dangerous_shortcut_through_the_assistant(self):
        jarvis, audit, mouse, keyboard = make_jarvis()

        question = jarvis.ask("press alt+f4")

        self.assertIn("confirm", question.lower())
        self.assertEqual(keyboard.calls, [])

        reply = jarvis.ask("confirm")

        self.assertIn("alt", reply)
        self.assertIn(("hotkey", ("alt", "f4")), keyboard.calls)

    def test_permission_denied_through_the_assistant(self):
        jarvis, audit, mouse, keyboard = make_jarvis(granted=("read_only",))

        reply = jarvis.ask("move the mouse to 100, 100")

        self.assertIn("permission", reply.lower())
        self.assertEqual(mouse.calls, [])

    def test_screen_reading_still_works(self):
        jarvis, audit, mouse, keyboard = make_jarvis()

        # The screen reader is still local, not a registered tool.
        jarvis.control = ControlController(
            mouse=jarvis.control.mouse,
            keyboard=jarvis.control.keyboard,
            screen=ScreenCapture(backend=_OneShotScreen()),
            ocr=OcrEngine(
                reader=type(
                    "Reader", (),
                    {"read": lambda self, path: "Error: not found"},
                )()
            ),
            executor=jarvis.tool_system.executor,
        )

        reply = jarvis.ask("what is on my screen")

        self.assertIn("not found", reply)

    def test_normal_answer_is_unchanged(self):
        jarvis, audit, mouse, keyboard = make_jarvis()
        jarvis.llm = FakeLLM("A normal answer.")

        reply = jarvis.ask("What is a good name for a project?")

        self.assertEqual(reply, "A normal answer.")
        self.assertEqual(mouse.calls, [])
        self.assertEqual(keyboard.calls, [])


class _OneShotScreen:
    """A fake screen backend that can take one picture and save it."""

    def __init__(self):
        self.saved = []

    def size(self):
        return 100, 100

    def grab(self, all_screens=False):
        return _FakeImage()

    def save(self, image, path):
        Path(path).write_bytes(b"png")
        self.saved.append(Path(path))


class _FakeImage:
    size = (100, 100)


if __name__ == "__main__":
    unittest.main()

"""
Computer-control tests.

Every Windows call is faked: a fake mouse, a fake keyboard, a fake screen and
a fake OCR reader. These tests never move the real mouse, never type into a
real window and never capture the real screen.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS
from computer_control.control_commands import (
    CAPABILITY_REPLY,
    CLARIFICATION,
    ControlController,
    is_capability_question,
    looks_like_control_request,
    parse_control_command,
)
from computer_control.control_errors import (
    ControlError,
    ControlUnavailable,
    OcrUnavailable,
)
from computer_control.keyboard import (
    KeyboardControl,
    normalize_key,
    normalize_keys,
)
from computer_control.mouse import MouseControl, parse_button
from computer_control.ocr import OcrEngine
from computer_control.screen import Capture, ScreenCapture
from computer_control.tools import (
    NeedsConfirmation,
    ToolError,
    ToolRegistry,
    ToolSpec,
    default_registry,
)
from config.settings import Settings


# ----------------------------------------------------------------------
# fakes
# ----------------------------------------------------------------------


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


class FakeImage:
    def __init__(self, size=(1920, 1080)):
        self.size = size


class FakeScreenBackend:
    def __init__(self, size=(1920, 1080), error=None):
        self._size = size
        self.error = error
        self.grabbed = 0
        self.saved = []

    def size(self):
        return self._size

    def grab(self, all_screens=False):
        if self.error is not None:
            raise self.error

        self.grabbed += 1

        return FakeImage(self._size)

    def save(self, image, path):
        Path(path).write_bytes(b"fake-png")
        self.saved.append(Path(path))


class FakeOcrReader:
    def __init__(self, text="Error: module not found", error=None):
        self.text = text
        self.error = error
        self.paths = []

    def read(self, path):
        self.paths.append(Path(path))

        if self.error is not None:
            raise self.error

        return self.text


class FakeLLM:
    def __init__(self, answer="The answer.", error=None):
        self.answer = answer
        self.error = error
        self.calls = []

    def generate(self, messages, temperature=None):
        self.calls.append([dict(message) for message in messages])

        if self.error is not None:
            raise self.error

        return self.answer


def make_components(size=(1920, 1080)):
    mouse_backend = FakeMouseBackend(size=size)
    keyboard_backend = FakeKeyboardBackend()
    screen_backend = FakeScreenBackend(size=size)
    reader = FakeOcrReader()

    mouse = MouseControl(backend=mouse_backend)
    keyboard = KeyboardControl(backend=keyboard_backend)
    screen = ScreenCapture(
        backend=screen_backend, directory=tempfile.gettempdir()
    )
    ocr = OcrEngine(reader=reader)

    return mouse, keyboard, screen, ocr, mouse_backend, keyboard_backend


def make_controller(llm=None, size=(1920, 1080)):
    mouse, keyboard, screen, ocr, mouse_backend, keyboard_backend = (
        make_components(size)
    )

    controller = ControlController(
        llm=llm,
        mouse=mouse,
        keyboard=keyboard,
        screen=screen,
        ocr=ocr,
    )

    return controller, mouse_backend, keyboard_backend, screen


# ----------------------------------------------------------------------
# 1. coordinate validation
# ----------------------------------------------------------------------


class CoordinateTests(unittest.TestCase):

    def setUp(self):
        self.mouse = MouseControl(backend=FakeMouseBackend())

    def test_valid_point(self):
        self.assertEqual(self.mouse.check_point(500, 300), (500, 300))
        self.assertEqual(self.mouse.check_point("0", "0"), (0, 0))

    def test_screen_corner_is_inside(self):
        self.assertEqual(self.mouse.check_point(1919, 1079), (1919, 1079))

    def test_point_outside_screen(self):
        with self.assertRaises(ControlError):
            self.mouse.check_point(1920, 100)

        with self.assertRaises(ControlError):
            self.mouse.check_point(100, 1080)

    def test_negative_point(self):
        with self.assertRaises(ControlError):
            self.mouse.check_point(-5, 10)

    def test_text_instead_of_number(self):
        for value in ("abc", "", None, "99999999", True):
            with self.assertRaises(ControlError):
                self.mouse.check_point(value, 10)

    def test_corner_points(self):
        self.assertEqual(self.mouse.point_for_corner("top right"), (1919, 0))
        self.assertEqual(self.mouse.point_for_corner("top left"), (0, 0))
        self.assertEqual(
            self.mouse.point_for_corner("bottom right"), (1919, 1079)
        )
        self.assertEqual(self.mouse.point_for_corner("center"), (960, 540))

    def test_unknown_corner(self):
        with self.assertRaises(ControlError):
            self.mouse.point_for_corner("sideways")

    def test_button_names(self):
        self.assertEqual(parse_button("left"), "left")
        self.assertEqual(parse_button("primary"), "left")
        self.assertEqual(parse_button("RIGHT"), "right")
        self.assertEqual(parse_button(None), "left")

        with self.assertRaises(ControlError):
            parse_button("fourth")


# ----------------------------------------------------------------------
# 2. mouse actions
# ----------------------------------------------------------------------


class MouseTests(unittest.TestCase):

    def setUp(self):
        self.backend = FakeMouseBackend()
        self.mouse = MouseControl(backend=self.backend, scroll_amount=3)

    def test_move(self):
        self.assertEqual(self.mouse.move(500, 300), (500, 300))
        self.assertIn(("move", 500, 300), self.backend.calls)

    def test_move_corner_endpoint(self):
        x, y = self.mouse.point_for_corner("top right")
        self.mouse.move(x, y)
        self.assertIn(("move", 1919, 0), self.backend.calls)

    def test_offscreen_move_does_nothing(self):
        with self.assertRaises(ControlError):
            self.mouse.move(5000, 300)

        self.assertEqual(self.backend.calls, [])

    def test_click_at_pointer(self):
        self.assertEqual(
            self.mouse.click(), (10, 20, "left", 1)
        )
        self.assertIn(("click", 10, 20, "left", 1), self.backend.calls)

    def test_right_click_at_point(self):
        self.mouse.click(100, 200, button="right")
        self.assertIn(("click", 100, 200, "right", 1), self.backend.calls)

    def test_double_click(self):
        self.mouse.double_click()
        self.assertIn(("click", 10, 20, "left", 2), self.backend.calls)

    def test_three_clicks_allowed_four_rejected(self):
        with self.assertRaises(ControlError):
            self.mouse.click(clicks=4)

        self.assertEqual(self.backend.calls, [])

    def test_drag(self):
        start, end, name = self.mouse.drag(500, 300, button="left")

        self.assertEqual(start, (10, 20))
        self.assertEqual(end, (500, 300))
        self.assertEqual(name, "left")
        self.assertIn(("drag", 500, 300, "left"), self.backend.calls)

    def test_drag_same_position_is_refused(self):
        with self.assertRaises(ControlError):
            self.mouse.drag(10, 20)

    def test_drag_off_screen_is_refused(self):
        with self.assertRaises(ControlError):
            self.mouse.drag(9000, 20)

    def test_scroll_up_and_down(self):
        self.mouse.scroll_up()
        self.mouse.scroll_down()
        self.assertEqual(
            self.backend.calls, [("scroll", 3), ("scroll", -3)]
        )

    def test_scroll_amount(self):
        self.mouse.scroll(-5)
        self.assertIn(("scroll", -5), self.backend.calls)

    def test_zero_and_large_scroll_rejected(self):
        for amount in (0, 21, "abc"):
            with self.assertRaises(ControlError):
                self.mouse.scroll(amount)

    def test_read_position_and_size(self):
        self.assertEqual(self.mouse.position(), (10, 20))
        self.assertEqual(self.mouse.screen_size(), (1920, 1080))


# ----------------------------------------------------------------------
# 3. keyboard actions
# ----------------------------------------------------------------------


class KeyboardTests(unittest.TestCase):

    def setUp(self):
        self.backend = FakeKeyboardBackend()
        self.keyboard = KeyboardControl(backend=self.backend)

    def test_type_text(self):
        self.assertEqual(self.keyboard.type_text("Hello World"), "Hello World")
        self.assertIn(("type", "Hello World"), self.backend.calls)

    def test_newline_becomes_enter(self):
        self.keyboard.type_text("one\ntwo")
        self.assertEqual(
            self.backend.calls,
            [("type", "one"), ("press", "enter"), ("type", "two")],
        )

    def test_empty_text(self):
        with self.assertRaises(ControlError):
            self.keyboard.type_text("   ")

        self.assertEqual(self.backend.calls, [])

    def test_text_limit(self):
        with patch.object(Settings, "CONTROL_MAX_TYPED_CHARS", 5):
            with self.assertRaises(ControlError):
                self.keyboard.type_text("too long")

        self.assertEqual(self.backend.calls, [])

    def test_press_keys(self):
        self.assertEqual(self.keyboard.press("Enter"), "enter")
        self.assertEqual(self.keyboard.press("escape"), "esc")
        self.assertEqual(self.keyboard.press("page down"), "pagedown")
        self.assertIn(("press", "enter"), self.backend.calls)

    def test_unknown_key(self):
        with self.assertRaises(ControlError):
            self.keyboard.press("launch the missiles")

    def test_hotkeys(self):
        self.assertEqual(self.keyboard.hotkey("ctrl+c"), ("ctrl", "c"))
        self.assertEqual(
            self.keyboard.hotkey("Ctrl + Shift + T"), ("ctrl", "shift", "t")
        )
        self.assertEqual(
            self.keyboard.hotkey(["alt", "tab"]), ("alt", "tab")
        )
        self.assertEqual(self.keyboard.hotkey("win+d"), ("win", "d"))

    def test_hotkey_needs_modifier(self):
        with self.assertRaises(ControlError):
            self.keyboard.hotkey("a+b")

    def test_hotkey_unknown_key(self):
        with self.assertRaises(ControlError):
            self.keyboard.hotkey("ctrl+nonsense")

    def test_normalize_key_aliases(self):
        self.assertEqual(normalize_key("control"), "ctrl")
        self.assertEqual(normalize_key("windows"), "win")
        self.assertEqual(normalize_key("arrow up"), "up")

    def test_normalize_keys_spoken(self):
        self.assertEqual(normalize_keys("control c"), ("ctrl", "c"))
        self.assertEqual(normalize_keys("win d"), ("win", "d"))

    def test_dangerous_shortcuts_need_confirmation(self):
        self.assertTrue(self.keyboard.needs_confirmation("alt+f4"))
        self.assertTrue(self.keyboard.needs_confirmation("win+l"))
        self.assertFalse(self.keyboard.needs_confirmation("ctrl+c"))
        self.assertFalse(self.keyboard.needs_confirmation("win+d"))


# ----------------------------------------------------------------------
# 4. screen capture
# ----------------------------------------------------------------------


class ScreenTests(unittest.TestCase):

    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix="jarvis-screen-test-"))
        self.backend = FakeScreenBackend()
        self.screen = ScreenCapture(
            backend=self.backend, directory=self.directory
        )

    def tearDown(self):
        for item in self.directory.glob("*"):
            item.unlink(missing_ok=True)

        self.directory.rmdir()

    def test_capture_writes_one_temp_file(self):
        capture = self.screen.capture()

        self.assertTrue(capture.path.is_file())
        self.assertEqual(capture.width, 1920)
        self.assertEqual(capture.height, 1080)
        self.assertEqual(capture.path.parent, self.directory)
        self.assertEqual(self.backend.grabbed, 1)

    def test_discard_deletes_the_file(self):
        capture = self.screen.capture()
        self.screen.discard(capture)

        self.assertFalse(capture.path.exists())

    def test_discard_missing_file_is_fine(self):
        capture = Capture(
            path=self.directory / "gone.png", width=1, height=1
        )
        self.screen.discard(capture)

    def test_capture_failure_is_safe(self):
        backend = FakeScreenBackend(error=OSError("screen is locked"))
        screen = ScreenCapture(backend=backend, directory=self.directory)

        with self.assertRaises(ControlError):
            screen.capture()

    def test_nothing_is_captured_by_itself(self):
        self.assertEqual(self.backend.grabbed, 0)


# ----------------------------------------------------------------------
# 5. OCR
# ----------------------------------------------------------------------


class OcrTests(unittest.TestCase):

    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix="jarvis-ocr-test-"))
        self.path = self.directory / "shot.png"
        self.path.write_bytes(b"fake-png")
        self.capture = Capture(path=self.path, width=100, height=100)

    def tearDown(self):
        self.path.unlink(missing_ok=True)
        self.directory.rmdir()

    def test_read_text(self):
        engine = OcrEngine(reader=FakeOcrReader("line one\nline two"))

        self.assertEqual(engine.read(self.capture), "line one\nline two")

    def test_cleaned_lines(self):
        engine = OcrEngine(reader=FakeOcrReader("  a   b \n\n\n  c  "))

        self.assertEqual(engine.read(self.capture), "a b\n\nc")

    def test_no_text(self):
        engine = OcrEngine(reader=FakeOcrReader("   "))

        with self.assertRaises(ControlError):
            engine.read(self.capture)

    def test_missing_picture(self):
        engine = OcrEngine(reader=FakeOcrReader("text"))
        capture = Capture(
            path=self.directory / "none.png", width=1, height=1
        )

        with self.assertRaises(ControlError):
            engine.read(capture)

    def test_ocr_unavailable(self):
        engine = OcrEngine(
            reader=FakeOcrReader(error=OcrUnavailable("no tesseract"))
        )

        with self.assertRaises(OcrUnavailable):
            engine.read(self.capture)

    def test_reader_error_is_safe(self):
        engine = OcrEngine(reader=FakeOcrReader(error=RuntimeError("boom")))

        with self.assertRaises(ControlError):
            engine.read(self.capture)

    def test_text_is_cut_to_limit(self):
        with patch.object(Settings, "CONTROL_SCREEN_MAX_CHARS", 20):
            engine = OcrEngine(reader=FakeOcrReader("x" * 100))
            text = engine.read(self.capture)

        self.assertLess(len(text), 60)
        self.assertIn("more text was not shown", text)

    def test_unavailable_result_is_false(self):
        class MissingEngine(OcrEngine):
            @property
            def reader(self):
                raise OcrUnavailable("missing")

        self.assertFalse(MissingEngine().available())
        self.assertTrue(OcrEngine(reader=FakeOcrReader()).available())


# ----------------------------------------------------------------------
# 6. tool registration and validation
# ----------------------------------------------------------------------


class RegistryTests(unittest.TestCase):

    def setUp(self):
        self.mouse, self.keyboard, self.screen, self.ocr, *_ = (
            make_components()
        )
        self.registry = default_registry(
            mouse=self.mouse,
            keyboard=self.keyboard,
            screen=self.screen,
            ocr=self.ocr,
        )

    def test_expected_tools(self):
        self.assertEqual(
            set(self.registry.names()),
            {
                "move_mouse",
                "move_mouse_to_corner",
                "click_mouse",
                "drag_mouse",
                "scroll",
                "mouse_position",
                "screen_size",
                "type_text",
                "press_key",
                "hotkey",
                "read_screen",
            },
        )

    def test_describe_lists_arguments(self):
        text = self.registry.describe()

        self.assertIn("move_mouse(x:int, y:int)", text)
        self.assertIn("type_text(text:str)", text)

    def test_unknown_tool_rejected(self):
        with self.assertRaises(ToolError):
            self.registry.execute("run_shell", {"command": "dir"})

    def test_unknown_argument_rejected(self):
        with self.assertRaises(ToolError):
            self.registry.execute("move_mouse", {"x": 1, "y": 2, "z": 3})

    def test_missing_argument_rejected(self):
        with self.assertRaises(ToolError):
            self.registry.execute("move_mouse", {"x": 1})

    def test_bad_argument_type_rejected(self):
        with self.assertRaises(ToolError):
            self.registry.execute("move_mouse", {"x": "left", "y": 2})

        with self.assertRaises(ToolError):
            self.registry.execute("move_mouse", {"x": True, "y": 2})

        with self.assertRaises(ToolError):
            self.registry.execute("type_text", {"text": object()})

    def test_arguments_must_be_an_object(self):
        with self.assertRaises(ToolError):
            self.registry.execute("mouse_position", ["x"])

    def test_custom_tool_registration(self):
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="ping",
            description="A test tool.",
            handler=lambda: {"message": "pong"},
        ))

        spec, result = registry.execute("ping")

        self.assertEqual(spec.name, "ping")
        self.assertEqual(result["message"], "pong")

    def test_registry_starts_empty(self):
        self.assertEqual(ToolRegistry().names(), ())


# ----------------------------------------------------------------------
# 7. tool selection and dispatch
# ----------------------------------------------------------------------


class DispatchTests(unittest.TestCase):

    def setUp(self):
        self.controller, self.mouse, self.keyboard, self.screen = (
            make_controller()
        )

    def test_move_to_coordinates(self):
        reply = self.controller.handle("move the mouse to 500, 300")

        self.assertIn("500, 300", reply)
        self.assertIn(("move", 500, 300), self.mouse.calls)

    def test_move_to_corner(self):
        reply = self.controller.handle(
            "move my mouse to the top-right corner"
        )

        self.assertIn("1919", reply)
        self.assertIn(("move", 1919, 0), self.mouse.calls)

    def test_move_to_corner_in_other_words(self):
        reply = self.controller.handle(
            "put the pointer in the top right corner of the screen"
        )

        self.assertIn("1919", reply)
        self.assertIn(("move", 1919, 0), self.mouse.calls)

    def test_offscreen_request_is_refused(self):
        reply = self.controller.handle("move the mouse to 9000, 300")

        self.assertIn("off the screen", reply)
        self.assertEqual(self.mouse.calls, [])

    def test_click(self):
        self.controller.handle("click here")
        self.assertIn(("click", 10, 20, "left", 1), self.mouse.calls)

    def test_right_click(self):
        self.controller.handle("right click")
        self.assertIn(("click", 10, 20, "right", 1), self.mouse.calls)

    def test_double_click(self):
        self.controller.handle("double click")
        self.assertIn(("click", 10, 20, "left", 2), self.mouse.calls)

    def test_click_at_position(self):
        self.controller.handle("click at 700, 800")
        self.assertIn(("click", 700, 800, "left", 1), self.mouse.calls)

    def test_drag(self):
        reply = self.controller.handle("drag the mouse to 500, 300")

        self.assertIn(("drag", 500, 300, "left"), self.mouse.calls)
        self.assertIn("Dragged", reply)

    def test_scroll(self):
        self.controller.handle("scroll down")
        self.assertIn(("scroll", -3), self.mouse.calls)

    def test_scroll_amount(self):
        self.controller.handle("scroll up 5 steps")
        self.assertIn(("scroll", 5), self.mouse.calls)

    def test_type(self):
        reply = self.controller.handle("type Hello World")

        self.assertIn(("type", "Hello World"), self.keyboard.calls)
        self.assertIn("Typed", reply)

    def test_press_key(self):
        self.controller.handle("press Enter")
        self.assertIn(("press", "enter"), self.keyboard.calls)

    def test_shortcut(self):
        self.controller.handle("copy the selected text")
        self.assertIn(("hotkey", ("ctrl", "c")), self.keyboard.calls)

    def test_switch_windows(self):
        self.controller.handle("switch windows")
        self.assertIn(("hotkey", ("alt", "tab")), self.keyboard.calls)

    def test_show_desktop(self):
        self.controller.handle("show the desktop")
        self.assertIn(("hotkey", ("win", "d")), self.keyboard.calls)

    def test_mouse_position_reply(self):
        self.assertIn("10, 20", self.controller.handle("where is my mouse"))

    def test_screen_size_reply(self):
        self.assertIn(
            "1920 by 1080",
            self.controller.handle("what is my screen resolution"),
        )

    def test_normal_sentence_is_not_handled(self):
        self.assertIsNone(self.controller.handle("what is the weather"))

    def test_parse_examples(self):
        self.assertEqual(
            parse_control_command("move the cursor to position 500, 300")[
                "tool"
            ],
            "move_mouse",
        )
        self.assertEqual(
            parse_control_command("what is on my screen?")["tool"],
            "read_screen",
        )
        self.assertEqual(
            parse_control_command("press control c")["tool"], "hotkey"
        )

    def test_control_keyword_detection(self):
        self.assertTrue(looks_like_control_request("move my cursor"))
        self.assertFalse(looks_like_control_request("tell me a joke"))

    def test_capability_question_detection(self):
        self.assertTrue(is_capability_question("can you move my mouse?"))
        self.assertFalse(is_capability_question("move my mouse"))


# ----------------------------------------------------------------------
# 8. invalid tool and arguments from the model
# ----------------------------------------------------------------------


class ModelToolTests(unittest.TestCase):

    def test_model_tool_call_runs(self):
        llm = FakeLLM('{"tool": "move_mouse", "arguments": {"x": 640, "y": 480}}')
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        reply = controller.handle("put the pointer near the middle of the screen")

        self.assertIn("640, 480", reply)
        self.assertIn(("move", 640, 480), mouse.calls)

    def test_json_in_code_fence(self):
        llm = FakeLLM(
            '```json\n{"tool": "press_key", "arguments": {"key": "enter"}}\n```'
        )
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        controller.handle("hit the return button")

        self.assertIn(("press", "enter"), keyboard.calls)

    def test_unknown_tool_from_model_rejected(self):
        llm = FakeLLM(
            '{"tool": "run_shell", "arguments": {"command": "dir"}}'
        )
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        reply = controller.handle("do something with the mouse")

        self.assertEqual(reply, CLARIFICATION)
        self.assertEqual(mouse.calls, [])
        self.assertEqual(keyboard.calls, [])

    def test_invalid_arguments_from_model_rejected(self):
        for answer in (
            '{"tool": "move_mouse", "arguments": {"x": "far", "y": 2}}',
            '{"tool": "move_mouse", "arguments": {"x": 1, "y": 2, "z": 3}}',
            '{"tool": "move_mouse", "arguments": {}}',
            '{"tool": "delete_file", "arguments": {}}',
            '{"tool": "scroll", "arguments": {"direction": "sideways"}}',
        ):
            llm = FakeLLM(answer)
            controller, mouse, keyboard, screen = make_controller(llm=llm)

            reply = controller.handle("move the cursor somewhere")

            self.assertIsNotNone(reply, answer)
            self.assertNotIn("moved the mouse", reply.lower(), answer)
            self.assertEqual(mouse.calls, [], answer)

    def test_not_json_from_model(self):
        llm = FakeLLM("I think you want to move the mouse.")
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        self.assertEqual(
            controller.handle("move the pointer somewhere"), CLARIFICATION
        )
        self.assertEqual(mouse.calls, [])

    def test_no_tool_from_model(self):
        llm = FakeLLM('{"tool": null}')
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        self.assertEqual(
            controller.handle("move the pointer somewhere"), CLARIFICATION
        )

    def test_llm_connection_failure(self):
        llm = FakeLLM(error=RuntimeError("Cannot connect to LM Studio"))
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        self.assertEqual(
            controller.handle("move the pointer somewhere"), CLARIFICATION
        )

    def test_direct_command_does_not_need_the_model(self):
        llm = FakeLLM(error=RuntimeError("Cannot connect to LM Studio"))
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        reply = controller.handle("move the mouse to 100, 200")

        self.assertIn("100, 200", reply)
        self.assertEqual(llm.calls, [])


# ----------------------------------------------------------------------
# 9. destructive confirmation
# ----------------------------------------------------------------------


class ConfirmationTests(unittest.TestCase):

    def setUp(self):
        self.controller, self.mouse, self.keyboard, self.screen = (
            make_controller()
        )

    def test_alt_f4_asks_first(self):
        reply = self.controller.handle("press alt+f4")

        self.assertIn("confirm", reply.lower())
        self.assertEqual(self.keyboard.calls, [])

    def test_confirm_runs_the_shortcut(self):
        self.controller.handle("press alt+f4")
        reply = self.controller.handle("confirm")

        self.assertIn("alt", reply)
        self.assertIn(("hotkey", ("alt", "f4")), self.keyboard.calls)

    def test_no_cancels(self):
        self.controller.handle("press alt+f4")
        reply = self.controller.handle("no")

        self.assertIn("cancelled", reply)
        self.assertEqual(self.keyboard.calls, [])

    def test_other_words_keep_waiting(self):
        self.controller.handle("press alt+f4")

        self.assertIsNone(self.controller.handle("what is the weather"))
        self.assertIsNotNone(self.controller.pending)

    def test_close_window_needs_confirmation(self):
        reply = self.controller.handle("close this window")

        self.assertIn("confirm", reply.lower())
        self.assertEqual(self.keyboard.calls, [])

    def test_safe_shortcut_runs_at_once(self):
        self.controller.handle("press ctrl+c")
        self.assertIn(("hotkey", ("ctrl", "c")), self.keyboard.calls)

    def test_confirmation_is_off_when_disabled(self):
        with patch.object(Settings, "CONTROL_CONFIRM_DESTRUCTIVE", False):
            reply = self.controller.handle("press alt+f4")

        self.assertIn("alt", reply)
        self.assertIn(("hotkey", ("alt", "f4")), self.keyboard.calls)

    def test_confirmation_never_writes_a_file(self):
        with patch.object(Settings, "CONTROL_CONFIRM_DESTRUCTIVE", False):
            with patch.object(
                Settings, "COMPUTER_CONTROL_ENABLED", False
            ):
                self.assertIsNone(
                    self.controller.handle("press alt+f4")
                )

        self.assertEqual(self.keyboard.calls, [])


# ----------------------------------------------------------------------
# 10. reading the screen
# ----------------------------------------------------------------------


class ScreenReadingTests(unittest.TestCase):

    def test_ocr_text_goes_to_the_model(self):
        llm = FakeLLM("The error says the module is missing.")
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        reply = controller.handle("what error is displayed?")

        self.assertIn("module is missing", reply)
        prompt = llm.calls[0][-1]["content"]
        self.assertIn("Error: module not found", prompt)
        self.assertIn("OCR", llm.calls[0][0]["content"])
        self.assertIn("cannot see a picture", llm.calls[0][0]["content"])

    def test_picture_is_deleted_after_the_answer(self):
        llm = FakeLLM("Done.")
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        before = set(screen.directory.glob("jarvis-screen-*"))
        controller.handle("what is on my screen?")
        after = set(screen.directory.glob("jarvis-screen-*"))

        self.assertEqual(before, after)

    def test_no_picture_without_a_request(self):
        controller, mouse, keyboard, screen = make_controller()

        controller.handle("move the mouse to 10, 10")

        self.assertEqual(screen.backend.grabbed, 0)

    def test_model_failure_still_gives_the_text(self):
        llm = FakeLLM(error=RuntimeError("Cannot connect to LM Studio"))
        controller, mouse, keyboard, screen = make_controller(llm=llm)

        reply = controller.handle("read my screen")

        self.assertIn("module not found", reply)
        self.assertIn("read from the screen", reply)

    def test_ocr_missing_message(self):
        class Missing:
            def read(self, path):
                raise OcrUnavailable("no tesseract")

        controller, mouse, keyboard, screen = make_controller()
        controller.ocr = OcrEngine(reader=Missing())
        controller.registry = default_registry(
            mouse=controller.mouse,
            keyboard=controller.keyboard,
            screen=controller.screen,
            ocr=controller.ocr,
        )

        before = set(screen.directory.glob("jarvis-screen-*"))
        reply = controller.handle("what is on my screen?")

        self.assertIn("Tesseract", reply)
        self.assertEqual(
            set(screen.directory.glob("jarvis-screen-*")), before
        )

    def test_screenshot_words(self):
        controller, mouse, keyboard, screen = make_controller()
        reply = controller.handle("take a screenshot")

        self.assertIn("module not found", reply)


# ----------------------------------------------------------------------
# 11. assistant integration
# ----------------------------------------------------------------------


class AssistantTests(unittest.TestCase):

    def make_jarvis(self, llm=None):
        mouse, keyboard, screen, ocr, mouse_backend, keyboard_backend = (
            make_components()
        )
        control = ControlController(
            llm=llm,
            mouse=mouse,
            keyboard=keyboard,
            screen=screen,
            ocr=ocr,
        )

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
        )
        jarvis.llm = llm if llm is not None else FakeLLM("A normal answer.")

        return jarvis, control, mouse_backend, keyboard_backend

    def test_spoken_command_moves_the_mouse(self):
        jarvis, control, mouse, keyboard = self.make_jarvis()

        reply = jarvis.ask("Jarvis, move my mouse to 500, 300")

        self.assertIn("500, 300", reply)
        self.assertIn(("move", 500, 300), mouse.calls)

    def test_spoken_command_types(self):
        jarvis, control, mouse, keyboard = self.make_jarvis()

        jarvis.ask("Jarvis, type Hello World")

        self.assertIn(("type", "Hello World"), keyboard.calls)

    def test_capability_question_is_answered(self):
        jarvis, control, mouse, keyboard = self.make_jarvis(
            llm=FakeLLM("Should not be used.")
        )

        reply = jarvis.ask("can you move my mouse?")

        self.assertEqual(reply, CAPABILITY_REPLY)
        self.assertEqual(jarvis.llm.calls, [])

    def test_normal_question_still_uses_the_model(self):
        jarvis, control, mouse, keyboard = self.make_jarvis(
            llm=FakeLLM("A normal answer.")
        )

        reply = jarvis.ask("What is a good name for a project?")

        self.assertEqual(reply, "A normal answer.")
        self.assertEqual(len(jarvis.llm.calls), 1)
        self.assertEqual(mouse.calls, [])
        self.assertEqual(keyboard.calls, [])

    def test_control_reply_is_added_to_the_conversation(self):
        jarvis, control, mouse, keyboard = self.make_jarvis()
        reply = jarvis.ask("move the mouse to 5, 5")

        self.assertEqual(len(jarvis.conversation), 3)
        self.assertEqual(
            jarvis.conversation[1],
            {"role": "user", "content": "move the mouse to 5, 5"},
        )
        self.assertEqual(
            jarvis.conversation[2],
            {"role": "assistant", "content": reply},
        )

    def test_language_switch_still_works(self):
        jarvis, control, mouse, keyboard = self.make_jarvis(
            llm=FakeLLM("हिंदी में उत्तर")
        )

        jarvis.ask("नमस्ते, तुम कैसे हो")
        support = jarvis.conversation[0]["content"]

        self.assertIsInstance(support, str)
        self.assertTrue(support)

    def test_reset_keeps_control(self):
        jarvis, control, mouse, keyboard = self.make_jarvis()
        jarvis.reset()

        self.assertIs(jarvis.control, control)
        self.assertEqual(len(jarvis.conversation), 1)

    def test_control_is_off_without_the_setting(self):
        with patch.object(Settings, "COMPUTER_CONTROL_ENABLED", False):
            jarvis = JARVIS()

        self.assertIsNone(jarvis.control)


# ----------------------------------------------------------------------
# 12. availability and safety
# ----------------------------------------------------------------------


class AvailabilityTests(unittest.TestCase):

    def test_mouse_library_missing_is_reported(self):
        mouse = MouseControl()

        with patch.object(
            mouse, "_backend", None, create=True
        ):
            with patch.dict(sys.modules, {"pyautogui": None}):
                with self.assertRaises(ControlUnavailable):
                    mouse.screen_size()

    def test_backend_failure_is_a_control_error(self):
        class Broken:
            def size(self):
                raise OSError("no desktop")

            def move_to(self, x, y):
                raise OSError("no desktop")

        controller = ControlController(
            mouse=MouseControl(backend=Broken()),
            keyboard=KeyboardControl(backend=FakeKeyboardBackend()),
            screen=ScreenCapture(backend=FakeScreenBackend()),
            ocr=OcrEngine(reader=FakeOcrReader()),
        )

        reply = controller.handle("move the mouse to 10, 10")

        self.assertIn("could not control", reply.lower())

    def test_bad_configuration_is_reported(self):
        with patch.object(Settings, "COMPUTER_CONTROL_ENABLED", False):
            controller, mouse, keyboard, screen = make_controller()

            self.assertIsNone(controller.handle("move the mouse to 10, 10"))
            self.assertEqual(mouse.calls, [])


if __name__ == "__main__":
    unittest.main()

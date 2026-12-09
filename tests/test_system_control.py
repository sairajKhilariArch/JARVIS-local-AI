"""
Volume and brightness tests.

Fake backends stand in for the audio device and the display, so the tests
never change the real system volume or screen brightness.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS
from computer_control.clipboard_commands import ClipboardController
from computer_control.clipboard import ClipboardBackend, ClipboardManager, TEXT, EMPTY
from computer_control.file_commands import FileController
from computer_control.files import FileManager
from computer_control.system_commands import (
    SystemController,
    parse_amount,
    parse_system_command,
)
from computer_control.system_control import (
    PERCENTAGE_MESSAGE,
    SystemControl,
    clamp_percentage,
    validate_percentage,
)
from computer_control.system_hardware import (
    BrightnessBackend,
    SystemControlError,
    VolumeBackend,
)
from computer_control.window_backend import WindowBackend
from computer_control.window_commands import WindowController
from computer_control.window_manager import WindowManager


class FakeVolume(VolumeBackend):
    def __init__(self, level=30, muted=False):
        self._level = level
        self._muted = muted
        self.sets = []
        self.mute_calls = []
        self.error = None

    def level(self):
        self._raise()
        return self._level

    def set_level(self, level):
        self._raise()
        self.sets.append(level)
        self._level = level

    def muted(self):
        self._raise()
        return self._muted

    def set_muted(self, muted):
        self._raise()
        self._muted = muted
        self.mute_calls.append(muted)

    def _raise(self):
        if self.error:
            raise SystemControlError(self.error)


class FakeBrightness(BrightnessBackend):
    def __init__(self, level=70):
        self._level = level
        self.sets = []
        self.error = None

    def level(self):
        self._raise()
        return self._level

    def set_level(self, level):
        self._raise()
        self.sets.append(level)
        self._level = level

    def _raise(self):
        if self.error:
            raise SystemControlError(self.error)


def make_controller(volume=None, brightness=None):
    volume = volume or FakeVolume()
    brightness = brightness or FakeBrightness()

    return (
        volume,
        brightness,
        SystemController(
            system=SystemControl(volume=volume, brightness=brightness)
        ),
    )


class ValidationTests(unittest.TestCase):

    def test_valid_percentages(self):
        self.assertEqual(validate_percentage(0), 0)
        self.assertEqual(validate_percentage(100), 100)
        self.assertEqual(validate_percentage("40"), 40)
        self.assertEqual(validate_percentage(" 40 "), 40)

    def test_invalid_percentages(self):
        for value in (-1, 101, 150, "abc", "", None, "forty"):
            with self.assertRaises(SystemControlError):
                validate_percentage(value)

    def test_clamping(self):
        self.assertEqual(clamp_percentage(-5), 0)
        self.assertEqual(clamp_percentage(105), 100)
        self.assertEqual(clamp_percentage(50), 50)

    def test_amount_parsing(self):
        self.assertEqual(parse_amount("40"), 40)
        self.assertEqual(parse_amount("40 percent"), 40)
        self.assertEqual(parse_amount("40%"), 40)
        self.assertEqual(parse_amount("forty percent"), 40)
        self.assertEqual(parse_amount("twenty"), 20)
        self.assertEqual(parse_amount("max"), 100)
        self.assertEqual(parse_amount("full"), 100)
        self.assertIsNone(parse_amount("a lot"))
        self.assertIsNone(parse_amount(""))


class VolumeTests(unittest.TestCase):

    def test_get_volume(self):
        volume, _, controller = make_controller(FakeVolume(level=35))

        self.assertEqual(
            controller.handle("what is the volume"),
            "The volume is at 35 percent.",
        )

    def test_get_volume_when_muted(self):
        volume, _, controller = make_controller(
            FakeVolume(level=35, muted=True)
        )

        self.assertEqual(
            controller.handle("how loud is it"),
            "The volume is at 35 percent and muted.",
        )

    def test_set_volume(self):
        volume, _, controller = make_controller(FakeVolume(level=30))

        reply = controller.handle("set the volume to 40 percent")

        self.assertEqual(reply, "Volume set to 40 percent.")
        self.assertEqual(volume.sets, [40])

    def test_set_volume_word_number(self):
        volume, _, controller = make_controller(FakeVolume())

        controller.handle("set volume to twenty five")

        self.assertEqual(volume.sets, [25])

    def test_set_volume_too_high(self):
        volume, _, controller = make_controller(FakeVolume())

        reply = controller.handle("set the volume to 150")

        self.assertEqual(reply, PERCENTAGE_MESSAGE)
        self.assertEqual(volume.sets, [])

    def test_set_volume_negative(self):
        volume, _, controller = make_controller(FakeVolume())

        controller.handle("set the volume to -10")

        self.assertEqual(volume.sets, [])

    def test_volume_up_default_step(self):
        volume, _, controller = make_controller(FakeVolume(level=30))

        reply = controller.handle("turn the volume up")

        self.assertEqual(reply, "Volume is now 40 percent.")
        self.assertEqual(volume.sets, [40])

    def test_volume_down_by_amount(self):
        volume, _, controller = make_controller(FakeVolume(level=60))

        reply = controller.handle("lower the volume by 15 percent")

        self.assertEqual(reply, "Volume is now 45 percent.")
        self.assertEqual(volume.sets, [45])

    def test_volume_up_never_passes_100(self):
        volume, _, controller = make_controller(FakeVolume(level=95))

        controller.handle("volume up by 20")

        self.assertEqual(volume.sets, [100])

    def test_volume_down_never_goes_below_zero(self):
        volume, _, controller = make_controller(FakeVolume(level=5))

        controller.handle("decrease the volume by 20")

        self.assertEqual(volume.sets, [0])

    def test_increase_volume_phrasings(self):
        for text in (
            "turn it up",  # not a volume command: "it" is too vague
        ):
            self.assertIsNone(parse_system_command(text), text)

        for text in (
            "increase the volume",
            "raise volume by 5",
            "volume louder",
            "make it louder",
        ):
            volume, _, controller = make_controller(FakeVolume(level=20))

            controller.handle(text)

            self.assertTrue(volume.sets, text)

    def test_mute(self):
        volume, _, controller = make_controller(FakeVolume())

        self.assertEqual(controller.handle("mute"), "Muted the audio.")
        self.assertEqual(volume.mute_calls, [True])

    def test_unmute(self):
        volume, _, controller = make_controller(FakeVolume(muted=True))

        self.assertEqual(
            controller.handle("unmute the audio"), "Unmuted the audio."
        )
        self.assertEqual(volume.mute_calls, [False])

    def test_no_audio_device(self):
        volume = FakeVolume()
        volume.error = "I could not find an audio output device."
        _, _, controller = make_controller(volume)

        self.assertEqual(
            controller.handle("set the volume to 40"),
            "I could not find an audio output device.",
        )

    def test_volume_error_while_reading(self):
        volume = FakeVolume()
        volume.error = "I could not read the volume."
        _, _, controller = make_controller(volume)

        self.assertEqual(
            controller.handle("what is the volume"),
            "I could not read the volume.",
        )


class BrightnessTests(unittest.TestCase):

    def test_get_brightness(self):
        _, _, controller = make_controller(brightness=FakeBrightness(80))

        self.assertEqual(
            controller.handle("what is the brightness"),
            "The screen brightness is at 80 percent.",
        )

    def test_set_brightness(self):
        _, brightness, controller = make_controller()

        reply = controller.handle("set the brightness to 45 percent")

        self.assertEqual(reply, "Brightness set to 45 percent.")
        self.assertEqual(brightness.sets, [45])

    def test_brightness_up_and_down(self):
        _, brightness, controller = make_controller(
            brightness=FakeBrightness(50)
        )

        self.assertEqual(
            controller.handle("brightness up"),
            "Brightness is now 60 percent.",
        )
        self.assertEqual(
            controller.handle("make the screen dimmer"),
            "Brightness is now 50 percent.",
        )
        self.assertEqual(brightness.sets, [60, 50])

    def test_reduce_brightness_clamps_at_zero(self):
        _, brightness, controller = make_controller(
            brightness=FakeBrightness(5)
        )

        controller.handle("reduce the brightness by 30")

        self.assertEqual(brightness.sets, [0])

    def test_unsupported_display(self):
        brightness = FakeBrightness()
        brightness.error = "I cannot control this screen's brightness."
        _, _, controller = make_controller(brightness=brightness)

        self.assertEqual(
            controller.handle("what is the brightness"),
            "I cannot control this screen's brightness.",
        )
        self.assertEqual(brightness.sets, [])

    def test_failed_change_is_not_reported_as_success(self):
        brightness = FakeBrightness()
        brightness.error = (
            "Windows did not apply that brightness; the screen is still at "
            "100 percent."
        )
        _, _, controller = make_controller(brightness=brightness)

        reply = controller.handle("set the brightness to 30")

        self.assertIn("did not apply", reply)
        self.assertNotIn("set to", reply)
        self.assertEqual(brightness.sets, [])

    def test_brightness_value_validation(self):
        _, brightness, controller = make_controller()

        reply = controller.handle("set the brightness to 120")

        self.assertEqual(reply, PERCENTAGE_MESSAGE)
        self.assertEqual(brightness.sets, [])


class ParsingTests(unittest.TestCase):

    def test_system_commands_parse(self):
        self.assertEqual(
            parse_system_command("what is the volume")["action"],
            "volume_get",
        )
        self.assertEqual(
            parse_system_command("set the volume to 40")["action"],
            "volume_set",
        )
        self.assertEqual(
            parse_system_command("turn the volume down")["action"],
            "volume_change",
        )
        self.assertEqual(
            parse_system_command("mute")["action"], "volume_mute"
        )
        self.assertEqual(
            parse_system_command("unmute")["action"], "volume_unmute"
        )
        self.assertEqual(
            parse_system_command("what is the brightness")["action"],
            "brightness_get",
        )
        self.assertEqual(
            parse_system_command("dim the screen by 20")["action"],
            "brightness_change",
        )
        self.assertEqual(
            parse_system_command("set brightness to 30")["action"],
            "brightness_set",
        )

    def test_other_sentences_are_not_system_commands(self):
        for text in [
            "What is Python?",
            "Open my Documents folder.",
            "Find my PDF files.",
            "Copy hello to my clipboard.",
            "Close chrome.",
            "List my windows.",
            "",
        ]:
            self.assertIsNone(parse_system_command(text), text)


class FakeClipboardBackend(ClipboardBackend):
    def __init__(self):
        self.text = "hello"

    def read(self):
        return (TEXT, self.text) if self.text else (EMPTY, "")

    def write(self, text):
        self.text = text

    def clear(self):
        self.text = ""


class FakeWindowBackend(WindowBackend):
    def list_windows(self):
        return []


class JarvisIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

        base = Path(self.folder.name)
        self.documents = base / "Documents"
        self.documents.mkdir()
        (self.documents / "notes.txt").write_text("hello", encoding="utf-8")

        self.files = FileManager(allowed_directories=[self.documents])
        self.volume = FakeVolume(level=30)
        self.brightness = FakeBrightness(level=70)

    def make_jarvis(self):
        jarvis = JARVIS(
            files=FileController(manager=self.files),
            clipboard=ClipboardController(
                clipboard=ClipboardManager(
                    backend=FakeClipboardBackend()
                ),
                files=self.files,
            ),
            windows=WindowController(
                windows=WindowManager(backend=FakeWindowBackend())
            ),
            system=SystemController(
                system=SystemControl(
                    volume=self.volume, brightness=self.brightness
                )
            ),
        )
        jarvis.llm = MagicMock()
        jarvis.llm.generate.return_value = "The answer."
        return jarvis

    def test_system_commands_skip_the_llm(self):
        jarvis = self.make_jarvis()

        self.assertEqual(
            jarvis.ask("set the volume to 25"),
            "Volume set to 25 percent.",
        )
        jarvis.llm.generate.assert_not_called()
        self.assertEqual(self.volume.sets, [25])
        self.assertEqual(len(jarvis.conversation), 1)

    def test_other_commands_still_work(self):
        jarvis = self.make_jarvis()

        self.assertIn("notes.txt", jarvis.ask("Find my text files."))
        self.assertIn("hello", jarvis.ask("read my clipboard"))
        jarvis.llm.generate.assert_not_called()

    def test_normal_questions_reach_the_llm(self):
        jarvis = self.make_jarvis()

        self.assertEqual(jarvis.ask("What is Python?"), "The answer.")
        jarvis.llm.generate.assert_called_once()

    def test_windows_commands_still_parse(self):
        jarvis = self.make_jarvis()

        self.assertEqual(
            jarvis.ask("list my windows"),
            "I do not see any open windows.",
        )


class SettingsTests(unittest.TestCase):

    def test_system_settings_exist(self):
        from config.settings import Settings

        self.assertIsInstance(Settings.SYSTEM_CONTROL_ENABLED, bool)
        self.assertGreater(Settings.VOLUME_STEP, 0)
        self.assertGreater(Settings.BRIGHTNESS_STEP, 0)
        self.assertGreater(Settings.BRIGHTNESS_TIMEOUT, 0)


if __name__ == "__main__":
    unittest.main()

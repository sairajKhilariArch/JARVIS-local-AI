"""
Screen capture for JARVIS.

One picture is taken only when the user asks for one. The picture goes to the
system temp folder, is used for OCR, and is deleted right after the answer.
Nothing is recorded in the background and nothing stays on disk unless the
caller asks to keep the file.
"""

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from computer_control.control_errors import ControlError, ControlUnavailable
from config.settings import Settings


CAPTURE_FAILED = (
    "I could not capture the screen. The screen may be locked or another "
    "program may block the capture."
)


@dataclass(frozen=True)
class Capture:
    path: Path
    width: int
    height: int

    def label(self):
        return f"{self.width} by {self.height} pixels"


class PyAutoGuiBackend:
    """The real screen, through PyAutoGUI and Pillow."""

    def __init__(self):
        try:
            import pyautogui
            from PIL import Image  # noqa: F401 - proves Pillow is present
        except Exception as error:  # pragma: no cover - needs a real desktop
            raise ControlUnavailable(
                "Screen capture needs the PyAutoGUI and Pillow libraries. "
                "Install them with 'pip install pyautogui pillow'."
            ) from error

        self._gui = pyautogui

    def size(self):
        width, height = self._gui.size()

        return int(width), int(height)

    def grab(self, all_screens=False):
        return self._gui.screenshot(allScreens=all_screens)

    def save(self, image, path):
        image.save(str(path))


class ScreenCapture:
    """Capture the primary display (or all displays) on request."""

    def __init__(self, backend=None, directory=None):

        self._backend = backend
        # The temp folder keeps a screenshot out of the project.
        self.directory = Path(directory) if directory is not None else None

    @property
    def backend(self):
        if self._backend is None:
            self._backend = PyAutoGuiBackend()

        return self._backend

    def capture(self, all_screens=False):
        """A new PNG file for one picture, or ControlError."""

        if all_screens and not Settings.CONTROL_CAPTURE_ALL_SCREENS:
            all_screens = False

        directory = Path(
            self.directory
            if self.directory is not None
            else tempfile.gettempdir()
        )

        try:
            directory.mkdir(parents=True, exist_ok=True)
            image = self.backend.grab(all_screens)
            handle, name = tempfile.mkstemp(
                prefix="jarvis-screen-", suffix=".png", dir=str(directory)
            )

            # Close the handle at once, or Windows keeps the file locked.
            os.close(handle)

            path = Path(name)
            self.backend.save(image, path)

            width, height = image.size

            return Capture(path=path, width=int(width), height=int(height))

        except ControlError:  # pragma: no cover - defensive
            raise
        except OSError as error:
            raise ControlError(CAPTURE_FAILED) from error
        except Exception as error:
            raise ControlError(CAPTURE_FAILED) from error

    def discard(self, capture):
        """Delete a picture. A missing file is fine."""

        try:
            Path(capture.path).unlink(missing_ok=True)
        except OSError:
            pass

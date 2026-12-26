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

    def grab_region(self, rect):
        left, top, width, height = rect

        return self._gui.screenshot(
            region=(int(left), int(top), int(width), int(height))
        )

    def save(self, image, path):
        image.save(str(path))

    def active_window_rect(self):
        """(left, top, width, height) of the window in front."""

        try:
            import pygetwindow as windows
        except Exception as error:  # pragma: no cover - needs the library
            raise ControlError(
                "Reading the active window needs the pygetwindow library."
            ) from error

        try:
            window = windows.getActiveWindow()
        except Exception as error:
            raise ControlError(
                "I cannot read the active window on this desktop."
            ) from error

        if window is None:
            raise ControlError(
                "I cannot see an active window. Click the window you want, "
                "then ask again."
            )

        width = int(getattr(window, "width", 0) or 0)
        height = int(getattr(window, "height", 0) or 0)

        if width <= 0 or height <= 0:
            raise ControlError(
                "The active window is minimized or has no visible area."
            )

        return (
            int(getattr(window, "left", 0) or 0),
            int(getattr(window, "top", 0) or 0),
            width,
            height,
        )

    def grab_all_screens(self):
        return self._gui.screenshot(allScreens=True)

    def windows(self):
        """Visible titled windows as dicts. Best effort, empty on failure."""
        try:
            import pygetwindow as windows
        except Exception:
            return []
        try:
            rows = windows.getAllWindows()
        except Exception:
            return []
        out = []
        for win in rows:
            try:
                title = str(getattr(win, "title", "") or "").strip()
                if not title:
                    continue
                width = int(getattr(win, "width", 0) or 0)
                height = int(getattr(win, "height", 0) or 0)
                if width <= 0 or height <= 0:
                    continue
                out.append({
                    "title": title,
                    "left": int(getattr(win, "left", 0) or 0),
                    "top": int(getattr(win, "top", 0) or 0),
                    "width": width,
                    "height": height,
                })
            except Exception:
                continue
        return out

    def screens(self):
        """Every display as (left, top, width, height). Best effort."""

        try:
            import pygetwindow as windows

            return [
                (
                    int(screen.left),
                    int(screen.top),
                    int(screen.width),
                    int(screen.height),
                )
                for screen in windows.getAllScreens()
            ]
        except Exception:  # pragma: no cover - depends on the desktop
            return []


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

        try:
            image = self.backend.grab(all_screens)
        except ControlError:
            raise
        except Exception as error:
            raise ControlError(CAPTURE_FAILED) from error

        return self._save(image)

    def capture_region(self, left, top, width, height):
        """A new PNG file for one screen area, or ControlError."""
        try:
            left = int(left); top = int(top)
            width = int(width); height = int(height)
        except (TypeError, ValueError) as error:
            raise ControlError("That screen area is not valid.") from error
        if width <= 0 or height <= 0:
            raise ControlError("That screen area is empty. Drag a box first.")
        grab_region = getattr(self.backend, "grab_region", None)
        if grab_region is None:
            raise ControlError("This screen backend cannot capture one area.")
        try:
            image = grab_region((left, top, width, height))
        except ControlError:
            raise
        except Exception as error:
            raise ControlError(CAPTURE_FAILED) from error
        return self._save(image)

    def capture_window_rect(self, left, top, width, height):
        """A new PNG file for one chosen window area. Same as a region."""
        return self.capture_region(left, top, width, height)

    def capture_all(self):
        """A new PNG file with every display, or ControlError."""
        grab_all = getattr(self.backend, "grab_all_screens", None)
        if grab_all is None:
            image = self.backend.grab(True)
        else:
            try:
                image = grab_all()
            except Exception as error:
                raise ControlError(CAPTURE_FAILED) from error
        return self._save(image)

    def list_windows(self):
        """Visible titled windows (title + rect). Empty when unsure."""
        getter = getattr(self.backend, "windows", None)
        if getter is None:
            return []
        try:
            return list(getter())
        except Exception:
            return []

    def capture_window(self):
        """A new PNG file for the window in front, or ControlError.

        This is best effort: a few Windows apps do not report their frame
        position, and a minimized window has no visible area.
        """

        rect = self.backend.active_window_rect()
        grab_region = getattr(self.backend, "grab_region", None)

        if grab_region is None:
            raise ControlError(
                "This screen backend cannot capture one window."
            )

        try:
            image = grab_region(rect)
        except ControlError:
            raise
        except Exception as error:
            raise ControlError(CAPTURE_FAILED) from error

        return self._save(image)

    def information(self):
        """Size data for the main screen and every display."""

        width, height = self.backend.size()
        screens = []

        getter = getattr(self.backend, "screens", None)

        if getter is not None:
            try:
                screens = list(getter())
            except Exception:
                screens = []

        return {
            "width": int(width),
            "height": int(height),
            "screens": screens,
        }

    def _save(self, image):
        """One picture from an image, as a temporary PNG file."""

        directory = Path(
            self.directory
            if self.directory is not None
            else tempfile.gettempdir()
        )

        try:
            directory.mkdir(parents=True, exist_ok=True)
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
        """Delete a picture. Returns True only when the file is gone."""

        path = Path(capture.path)

        try:
            path.unlink(missing_ok=True)
        except OSError:
            return False

        try:
            return not path.exists()
        except OSError:
            return False

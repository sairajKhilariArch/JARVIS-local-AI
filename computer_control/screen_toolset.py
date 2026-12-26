"""
Screen capture and OCR tools for the unified tool registry.

All work is local. One picture is taken only after a request, it goes to the
system temp folder, and it is deleted before the reply. OCR uses Tesseract,
which runs offline.

Tools:

- capture_screen()
- capture_active_window()
- get_screen_information()
- extract_screen_text()
- extract_text_from_image(image)
- describe_screen(question="")  (vision model if loaded, else OCR)
- list_screen_windows()
- capture_screen_region(left, top, width, height)

The first capture in a session asks for permission. The master switch
`SCREEN_CAPTURE_ENABLED` decides whether these tools exist at all. OCR text
is returned in the tool data, never in the short spoken message, so the
audit log cannot keep screen content.
"""

import time
from pathlib import Path

from computer_control.control_errors import (
    ControlError,
    ControlUnavailable,
    OcrUnavailable,
)
from computer_control.ocr import OCR_UNAVAILABLE, OcrEngine
from computer_control.screen import ScreenCapture
from config.settings import Settings
from tools.errors import InvalidArguments, ToolFailed
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter


PERMISSION = "screen"

TOOL_NAMES = (
    "capture_screen",
    "capture_active_window",
    "get_screen_information",
    "extract_screen_text",
    "extract_text_from_image",
    "describe_screen",
    "list_screen_windows",
    "capture_screen_region",
)

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")

NO_TEXT = (
    "I captured the screen, but I did not find readable text in the "
    "picture."
)

CAPTURE_FAILED = (
    "I could not capture the screen. The screen may be locked or another "
    "program may block the capture."
)

CONSENT_MESSAGE = (
    "I will take one picture of your screen and read its text with OCR on "
    "this computer. The picture is deleted at once and nothing is sent to "
    "the internet. Say confirm to allow one capture."
)


def _checked(function):
    """Turn a control error into a clear, safe tool error."""

    def wrapper(**arguments):
        try:
            return function(**arguments)
        except OcrUnavailable as error:
            # Always give the install hint, never the raw library text.
            raise InvalidArguments(OCR_UNAVAILABLE) from error
        except (ControlError, ControlUnavailable) as error:
            raise InvalidArguments(str(error)) from error
        except OSError as error:
            raise ToolFailed(CAPTURE_FAILED) from error

    wrapper.__name__ = getattr(function, "__name__", "tool")

    return wrapper


def check_image_path(value):
    """A readable image path, or InvalidArguments."""

    text = str(value or "").strip()

    if not text:
        raise InvalidArguments("Please give the path of an image file.")

    path = Path(text)

    if not path.is_file():
        raise InvalidArguments("That image file does not exist.")

    if path.suffix.lower() not in IMAGE_SUFFIXES:
        raise InvalidArguments(
            "I can read PNG, JPEG, BMP, WEBP and TIFF pictures only."
        )

    try:
        size = path.stat().st_size
    except OSError as error:
        raise InvalidArguments("I cannot read that image file.") from error

    if size > Settings.SCREEN_MAX_IMAGE_BYTES:
        raise InvalidArguments("That image file is too large for me to read.")

    return path


def build_screen_registry(
    registry=None,
    screen=None,
    ocr=None,
    permission=PERMISSION,
    vision=None,
):
    """Register the screen and OCR tools. Returns the registry."""

    registry = registry if registry is not None else ToolRegistry()
    screen = screen if screen is not None else ScreenCapture()
    ocr = ocr if ocr is not None else OcrEngine()
    if vision is None:
        try:
            from app.vision import ScreenVisionService

            vision = ScreenVisionService(screen=screen, ocr=ocr)
        except Exception:
            vision = None

    # One "yes" is valid for SCREEN_CONSENT_TTL_SECONDS. After that the
    # next capture asks again. The switch can require it every time.
    consent = {"given": False, "at": 0.0}

    def consent_fresh():
        if not consent.get("given"):
            return False
        ttl = float(getattr(Settings, "SCREEN_CONSENT_TTL_SECONDS", 300) or 0)
        if ttl <= 0:
            return True
        return (time.monotonic() - float(consent.get("at") or 0.0)) <= ttl

    def ask_first(arguments):
        return bool(Settings.SCREEN_CONFIRM_FIRST_CAPTURE) and not consent_fresh()

    def mark_consent():
        consent["given"] = True
        consent["at"] = time.monotonic()

    def discard_picture(capture):
        """Delete one picture and report whether the file is really gone."""

        try:
            screen.discard(capture)
        except Exception:
            return False

        try:
            return not Path(capture.path).exists()
        except OSError:
            return False

    def read_and_discard(capture):
        """OCR one picture, then always delete it.

        Returns (ocr result, deleted). The deletion runs on success and on
        failure, and deleted is True only when the file is gone.
        """

        try:
            result = ocr.read_detailed(capture)
        except Exception:
            discard_picture(capture)
            raise

        return result, discard_picture(capture)

    def capture_screen():
        capture = screen.capture()
        width, height = capture.width, capture.height
        deleted = discard_picture(capture)
        mark_consent()

        if deleted:
            message = (
                f"Captured the main screen: {width} by {height} pixels. "
                "The picture was not kept."
            )
        else:
            message = (
                f"Captured the main screen: {width} by {height} pixels. "
                "I could not delete the picture file in the temp folder."
            )

        return {
            "message": message,
            "data": {
                "width": width,
                "height": height,
                "kept": not deleted,
                "cleanup": "deleted" if deleted else "failed",
            },
        }

    def capture_active_window():
        capture = screen.capture_window()
        width, height = capture.width, capture.height
        deleted = discard_picture(capture)
        mark_consent()

        if deleted:
            message = (
                f"Captured the active window: {width} by {height} "
                "pixels. The picture was not kept. This is best effort: "
                "some applications do not report their window area."
            )
        else:
            message = (
                f"Captured the active window: {width} by {height} "
                "pixels. I could not delete the picture file in the temp "
                "folder. This is best effort: some applications do not "
                "report their window area."
            )

        return {
            "message": message,
            "data": {
                "width": width,
                "height": height,
                "kept": not deleted,
                "cleanup": "deleted" if deleted else "failed",
            },
        }

    def get_screen_information():
        information = screen.information()
        width = information["width"]
        height = information["height"]
        screens = information.get("screens") or []

        message = f"The main screen is {width} by {height} pixels."

        if len(screens) > 1:
            message += f" I see {len(screens)} displays."

        return {"message": message, "data": dict(information)}

    def extract_screen_text():
        capture = screen.capture()
        result, deleted = read_and_discard(capture)
        mark_consent()

        if deleted:
            message = (
                f"I read {result['characters']} characters from the screen "
                "with OCR. The picture was deleted."
            )
        else:
            message = (
                f"I read {result['characters']} characters from the screen "
                "with OCR. I could not delete the picture file in the temp "
                "folder."
            )

        return {
            "message": message,
            "data": {
                **result,
                "vision": False,
                "cleanup": "deleted" if deleted else "failed",
            },
        }

    def extract_text_from_image(image):
        path = check_image_path(image)
        result = ocr.read_detailed(path)

        return {
            "message": (
                f"I read {result['characters']} characters from the picture."
            ),
            "data": {
                **result,
                "file": path.name,
            },
        }

    def describe_screen(question=""):
        """Capture once, look with vision if loaded, else OCR. Deletes file."""
        from app.vision import VisionFailed, VisionUnavailable

        capture = screen.capture()
        mark_consent()
        try:
            if vision is None:
                result, deleted = read_and_discard(capture)
                cleanup_note = (
                    "The picture was deleted."
                    if deleted
                    else "I could not delete the picture file in the temp folder."
                )
                return {
                    "message": (
                        f"I read {result['characters']} characters from "
                        "the screen with OCR. No vision model is loaded, "
                        "so I cannot understand the picture itself. "
                        + cleanup_note
                    ),
                    "data": {
                        **result,
                        "vision": False,
                        "cleanup": "deleted" if deleted else "failed",
                    },
                }
            vision.set_current(capture, "entire screen")
            try:
                out = vision.describe_or_ocr(capture, "entire screen")
            except VisionUnavailable as error:
                raise InvalidArguments(str(error)) from error
            except VisionFailed as error:
                raise InvalidArguments(str(error)) from error
            text = str(out.get("text") or "")
            return {
                "message": text[:1200],
                "data": {
                    "vision": bool(out.get("vision")),
                    "model": str(out.get("model") or ""),
                    "text": text,
                    "label": str(out.get("label") or ""),
                },
            }
        finally:
            if vision is not None:
                vision.discard_current(keep_file=False)
            else:
                screen.discard(capture)

    def list_screen_windows():
        windows = screen.list_windows()
        titles = [str(w.get("title") or "") for w in windows if w.get("title")]
        return {
            "message": (
                "Open windows: " + ", ".join(titles[:12])
                if titles else "I do not see any titled open windows."
            ),
            "data": {"windows": windows, "count": len(windows)},
        }

    def capture_screen_region(left=0, top=0, width=0, height=0, question=""):
        """Capture one chosen area once, describe it, delete the file."""
        from app.vision import VisionFailed, VisionUnavailable

        capture = screen.capture_region(left, top, width, height)
        mark_consent()
        try:
            if vision is None:
                result, deleted = read_and_discard(capture)
                return {
                    "message": (
                        f"I read {result['characters']} characters from "
                        "that screen area with OCR. "
                        + (
                            "The picture was deleted."
                            if deleted
                            else "I could not delete the picture file in the "
                            "temp folder."
                        )
                    ),
                    "data": {
                        **result,
                        "vision": False,
                        "cleanup": "deleted" if deleted else "failed",
                    },
                }
            vision.set_current(capture, "screen area")
            try:
                if str(question or "").strip():
                    answer, _used, model_id = vision.analyse_current(
                        question=str(question)
                    )
                    out = {"text": answer, "vision": True,
                           "model": model_id, "label": "screen area"}
                else:
                    out = vision.describe_or_ocr(capture, "screen area")
            except VisionUnavailable as error:
                raise InvalidArguments(str(error)) from error
            except VisionFailed as error:
                raise InvalidArguments(str(error)) from error
            text = str(out.get("text") or "")
            return {
                "message": text[:1200],
                "data": {
                    "vision": bool(out.get("vision")),
                    "model": str(out.get("model") or ""),
                    "text": text,
                    "label": str(out.get("label") or ""),
                },
            }
        finally:
            if vision is not None:
                vision.discard_current(keep_file=False)
            else:
                screen.discard(capture)

    # ------------------------------------------------------------------

    registry.register(Tool(
        name="capture_screen",
        description="Capture the main screen once and delete the picture. "
                    "Use it to check screen access; it does not read text.",
        handler=_checked(capture_screen),
        permissions=(permission,),
        category="screen",
        destructive=True,
        confirm_message=CONSENT_MESSAGE,
        confirm_if=ask_first,
    ))

    registry.register(Tool(
        name="capture_active_window",
        description="Capture the window in front once and delete the "
                    "picture. Best effort.",
        handler=_checked(capture_active_window),
        permissions=(permission,),
        category="screen",
        destructive=True,
        confirm_message=CONSENT_MESSAGE,
        confirm_if=ask_first,
    ))

    registry.register(Tool(
        name="get_screen_information",
        description="Read the screen size and the number of displays. It "
                    "does not capture anything.",
        handler=_checked(get_screen_information),
        permissions=(permission,),
        category="screen",
    ))

    registry.register(Tool(
        name="extract_screen_text",
        description="Capture the main screen once, read the visible text "
                    "with OCR, and delete the picture.",
        handler=_checked(extract_screen_text),
        permissions=(permission,),
        category="screen",
        destructive=True,
        confirm_message=CONSENT_MESSAGE,
        confirm_if=ask_first,
    ))

    registry.register(Tool(
        name="extract_text_from_image",
        description="Read the text from an image file on this computer "
                    "with OCR.",
        handler=_checked(extract_text_from_image),
        permissions=(permission,),
        category="screen",
        parameters=(
            Parameter(
                "image", "string", "The path of an image file",
                min_length=1, max_length=260,
            ),
        ),
    ))

    registry.register(Tool(
        name="describe_screen",
        description="Look at the whole screen once. Uses a loaded local "
                    "vision model if one is running in LM Studio; else "
                    "reads visible text with OCR and says so. The picture "
                    "is deleted after. Optional question about the screen.",
        handler=_checked(describe_screen),
        permissions=(permission,),
        category="screen",
        destructive=True,
        confirm_message=CONSENT_MESSAGE,
        confirm_if=ask_first,
        parameters=(
            Parameter(
                "question", "string", "Optional question about the screen",
                required=False, max_length=500,
            ),
        ),
    ))

    registry.register(Tool(
        name="list_screen_windows",
        description="List open titled windows. Takes no picture.",
        handler=_checked(list_screen_windows),
        permissions=(permission,),
        category="screen",
    ))

    registry.register(Tool(
        name="capture_screen_region",
        description="Capture one screen area once (left, top, width, "
                    "height) and describe it with a vision model if "
                    "loaded, else OCR. Picture is deleted after.",
        handler=_checked(capture_screen_region),
        permissions=(permission,),
        category="screen",
        destructive=True,
        confirm_message=CONSENT_MESSAGE,
        confirm_if=ask_first,
        parameters=(
            Parameter("left", "integer", "Left in pixels", required=True),
            Parameter("top", "integer", "Top in pixels", required=True),
            Parameter("width", "integer", "Width in pixels", required=True),
            Parameter("height", "integer", "Height in pixels", required=True),
            Parameter(
                "question", "string", "Optional question about that area",
                required=False, max_length=500,
            ),
        ),
    ))

    return registry

"""
OCR for screen pictures.

The local Granite model is text only: it cannot look at a picture. So JARVIS
turns the picture into text here, and only that text goes to the model.

OCR uses Tesseract through the pytesseract library. When either part is
missing, JARVIS says what to install instead of pretending it can see.
"""

from pathlib import Path

from computer_control.control_errors import ControlError, OcrUnavailable
from config.settings import Settings


OCR_UNAVAILABLE = (
    "I can capture the screen, but I cannot read text from it yet. OCR "
    "needs the Tesseract program and the pytesseract library. Install "
    "Tesseract for Windows, then run 'pip install pytesseract'."
)

NO_TEXT = (
    "I captured the screen, but I did not find readable text in the "
    "picture."
)


TESSERACT_PATHS = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)


def find_tesseract():
    """The Tesseract program path, or None when it is not installed."""

    configured = str(getattr(Settings, "CONTROL_TESSERACT_PATH", "") or "")

    if configured and Path(configured).is_file():
        return configured

    for candidate in TESSERACT_PATHS:
        if Path(candidate).is_file():
            return candidate

    import shutil

    found = shutil.which("tesseract")

    return found or None


class TesseractReader:
    """The real OCR engine, through pytesseract and Tesseract."""

    def __init__(self, languages=None, config=None):
        try:
            import pytesseract
        except Exception as error:  # pragma: no cover - needs the library
            raise OcrUnavailable(OCR_UNAVAILABLE) from error

        program = find_tesseract()

        if program is None:  # pragma: no cover - needs the program
            raise OcrUnavailable(OCR_UNAVAILABLE)

        pytesseract.pytesseract.tesseract_cmd = program

        try:
            pytesseract.get_tesseract_version()
        except Exception as error:  # pragma: no cover - needs the program
            raise OcrUnavailable(OCR_UNAVAILABLE) from error

        self._reader = pytesseract
        self.languages = languages or Settings.CONTROL_OCR_LANGUAGES
        self.config = config or Settings.CONTROL_OCR_CONFIG

    def read(self, path):
        return self._reader.image_to_string(
            str(path), lang=self.languages, config=self.config
        )


class OcrEngine:
    """Read the text from one picture, with safe fallbacks."""

    def __init__(self, reader=None):

        self._reader = reader

    @property
    def reader(self):
        if self._reader is None:
            self._reader = TesseractReader()

        return self._reader

    def available(self):
        try:
            self.reader  # noqa: B018 - builds it
        except OcrUnavailable:
            return False

        return True

    def read(self, capture):
        """The visible text of a capture, or ControlError / OcrUnavailable."""

        path = Path(getattr(capture, "path", capture))

        if not path.exists():
            raise ControlError("The screen picture is not there any more.")

        try:
            text = self.reader.read(path)
        except OcrUnavailable:
            raise
        except OSError as error:
            raise ControlError(
                "I could not read the screen picture because of a file error."
            ) from error
        except Exception as error:
            raise ControlError(
                "I could not read text from the screen picture."
            ) from error

        cleaned = self.clean(text)

        if not cleaned:
            raise ControlError(NO_TEXT)

        return cleaned

    def read_detailed(self, capture):
        """Structured OCR output: text, characters and lines."""

        text = self.read(capture)
        lines = [line for line in text.splitlines() if line.strip()]

        return {
            "text": text,
            "characters": len(text),
            "lines": len(lines),
            "words": len(text.split()),
        }

    @staticmethod
    def clean(text):
        """One line per line, no runs of blank lines, inside the size limit."""

        lines = []
        blank = False

        for raw in str(text or "").splitlines():
            line = " ".join(raw.split())

            if not line:
                if lines and not blank:
                    lines.append("")
                blank = True
                continue

            blank = False
            lines.append(line)

        value = "\n".join(lines).strip()

        limit = Settings.CONTROL_SCREEN_MAX_CHARS

        if len(value) > limit:
            value = value[:limit].rstrip() + "\n[more text was not shown]"

        return value

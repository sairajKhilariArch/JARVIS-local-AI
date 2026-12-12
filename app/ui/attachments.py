"""
Shared attachment reading for the main chat and the HUD (Phase 5).

One rule set, used by both windows. Nothing is uploaded. Nothing is
copied to a temp folder. An attached file is read where it is, its
text goes into the next message, and the file itself is never run.

Genuinely supported:
- Text and code files (the preset in main chat): read as UTF-8 text,
  capped, with an honest note when cut.
- Images (PNG/JPG/JPEG/WebP/BMP/GIF): only when a local vision model
  is loaded in LM Studio. The existing VisionClient is reused. If no
  vision model is loaded, the attachment is refused with a clear
  reason. We never pretend a text model read a picture.

Not supported (no reader exists in this project):
- PDF, DOCX, XLSX and every other binary format. They are refused
  with a clear reason, never read as garbage text.

Vision calls can take a while, so image analysis is prepared on a
worker thread by the caller. This module only reads and validates.
"""

import re
import time
from pathlib import Path

from app.vision import VisionClient, VisionFailed, VisionUnavailable

# Same text preset as the main chat Attach button.
TEXT_EXTENSIONS = frozenset({
    ".py", ".pyw", ".js", ".ts", ".tsx", ".jsx", ".json", ".csv",
    ".html", ".htm", ".css", ".xml", ".yaml", ".yml", ".toml", ".ini",
    ".log", ".txt", ".md", ".markdown", ".ps1", ".bat", ".sh", ".sql",
    ".cfg", ".r", ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".go",
    ".rs", ".rb", ".php", ".swift", ".kt", ".scala", ".lua", ".pl",
})

IMAGE_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
})

# Binary office/pdf formats. No local reader exists for these yet.
BINARY_EXTENSIONS = frozenset({
    ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt",
    ".odt", ".ods", ".zip", ".exe", ".dll", ".bin",
})

MAX_FILE_BYTES = 2_000_000
MAX_TEXT_CHARS = 12000
MAX_ATTACHMENTS = 6

FILE_FILTER = (
    "Supported files (*.txt *.md *.py *.pyw *.js *.ts *.tsx *.jsx "
    "*.json *.csv *.html *.css *.xml *.yaml *.yml *.toml *.ini *.log "
    "*.ps1 *.bat *.sh *.sql *.png *.jpg *.jpeg *.webp *.bmp *.gif);"
    "Text and code files (*.txt *.md *.py *.pyw *.js *.ts *.tsx *.jsx "
    "*.json *.csv *.html *.css *.xml *.yaml *.yml *.toml *.ini *.log);"
    "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"
)

DETAIL_PROMPT = (
    "Describe this attached image clearly: what is in it, any visible "
    "text read exactly, and anything unusual. Be short and clear. "
    "Do not invent details that are not visible."
)


class AttachmentError(RuntimeError):
    """User-facing reason one file was refused."""


def file_type_label(extension):
    ext = str(extension or "").lower()
    if ext in IMAGE_EXTENSIONS:
        return "Image"
    if ext in TEXT_EXTENSIONS:
        return "Text"
    if ext in BINARY_EXTENSIONS:
        return "Document"
    return "File"


def format_size(size):
    try:
        value = float(size)
    except (TypeError, ValueError):
        return "0 B"
    if value < 1024:
        return f"{int(value)} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value / (1024 * 1024):.2f} MB"


def check_path(path):
    """
    Validate one picked path. Returns (Path, extension, size).
    Raises AttachmentError with a clear reason when refused.
    Never follows anything: the file must be a plain file.
    """
    target = Path(str(path or "")).expanduser()
    if not str(path or "").strip():
        raise AttachmentError("No file was picked.")
    try:
        resolved = target.resolve()
    except OSError as error:
        raise AttachmentError(f"I could not use that path. {error}") from error
    if not resolved.exists():
        raise AttachmentError(f"That file is not there any more: {resolved.name}")
    if not resolved.is_file():
        raise AttachmentError(f"That is not a file: {resolved.name}")
    ext = resolved.suffix.lower()
    if ext in BINARY_EXTENSIONS:
        raise AttachmentError(
            f"I cannot read {resolved.name} yet. JARVIS has no local "
            f"reader for {ext} files. I did not attach it."
        )
    if ext not in TEXT_EXTENSIONS and ext not in IMAGE_EXTENSIONS:
        raise AttachmentError(
            f"I cannot read {resolved.name} ({ext or 'no extension'}). "
            f"Only text, code and picture files are supported. "
            f"I did not attach it."
        )
    try:
        size = resolved.stat().st_size
    except OSError as error:
        raise AttachmentError(
            f"I could not check the size of {resolved.name}. {error}"
        ) from error
    if size > MAX_FILE_BYTES:
        raise AttachmentError(
            f"{resolved.name} is {format_size(size)}, which is over the "
            f"{format_size(MAX_FILE_BYTES)} limit. I did not attach it."
        )
    return resolved, ext, size


def read_text_file(path, ext, size):
    """
    Read one text/code file where it is. Returns a message block:
    [Attached file: name] ... [/Attached file]. Raises
    AttachmentError when the file cannot be read as text.
    The file is only read. It is never run.
    """
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            raise AttachmentError(
                f"I could not read {target.name}. {error}"
            ) from error
    except OSError as error:
        raise AttachmentError(f"I could not read {target.name}. {error}") from error

    # NUL bytes mean this is not really text, however it is named.
    if "\x00" in text:
        raise AttachmentError(
            f"{target.name} does not look like text. I did not attach it."
        )

    note = ""
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
        note = "\n[truncated at 12000 characters]"
    return f"[Attached file: {target.name}]\n{text}{note}\n[/Attached file]"


def is_image(ext):
    return str(ext or "").lower() in IMAGE_EXTENSIONS


def analyse_image(path, question=None, client=None, model_id=None):
    """
    Describe one attached image with the loaded local vision model.
    Reuses VisionClient. Raises AttachmentError with a clear reason
    when no vision model is loaded or the call fails. The picture
    stays where it is; no copy is made.
    """
    target = Path(path)
    client = client or VisionClient()
    try:
        answer = client.analyse(
            str(target), question=question or DETAIL_PROMPT,
            model=model_id or None,
        )
    except VisionUnavailable as error:
        raise AttachmentError(
            f"I cannot look at {target.name} yet. {error} "
            f"I did not attach it. Load a vision model in LM Studio, "
            f"then attach the picture again."
        ) from error
    except VisionFailed as error:
        raise AttachmentError(
            f"I could not read {target.name}: {error} I did not attach it."
        ) from error
    answer = " ".join(str(answer or "").split())
    if not answer:
        raise AttachmentError(
            f"The vision model gave no answer for {target.name}. "
            f"I did not attach it."
        )
    return (
        f"[Attached image: {target.name}]\n"
        f"Vision reading (local model): {answer}\n"
        f"[/Attached image]"
    )


def build_message_block(items, question=None, client=None, model_id=None,
                        image_reader=None):
    """
    Turn prepared items into the text block for one message.
    Each item: {"path", "name", "ext", "size", "kind"}.
    Text items are read. Image items go through image_reader(path)
    (injectable for tests) or analyse_image. Any failure raises
    AttachmentError naming the file. Nothing is sent on failure.
    """
    if not items:
        return ""
    parts = []
    for item in items:
        path = item["path"]
        if item.get("kind") == "image":
            reader = image_reader or (
                lambda p: analyse_image(p, question=question,
                                        client=client, model_id=model_id)
            )
            parts.append(reader(path))
        else:
            parts.append(read_text_file(path, item.get("ext", ""), item.get("size", 0)))
    return "\n\n".join(parts)


def attachment_label(item):
    """Chip text: name · type · size."""
    return (
        f"{item.get('name', '')} · {item.get('type', 'File')} · "
        f"{format_size(item.get('size', 0))}"
    )


# ----------------------------------------------------------------------
# Async preparation for image attachments.
# ----------------------------------------------------------------------

class AttachmentPreparer:
    """
    Prepares attachment blocks off the UI thread.

    Text files are read at pick time (fast, local). Images need a
    vision call, so they are analysed on a worker thread. Results
    arrive through the callback as (items, block, error). The user
    message is appended to the block at send time by the caller.
    """

    def __init__(self, model_id=None):
        self.model_id = model_id
        self._client = None

    def client(self):
        if self._client is None:
            self._client = VisionClient()
        return self._client

    def prepare_image(self, item, on_done):
        """Analyse one image item. Calls on_done(item, error)."""
        import threading

        def work():
            try:
                block = analyse_image(
                    item["path"], client=self.client(),
                    model_id=self.model_id,
                )
                on_done(item, block, "")
            except AttachmentError as error:
                on_done(item, "", str(error))
            except Exception as error:  # never crash the UI thread
                on_done(item, "", f"I could not read {item.get('name')}. {error}")

        threading.Thread(target=work, daemon=True).start()

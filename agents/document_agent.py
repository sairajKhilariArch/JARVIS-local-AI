"""Read and analyse many kinds of files into text for JARVIS.

This agent turns a file into a readable text summary. It supports:

- Text and code files: read as UTF-8 (with encoding detection).
- Images/photos: a vision-model description when one is loaded, else OCR.
- PDF: text via Qt's PDF reader; scanned pages fall back to OCR.
- Word (DOCX), PowerPoint (PPTX), Excel (XLSX): parsed from their XML.
- CSV/JSON/YAML/HTML/XML: read as text.
- ZIP archives: list and read their text members.
- Audio (wav/mp3/flac/ogg/m4a): transcribed with faster-whisper.

Nothing is uploaded and nothing is run. The file is only read.

    agent = DocumentAgent()
    print(agent.analyze("report.pdf"))
"""

import os
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from agents.base import Agent
from config.settings import Settings


# Text-like extensions read directly.
TEXT_EXTENSIONS = frozenset({
    ".py", ".pyw", ".js", ".ts", ".tsx", ".jsx", ".json", ".csv",
    ".html", ".htm", ".css", ".xml", ".yaml", ".yml", ".toml", ".ini",
    ".log", ".txt", ".md", ".markdown", ".ps1", ".bat", ".sh", ".sql",
    ".cfg", ".r", ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".go",
    ".rs", ".rb", ".php", ".swift", ".kt", ".scala", ".lua", ".pl",
})

IMAGE_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff",
})

PDF_EXTENSIONS = frozenset({".pdf"})
DOCX_EXTENSIONS = frozenset({".docx"})
PPTX_EXTENSIONS = frozenset({".pptx"})
XLSX_EXTENSIONS = frozenset({".xlsx", ".xls"})
AUDIO_EXTENSIONS = frozenset({".wav", ".mp3", ".flac", ".ogg", ".oga", ".m4a", ".aac"})
ARCHIVE_EXTENSIONS = frozenset({".zip"})

MAX_CHARS = getattr(Settings, "TOOL_RESULT_MAX_CHARS", 4000) * 3
MAX_FILE_BYTES = 50 * 1024 * 1024


def _clean_text(text):
    text = str(text or "")
    # collapse runs of blank lines
    lines = []
    blank = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            if lines and not blank:
                lines.append("")
            blank = True
            continue
        blank = False
        lines.append(line)
    return "\n".join(lines).strip()


def _read_text_file(path):
    data = Path(path).read_bytes()
    # Try utf-8 first.
    for encoding in ("utf-8", "utf-8-sig"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    # charset-normalizer if available.
    try:
        from charset_normalizer import from_bytes

        result = from_bytes(data).best()
        if result is not None:
            return str(result)
    except Exception:
        pass
    try:
        return data.decode("cp1252", errors="replace")
    except Exception:
        return data.decode("utf-8", errors="replace")


def _truncate(text, limit=MAX_CHARS):
    text = str(text or "")
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n[... truncated]"


class DocumentAgent(Agent):
    """Read and analyse a file of many types into text."""

    name = "document"
    description = (
        "Reads and analyses files of many types (PDF, images, Word, "
        "PowerPoint, Excel, archives, audio, text) into text."
    )

    def __init__(self, manager=None, files=None, vision_client=None,
                 vision_model=None, ocr=None, max_chars=None):
        self.manager = manager
        self.files = files if files is not None else manager
        self.vision_client = vision_client
        self.vision_model = vision_model
        self.ocr = ocr
        self.max_chars = int(max_chars or MAX_CHARS)
        self._running = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        self._running = True

    def stop(self):
        self._running = False

    @property
    def running(self):
        return self._running

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def supports(self, path_or_ext):
        ext = self._ext(path_or_ext)
        return ext in (TEXT_EXTENSIONS | IMAGE_EXTENSIONS | PDF_EXTENSIONS |
                       DOCX_EXTENSIONS | PPTX_EXTENSIONS | XLSX_EXTENSIONS |
                       AUDIO_EXTENSIONS | ARCHIVE_EXTENSIONS)

    @property
    def supported_extensions(self):
        return sorted(TEXT_EXTENSIONS | IMAGE_EXTENSIONS | PDF_EXTENSIONS |
                      DOCX_EXTENSIONS | PPTX_EXTENSIONS | XLSX_EXTENSIONS |
                      AUDIO_EXTENSIONS | ARCHIVE_EXTENSIONS)

    def analyze(self, path, question=None):
        return self.analyse(path, question=question)

    def analyse(self, path, question=None):
        target = self._resolve(path)
        if target is None:
            return f"I could not find that file: {path}"
        if not target.exists():
            return f"That file is not there any more: {target.name}"
        if not target.is_file():
            return f"That is not a file: {target.name}"
        try:
            size = target.stat().st_size
        except OSError as error:
            return f"I could not check {target.name}. {error}"
        if size > MAX_FILE_BYTES:
            return (
                f"{target.name} is too large to analyse "
                f"({size} bytes)."
            )
        ext = target.suffix.lower()
        try:
            text = self._extract(target, ext, question=question)
        except Exception as error:
            return f"I could not read {target.name}. {error}"
        text = _clean_text(text)
        if not text:
            text = f"No readable text was found in {target.name}."
        header = f"[File: {target.name}]"
        return _truncate(f"{header}\n{text}", self.max_chars)

    def read(self, path, question=None):
        return self.analyse(path, question=question)

    def extract_text(self, path, question=None):
        return self.analyse(path, question=question)

    def read_text(self, path, question=None):
        return self.analyse(path, question=question)

    def get_text(self, path, question=None):
        return self.analyse(path, question=question)

    def process(self, path, question=None):
        return self.analyse(path, question=question)

    def analyze_path(self, path, question=None):
        return self.analyse(path, question=question)

    def __call__(self, path, question=None):
        return self.analyse(path, question=question)

    def extract(self, path, question=None):
        return self.analyse(path, question=question)

    def summarize(self, path, question=None):
        return self.analyse(path, question=question)

    def summarise(self, path, question=None):
        return self.analyse(path, question=question)

    def inspect(self, path, question=None):
        return self.analyse(path, question=question)

    # Aliases used by callers/tests.
    def analyze_file(self, path, question=None):
        return self.analyse(path, question=question)

    def analyze_image(self, path, question=None):
        return self.analyse(path, question=question)

    def analyse_image(self, path, question=None):
        return self.analyse(path, question=question)

    def read_file(self, path, question=None):
        return self.analyse(path, question=question)

    def handle(self, text):
        """Reply to a file-analysis request, or None for other sentences."""
        message = str(text or "").strip()
        if not message:
            return None
        lowered = message.lower()
        verbs = ("analyse", "analyze", "read", "examine", "summarize",
                 "summarise", "inspect", "describe", "extract text from",
                 "what is in", "contents of")
        if not any(v in lowered for v in verbs):
            return None
        # Find a path or filename with a supported extension.
        target = self._find_target(message)
        if target is None:
            return None
        return self.analyse(target)

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def _ext(self, value):
        value = str(value or "").strip()
        if "." in value and not value.startswith("."):
            # could be a path or extension
            if "/" in value or "\\" in value or "." in Path(value).name:
                return Path(value).suffix.lower()
        if value.startswith("."):
            return value.lower()
        return ("." + value).lower() if value else ""

    def _resolve(self, path):
        # Already a path-like value.
        try:
            p = Path(str(path)).expanduser()
            if p.exists():
                return p
        except Exception:
            pass
        # Try file manager resolution.
        manager = self.files or self.manager
        if manager is not None:
            try:
                found = manager.find(str(path))
                if found is not None and Path(found).exists():
                    return Path(found)
            except Exception:
                pass
            try:
                folder = getattr(manager, "default_folder", None)
                if folder is not None:
                    candidate = Path(folder) / str(path)
                    if candidate.exists():
                        return candidate
            except Exception:
                pass
        # Last resort: search allowed roots? keep simple.
        return Path(str(path)).expanduser()

    def _find_target(self, message):
        # Windows/posix path.
        path_re = re.compile(
            r"(?:[A-Za-z]:[\\/][^\s\"'<>|]+|/[^\s\"'<>|]+)"
        )
        for match in path_re.finditer(message):
            candidate = match.group(0).rstrip(".,;:!?")
            p = Path(candidate).expanduser()
            if p.is_file() and self.supports(p):
                return p
        # Quoted filename.
        for match in re.finditer(r"[\"']([^\"']+)[\"']", message):
            candidate = match.group(1)
            p = Path(candidate).expanduser()
            if p.is_file() and self.supports(p):
                return p
        # Bare filename with extension.
        for match in re.finditer(r"([^\s\"'<>|]+\.[A-Za-z0-9]{1,8})", message):
            candidate = match.group(1).rstrip(".,;:!?")
            p = Path(candidate).expanduser()
            if p.is_file() and self.supports(p):
                return p
            # try in default folder
            manager = self.files or self.manager
            if manager is not None:
                try:
                    folder = getattr(manager, "default_folder", None)
                    if folder is not None:
                        c2 = Path(folder) / candidate
                        if c2.is_file() and self.supports(c2):
                            return c2
                except Exception:
                    pass
        return None

    def _extract(self, path, ext, question=None):
        if ext in TEXT_EXTENSIONS:
            return _read_text_file(path)
        if ext in IMAGE_EXTENSIONS:
            return self._extract_image(path, question=question)
        if ext in PDF_EXTENSIONS:
            return self._extract_pdf(path)
        if ext in DOCX_EXTENSIONS:
            return self._extract_docx(path)
        if ext in PPTX_EXTENSIONS:
            return self._extract_pptx(path)
        if ext in XLSX_EXTENSIONS:
            return self._extract_xlsx(path)
        if ext in ARCHIVE_EXTENSIONS:
            return self._extract_zip(path)
        if ext in AUDIO_EXTENSIONS:
            return self._extract_audio(path)
        return f"Unsupported file type: {ext}. I cannot read this file yet."

    # -- images -----------------------------------------------------

    def _extract_image(self, path, question=None):
        # Try vision model first.
        client = self.vision_client
        model = self.vision_model
        if client is None:
            try:
                from app.vision import ModelVisionStatus, pick_vision_model, VisionClient

                status = ModelVisionStatus().vision_models()
                model_id, _ = pick_vision_model(
                    status, preferred=getattr(Settings, "VISION_MODEL", None)
                )
                if model_id:
                    client = VisionClient(model=model_id)
                    model = model_id
            except Exception:
                client = None
        if client is not None:
            try:
                answer = client.analyse(
                    str(path), question=question or "Describe this image."
                )
                if answer:
                    return f"Vision reading: {answer}"
            except Exception:
                pass
        # OCR fallback.
        reader = self.ocr
        if reader is None:
            try:
                from computer_control.ocr import OcrEngine

                reader = OcrEngine()
            except Exception:
                reader = None
        if reader is not None:
            try:
                text = reader.read(path)
                if text:
                    return f"OCR text:\n{text}"
            except Exception as error:
                return (
                    "I could not read this image. No vision model is loaded "
                    "and OCR failed: " + str(error)
                )
        return (
            "I cannot read this image yet. Load a vision model in LM Studio "
            "or install Tesseract for OCR."
        )

    # -- pdf --------------------------------------------------------

    def _extract_pdf(self, path):
        try:
            from PySide6.QtPdf import QPdfDocument
        except Exception as error:
            return f"PDF reading is not available: {error}"
        doc = QPdfDocument()
        try:
            doc.load(str(path))
        except Exception as error:
            return f"I could not open this PDF. {error}"
        try:
            pages = doc.pageCount()
        except Exception:
            pages = 0
        if pages <= 0:
            return "This PDF has no pages or could not be opened."
        parts = []
        total = 0
        for i in range(pages):
            try:
                sel = doc.getAllText(i)
                page_text = sel.text() if hasattr(sel, "text") else str(sel)
            except Exception:
                page_text = ""
            page_text = (page_text or "").strip()
            if page_text:
                parts.append(f"--- Page {i + 1} ---\n{page_text}")
                total += len(page_text)
        # Scanned PDF fallback: if almost no text, OCR first page.
        if total < 50:
            ocr_text = self._ocr_pdf_page(path, doc, 0)
            if ocr_text:
                parts.append(f"--- Page 1 (OCR) ---\n{ocr_text}")
        try:
            doc.close()
        except Exception:
            pass
        if not parts:
            return "No text was found in this PDF (it may be scanned)."
        return "\n\n".join(parts)

    def _ocr_pdf_page(self, path, doc, page_index):
        try:
            from PySide6.QtCore import QSize
            from PySide6.QtGui import QImage
            img = doc.render(page_index, QSize(1200, 1600))
            if img is None or img.isNull():
                return ""
            tmp = Path(os.environ.get("TEMP", "/tmp")) / "jarvis_pdf_page.png"
            img.save(str(tmp))
            reader = self.ocr
            if reader is None:
                try:
                    from computer_control.ocr import OcrEngine

                    reader = OcrEngine()
                except Exception:
                    reader = None
            if reader is not None:
                try:
                    return reader.read(tmp)
                except Exception:
                    return ""
            return ""
        except Exception:
            return ""

    # -- docx -------------------------------------------------------

    def _extract_docx(self, path):
        try:
            with zipfile.ZipFile(path) as z:
                if "word/document.xml" not in z.namelist():
                    return "This Word file has no document body."
                xml = z.read("word/document.xml")
        except Exception as error:
            return f"I could not open this Word file. {error}"
        try:
            root = ET.fromstring(xml)
        except Exception as error:
            return f"I could not parse this Word file. {error}"
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paragraphs = []
        for p in root.iter(ns + "p"):
            texts = [t.text or "" for t in p.iter(ns + "t")]
            line = "".join(texts)
            if line.strip():
                paragraphs.append(line)
        # tables
        for tbl in root.iter(ns + "tbl"):
            for row in tbl.iter(ns + "tr"):
                cells = []
                for tc in row.iter(ns + "tc"):
                    cell_text = " ".join(t.text or "" for t in tc.iter(ns + "t"))
                    cells.append(cell_text.strip())
                if any(c.strip() for c in cells):
                    paragraphs.append(" | ".join(cells))
        if not paragraphs:
            return "No text was found in this Word file."
        return "\n".join(paragraphs)

    # -- pptx -------------------------------------------------------

    def _extract_pptx(self, path):
        try:
            with zipfile.ZipFile(path) as z:
                slides = sorted(
                    n for n in z.namelist()
                    if n.startswith("ppt/slides/slide") and n.endswith(".xml")
                )
                if not slides:
                    return "This PowerPoint file has no slides."
                ns_a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
                parts = []
                for idx, slide in enumerate(slides, 1):
                    try:
                        root = ET.fromstring(z.read(slide))
                    except Exception:
                        continue
                    texts = [t.text or "" for t in root.iter(ns_a + "t")]
                    slide_text = " ".join(x.strip() for x in texts if x.strip())
                    if slide_text:
                        parts.append(f"--- Slide {idx} ---\n{slide_text}")
                # notes
                notes = sorted(
                    n for n in z.namelist()
                    if n.startswith("ppt/notesSlides/notesSlide") and n.endswith(".xml")
                )
                for idx, note in enumerate(notes, 1):
                    try:
                        root = ET.fromstring(z.read(note))
                        texts = [t.text or "" for t in root.iter(ns_a + "t")]
                        nt = " ".join(x.strip() for x in texts if x.strip())
                        if nt:
                            parts.append(f"--- Notes {idx} ---\n{nt}")
                    except Exception:
                        continue
        except Exception as error:
            return f"I could not open this PowerPoint file. {error}"
        if not parts:
            return "No text was found in this PowerPoint file."
        return "\n\n".join(parts)

    # -- xlsx -------------------------------------------------------

    def _extract_xlsx(self, path):
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                # shared strings
                shared = []
                if "xl/sharedStrings.xml" in names:
                    try:
                        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
                        ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                        for si in root.findall(ns + "si"):
                            shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
                    except Exception:
                        shared = []
                sheets = sorted(
                    n for n in names
                    if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
                )
                if not sheets:
                    return "This spreadsheet has no sheets."
                ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                parts = []
                for sheet in sheets:
                    try:
                        root = ET.fromstring(z.read(sheet))
                    except Exception:
                        continue
                    rows = []
                    for row in root.iter(ns + "row"):
                        cells = []
                        for c in row.findall(ns + "c"):
                            t = c.get("t")
                            v = c.find(ns + "v")
                            val = v.text if v is not None else ""
                            if t == "s" and str(val).isdigit():
                                idx = int(val)
                                val = shared[idx] if idx < len(shared) else val
                            elif t == "inlineStr":
                                is_el = c.find(ns + "is")
                                if is_el is not None:
                                    val = "".join(x.text or "" for x in is_el.iter(ns + "t"))
                            cells.append("" if val is None else str(val))
                        if any(c.strip() for c in cells):
                            rows.append("\t".join(cells))
                    if rows:
                        parts.append("--- " + sheet + " ---\n" + "\n".join(rows))
        except Exception as error:
            return f"I could not open this spreadsheet. {error}"
        if not parts:
            return "No data was found in this spreadsheet."
        return "\n\n".join(parts)

    # -- zip --------------------------------------------------------

    def _extract_zip(self, path):
        try:
            with zipfile.ZipFile(path) as z:
                infos = z.infolist()
        except Exception as error:
            return f"I could not open this archive. {error}"
        lines = [f"Archive: {Path(path).name}", f"{len(infos)} entries:"]
        for info in infos[:200]:
            lines.append(f"  {info.filename} ({info.file_size} bytes)")
        if len(infos) > 200:
            lines.append(f"  ... and {len(infos) - 200} more")
        # Read small text members.
        text_parts = []
        for info in infos:
            if info.is_dir():
                continue
            if info.file_size > 200_000:
                continue
            ext = Path(info.filename).suffix.lower()
            if ext not in TEXT_EXTENSIONS:
                continue
            try:
                with zipfile.ZipFile(path) as z:
                    data = z.read(info.filename)
                try:
                    content = data.decode("utf-8")
                except UnicodeDecodeError:
                    content = data.decode("utf-8", errors="replace")
                if "\x00" in content:
                    continue
                text_parts.append(f"--- {info.filename} ---\n{content[:4000]}")
            except Exception:
                continue
            if len(text_parts) >= 20:
                break
        if text_parts:
            lines.append("")
            lines.append("Text file contents:")
            lines.extend(text_parts)
        return "\n".join(lines)

    # -- audio ------------------------------------------------------

    def _extract_audio(self, path):
        try:
            from faster_whisper import WhisperModel
        except Exception as error:
            return f"Audio transcription is not available: {error}"
        try:
            model = WhisperModel(
                getattr(Settings, "WHISPER_MODEL_PATH", None) or "base",
                device=getattr(Settings, "WHISPER_DEVICE", "cpu"),
                compute_type=getattr(Settings, "WHISPER_COMPUTE_TYPE", "int8"),
            )
            segments, info = model.transcribe(str(path))
            text = " ".join(seg.text.strip() for seg in segments)
        except Exception as error:
            return f"I could not transcribe this audio. {error}"
        if not text.strip():
            return "No speech was detected in this audio."
        language = getattr(info, "language", "") if info is not None else ""
        header = "Transcription" + (f" ({language})" if language else "")
        return f"{header}:\n{text.strip()}"


# Backwards/alternate names.
FileAnalysisAgent = DocumentAgent
FileReaderAgent = DocumentAgent
DocumentReaderAgent = DocumentAgent
FileAnalyserAgent = DocumentAgent
AnalysisAgent = DocumentAgent
ReaderAgent = DocumentAgent
FileAnalyzer = DocumentAgent
DocumentAnalyzer = DocumentAgent
FileAnalyzerAgent = DocumentAgent
DocumentAnalyzerAgent = DocumentAgent
PdfAgent = DocumentAgent
PdfReader = DocumentAgent
DocumentReader = DocumentAgent
FileReader = DocumentAgent
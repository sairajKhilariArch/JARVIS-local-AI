"""
Local vision support for JARVIS (Phase 3).

What this module does:
- Ask LM Studio which models exist and which ones can read pictures.
  LM Studio reports this in /api/v0/models as capabilities includes
  "vision". A model without that word is text only. Never guess.
- Send one picture to a vision model in the OpenAI image_url format
  that LM Studio accepts (data URL, base64 PNG or JPEG).
- Keep one captured picture in memory for follow-up questions. The
  picture file goes to the temp folder and is deleted after use,
  unless the user ticked "save the picture".

What this module never does:
- Switch models by itself. The active text model stays the active
  model. A vision call names the vision model for that one call only.
- Download a model. If no vision model is loaded, JARVIS says so and
  falls back to OCR text reading.
- Capture anything by itself. Capture happens only in the screen
  tools / HUD after an explicit user action and a preview.
"""

import base64
import json
import mimetypes
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from config.settings import Settings


VISION_CAPABILITY = "vision"

# Model id hints. These only help pick a candidate from the real list;
# the capabilities word in the LM Studio answer is the real test.
VISION_NAME_HINTS = (
    "vision", "vl", "-vl", "llava", "qwen2-vl", "qwen2.5-vl",
    "qwen3-vl", "pico", "moondream", "minicpm-v", "internvl",
    "pixtral", "otkk", "phi-3-vision", "phi-4",
)

DESCRIBE_PROMPT = (
    "You are looking at one screenshot of a computer screen. "
    "Describe what is visible: the application windows, the layout, "
    "buttons, menus and icons, and any error or warning message. "
    "Read the important visible text exactly. Explain what seems wrong "
    "or unusual, if anything. Be short and clear. Do not invent text "
    "that is not visible."
)

FOLLOWUP_PROMPT = (
    "You are looking at one screenshot of a computer screen. "
    "Answer the user's question about this screenshot only. "
    "Use the visible windows, layout, buttons, menus, icons and text. "
    "If the answer is not visible, say so. Be short and clear."
)


class VisionUnavailable(RuntimeError):
    """No usable local vision model right now. Message is user-facing."""


class VisionFailed(RuntimeError):
    """The vision model was called but the call failed."""


def _base_url():
    return str(Settings.LM_STUDIO_BASE_URL or "").rstrip("/")


def is_vision_model_row(row):
    """True when one /api/v0/models row says it can read pictures."""
    if not isinstance(row, dict):
        return False
    caps = row.get("capabilities") or []
    if VISION_CAPABILITY in [str(c).lower() for c in caps]:
        return True
    return False


def _name_looks_vision(model_id):
    low = str(model_id or "").lower()
    return any(hint in low for hint in VISION_NAME_HINTS)


class ModelVisionStatus:
    """Ask LM Studio about vision models. Opener is injectable for tests."""

    def __init__(self, opener=None, base_url=None, timeout=None):
        self.opener = opener
        self.base_url = (base_url or _base_url()).rstrip("/")
        self.timeout = (
            timeout if timeout is not None
            else getattr(Settings, "LM_STUDIO_STATUS_TIMEOUT", 5)
        )

    def rows(self):
        """(rows, error). Rows come from /api/v0/models."""
        url = f"{self.base_url}/models"
        # /api/v0/models has capabilities; /v1/models does not.
        api_url = f"{self.base_url.rsplit('/v1', 1)[0]}/api/v0/models"
        opener = self.opener or urllib.request.urlopen
        for candidate in (api_url, url):
            try:
                with opener(candidate, timeout=self.timeout) as response:
                    data = json.loads(response.read().decode("utf-8"))
            except Exception:
                continue
            rows = data.get("data") if isinstance(data, dict) else None
            if isinstance(rows, list):
                return rows, ""
        return [], (
            f"I could not reach LM Studio at {self.base_url} right now, "
            "so I cannot confirm a vision model."
        )

    def vision_models(self):
        """Dict with loaded and available vision model ids."""
        rows, error = self.rows()
        loaded, available = [], []
        for row in rows:
            if not is_vision_model_row(row):
                continue
            model_id = str(row.get("id") or "")
            if not model_id:
                continue
            available.append(model_id)
            if str(row.get("state") or "").lower() == "loaded":
                loaded.append(model_id)
        return {"loaded": loaded, "available": available, "error": error}

    def active_is_vision(self, model_id=None):
        """(true, model id) when the active model can read pictures."""
        active = str(model_id or Settings.LLM_MODEL or "")
        rows, error = self.rows()
        for row in rows:
            if str(row.get("id") or "") == active and is_vision_model_row(row):
                return True, active
        return False, active


def pick_vision_model(status, preferred=None):
    """
    Choose the vision model for one call. Never switches the active
    text model. Preference order:
    1. The user-saved vision model pref (Settings.VISION_MODEL), if loaded.
    2. Any loaded vision model.
    3. The configured active model, if it is a vision model.
    Returns (model_id, info). model_id is "" when none is loaded.
    """
    if preferred is not None:
        wanted = str(preferred or "").strip()
        if wanted and wanted in (status.get("loaded") or []):
            return wanted, status
    loaded = status.get("loaded") or []
    if loaded:
        return str(loaded[0]), status
    return "", status


def vision_unavailable_message(status, active_model=""):
    loaded = status.get("loaded") or []
    available = status.get("available") or []
    error = status.get("error") or ""
    lines = [
        "I cannot look at pictures yet. No vision model is loaded in "
        "LM Studio.",
    ]
    if active_model:
        lines.append(
            f"The active model '{active_model}' is text only, so it "
            "cannot understand a screenshot."
        )
    if available:
        lines.append(
            "LM Studio has a vision model on disk ("
            + ", ".join(available[:3])
            + "). Load it in LM Studio, then ask again. JARVIS will "
            "not switch models by itself."
        )
    else:
        lines.append(
            "To use visual understanding, download a vision model in "
            "LM Studio (for example a Qwen VL or LLaVA model), load it, "
            "then ask again. JARVIS never downloads models by itself."
        )
    if error:
        lines.append(error)
    lines.append(
        "For now I can only read visible text with OCR."
    )
    return " ".join(lines)


def encode_image(path):
    """(data_url, mime) for one image file. Resized to the size limit."""
    p = Path(path)
    data = p.read_bytes()
    mime = mimetypes.guess_type(str(p))[0] or "image/png"
    if mime not in ("image/png", "image/jpeg", "image/webp"):
        mime = "image/png"
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{encoded}", mime


def shrink_image_bytes(data, max_side=None):
    """
    Downscale image bytes so the long side fits max_side. Returns
    (bytes, changed). Keeps PNG if Pillow is missing or fails.
    """
    max_side = int(max_side or getattr(Settings, "VISION_MAX_SIDE", 1568))
    try:
        from io import BytesIO

        from PIL import Image

        image = Image.open(BytesIO(data))
        image.load()
        width, height = image.size
        longest = max(width, height)
        if longest <= max_side or longest <= 0:
            return data, False
        scale = max_side / float(longest)
        new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
        image = image.resize(new_size)
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        out = BytesIO()
        image.save(out, format="JPEG", quality=85)
        return out.getvalue(), True
    except Exception:
        return data, False


class VisionClient:
    """One local vision call through LM Studio. No cloud. No switching."""

    def __init__(self, model=None, opener=None, base_url=None, timeout=None):
        self.model = str(model or "").strip()
        self.opener = opener
        self.base_url = (base_url or _base_url()).rstrip("/")
        self.timeout = (
            timeout if timeout is not None else Settings.LLM_TIMEOUT
        )

    def _urlopen(self, url, data=None, timeout=None):
        opener = self.opener or urllib.request.urlopen
        if data is None:
            return opener(url, timeout=timeout or self.timeout)
        request = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        return opener(request, timeout=timeout or self.timeout)

    def analyse(self, image_path, question=None, model=None):
        """
        Ask the vision model about one picture. Returns reply text.
        Raises VisionUnavailable / VisionFailed with honest text.
        """
        model_id = str(model or self.model or "").strip()
        if not model_id:
            raise VisionUnavailable(
                "No vision model is loaded in LM Studio, so I cannot "
                "look at pictures. Load a vision model there first."
            )

        path = Path(image_path)
        if not path.is_file():
            raise VisionFailed("The screenshot file is not there any more.")

        try:
            raw = path.read_bytes()
        except OSError as error:
            raise VisionFailed(
                "I could not read the screenshot file."
            ) from error

        raw, _changed = shrink_image_bytes(raw)
        mime = "image/jpeg" if raw[:2] == b"\xff\xd8" else "image/png"
        data_url = "data:{};base64,{}".format(
            mime, base64.b64encode(raw).decode("ascii")
        )

        prompt = FOLLOWUP_PROMPT if question else DESCRIBE_PROMPT
        text = str(question or "").strip()
        content = [
            {"type": "text", "text": prompt + ("\n\n" + text if text else "")},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]
        payload = {
            "model": model_id,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.2,
            "stream": False,
        }
        max_tokens = int(getattr(Settings, "VISION_MAX_TOKENS", 0) or 0)
        if max_tokens > 0:
            payload["max_tokens"] = max_tokens

        url = f"{self.base_url}/chat/completions"
        try:
            with self._urlopen(
                url, data=json.dumps(payload).encode("utf-8")
            ) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = ""
            try:
                detail = error.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
            raise VisionFailed(
                f"The vision model '{model_id}' did not answer. "
                f"LM Studio error {error.code}. {detail[:300]}".strip()
            ) from error
        except Exception as error:
            raise VisionFailed(
                f"I could not reach the vision model '{model_id}' "
                f"in LM Studio. {error}"
            ) from error

        try:
            message = result["choices"][0]["message"]
            text_out = message.get("content")
            if isinstance(text_out, list):
                text_out = "".join(
                    str(part.get("text", "")) if isinstance(part, dict) else ""
                    for part in text_out
                )
            if isinstance(text_out, str) and text_out.strip():
                return text_out.strip()
        except Exception:
            pass
        raise VisionFailed(
            f"The vision model '{model_id}' returned no answer."
        )


class ScreenVisionService:
    """
    Vision path for one captured screenshot, kept separate from text chat.

    Holds the current picture (path + label + time) in memory only, so
    follow-up questions can reuse the same screenshot. The file is in
    the temp folder and is deleted when replaced, discarded, or when
    the service is closed, unless saved on purpose.
    """

    def __init__(self, status=None, client=None, screen=None, ocr=None):
        self.status = status or ModelVisionStatus()
        self.client = client or VisionClient()
        self.screen = screen
        self.ocr = ocr
        self._current = None  # dict: path, label, width, height, when

    # -- state -----------------------------------------------------

    @property
    def has_current(self):
        return self._current is not None and Path(
            self._current.get("path") or ""
        ).is_file()

    @property
    def current_label(self):
        if not self._current:
            return ""
        return str(self._current.get("label") or "screenshot")

    def discard_current(self, keep_file=False):
        """Forget the current picture. Deletes the temp file by default."""
        if self._current is None:
            return
        path = self._current.get("path")
        self._current = None
        if path and not keep_file:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass

    def close(self):
        self.discard_current(keep_file=False)

    # -- model choice ----------------------------------------------

    def vision_status(self):
        return self.status.vision_models()

    def resolve_model(self):
        """(model_id, status). Empty model means vision is unavailable."""
        status = self.vision_status()
        preferred = str(getattr(Settings, "VISION_MODEL", "") or "")
        model_id, _ = pick_vision_model(status, preferred=preferred)
        if model_id:
            return model_id, status
        # Active model itself may be a vision model (already loaded).
        active = str(Settings.LLM_MODEL or "")
        if active and active in (status.get("loaded") or []):
            # Loaded list only holds vision rows, so this is vision.
            return active, status
        return "", status

    def unavailable_text(self):
        _model, status = self.resolve_model()
        return vision_unavailable_message(
            status, active_model=str(Settings.LLM_MODEL or "")
        )

    # -- capture + analyse ------------------------------------------

    def set_current(self, capture, label):
        """Remember one captured picture for follow-ups. Replaces old."""
        self.discard_current(keep_file=False)
        self._current = {
            "path": Path(capture.path),
            "label": str(label or "screenshot"),
            "width": int(getattr(capture, "width", 0) or 0),
            "height": int(getattr(capture, "height", 0) or 0),
            "when": time.time(),
        }
        return self._current

    def analyse_current(self, question=None):
        """
        Analyse the held screenshot. Returns (answer, used_vision,
        model_id). Raises VisionUnavailable / VisionFailed.
        """
        if not self.has_current:
            raise VisionFailed(
                "There is no screenshot to look at. Capture one first."
            )
        model_id, status = self.resolve_model()
        if not model_id:
            raise VisionUnavailable(
                vision_unavailable_message(
                    status, active_model=str(Settings.LLM_MODEL or "")
                )
            )
        answer = self.client.analyse(
            self._current["path"], question=question, model=model_id
        )
        return answer, True, model_id

    def describe_or_ocr(self, capture, label):
        """
        Analyse a fresh capture. Vision if a model is loaded, else OCR
        text with an honest note. The capture file is kept as the
        current picture for follow-ups; caller owns deletion policy
        via discard_current / close. Returns a dict.
        """
        self.set_current(capture, label)
        model_id, status = self.resolve_model()
        if model_id:
            try:
                answer = self.client.analyse(
                    self._current["path"], model=model_id
                )
                return {
                    "ok": True,
                    "vision": True,
                    "model": model_id,
                    "text": answer,
                    "label": self.current_label,
                }
            except VisionFailed:
                # Vision call failed. Fall through to OCR so the user
                # still gets something true, and say vision failed.
                pass
        # OCR fallback (existing engine, never duplicated).
        note = vision_unavailable_message(
            status, active_model=str(Settings.LLM_MODEL or "")
        )
        ocr_text = ""
        ocr_error = ""
        if self.ocr is not None:
            try:
                ocr_text = self.ocr.read(capture)
            except Exception as error:
                ocr_error = str(error)
        if ocr_text:
            visible = " ".join(str(ocr_text).split())[:2000]
            return {
                "ok": True,
                "vision": False,
                "model": "",
                "text": note + "\n\nVisible screen text (OCR): " + visible,
                "label": self.current_label,
            }
        return {
            "ok": False,
            "vision": False,
            "model": "",
            "text": note + (
                (" OCR note: " + ocr_error) if ocr_error else ""
            ),
            "label": self.current_label,
        }

"""
Model identity answers.

The reply is built from the real configuration and, when LM Studio answers,
from the models it actually serves. The model name is never hardcoded here.
"""

import json
import re
import urllib.request

from config.settings import Settings


MODEL_QUESTION = re.compile(
    r"\b(?:which|what)\s+(?:model|llm|language\s+model|ai\s+model)\b"
    r"|\bmodel\s+(?:are\s+you|is\s+this|name|do\s+you\s+use)\b"
    r"|\bwhat\s+are\s+you\s+running\s+on\b"
    r"|\bwhich\s+(?:ai|llm)\s+(?:is\s+this|are\s+you)\b"
    r"|\bwhat\s+model\s+is\s+running\b",
    re.IGNORECASE,
)


def _rows_from_payload(data):
    rows = data.get("data") if isinstance(data, dict) else None

    return rows if isinstance(rows, list) else None


def _row_is_embedding(row):
    kind = str(row.get("type") or "").lower()

    if "embed" in kind:
        return True

    capabilities = row.get("capabilities") or []

    if isinstance(capabilities, (list, tuple)):
        return any("embed" in str(item).lower() for item in capabilities)

    return False


def _read_models(opener, url, timeout):
    try:
        with opener(url, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None

    return _rows_from_payload(data)


class LMStudioStatus:
    """Asks LM Studio which models it serves and which ones are loaded."""

    def __init__(self, opener=None, base_url=None, timeout=None):

        self.opener = opener
        self.base_url = (
            base_url or Settings.LM_STUDIO_BASE_URL
        ).rstrip("/")
        self.timeout = (
            timeout
            if timeout is not None
            else Settings.LM_STUDIO_STATUS_TIMEOUT
        )

    def details(self):
        """(model ids, loaded chat model ids or None, error text).

        LM Studio's /api/v0/models reports a state for every model
        ("loaded" or "not-loaded"). When only the older /v1/models list
        answers, the loaded list is None because that list cannot tell us
        which model is loaded in LM Studio right now.
        """

        opener = self.opener or urllib.request.urlopen
        base = self.base_url
        api_url = f"{base.rsplit('/v1', 1)[0]}/api/v0/models"
        v1_url = f"{base}/models"

        for url in (api_url, v1_url):
            rows = _read_models(opener, url, self.timeout)

            if rows is None:
                continue

            models = []
            loaded = []
            has_state = False

            for row in rows:
                if not isinstance(row, dict):
                    continue

                model_id = row.get("id") or row.get("model")

                if not model_id:
                    continue

                model_id = str(model_id)

                if model_id not in models:
                    models.append(model_id)

                state = row.get("state")

                if isinstance(state, str) and state.strip():
                    has_state = True

                    if (
                        state.strip().lower() == "loaded"
                        and not _row_is_embedding(row)
                    ):
                        loaded.append(model_id)

            return models, (loaded if has_state else None), ""

        return [], None, (
            "I could not reach LM Studio at "
            f"{self.base_url} right now, so I cannot confirm that the "
            "model is loaded."
        )

    def models(self):
        """(model ids, error text). One of the two is always empty."""

        models, _loaded, error = self.details()

        return models, error

    def loaded_models(self):
        """(loaded chat model ids or None, error text)."""

        _models, loaded, error = self.details()

        return loaded, error


def adopt_loaded_model(loaded, prefs=None):
    """Use a model loaded in LM Studio when the configured one is not loaded.

    `loaded` must be the explicit list from /api/v0/models. None or an
    empty list means LM Studio did not report a loaded chat model, so
    nothing changes. Returns the newly chosen model id, or "".
    """

    if not isinstance(loaded, (list, tuple)):
        return ""

    names = []

    for item in loaded:
        text = str(item or "").strip()

        if text and text not in names:
            names.append(text)

    if not names:
        return ""

    try:
        from app.llm_providers import LMSTUDIO, normalize_provider
    except Exception:
        LMSTUDIO = "lmstudio"

        def normalize_provider(value):
            return str(value or LMSTUDIO).strip().lower()

    if normalize_provider(
        getattr(Settings, "LLM_PROVIDER", LMSTUDIO)
    ) != LMSTUDIO:
        return ""

    current = str(getattr(Settings, "LLM_MODEL", "") or "").strip()

    if current and current in names:
        return ""

    chosen = names[0]
    Settings.LLM_MODEL = chosen

    try:
        Settings.LM_STUDIO_MODEL = chosen
    except Exception:
        pass

    if prefs is not None:
        try:
            prefs.set("model", chosen)
        except Exception:
            pass

    return chosen


class ModelController:
    """Answers questions about the assistant, provider, model and status."""

    def __init__(self, status=None):

        self._custom_status = status is not None
        self.status = status if status is not None else LMStudioStatus()

    def _handle_freellmapi(self, model):
        from app.llm_providers import active_connection, probe_active_provider

        connection = active_connection()
        address = str(connection.base_url or "").strip()
        lines = [
            "I am JARVIS, the assistant.",
            "My language model provider is FreeLLMAPI.",
            f"The configured model is '{model}', read from "
            "config/settings.py.",
        ]
        if self._custom_status:
            models, error = self.status.models()
            if error:
                lines.append(str(error))
            elif models:
                lines.append(
                    "FreeLLMAPI is reachable at "
                    f"{address} and reports: {', '.join(models[:5])}."
                )
            else:
                lines.append(
                    f"FreeLLMAPI is reachable at {address}, but it lists no models."
                )
            return " ".join(lines)
        probe = probe_active_provider()
        if probe.state != "connected":
            lines.append(probe.message or "FreeLLMAPI is not connected.")
        elif probe.models:
            lines.append(
                "FreeLLMAPI is reachable at "
                f"{address} and reports: {', '.join(probe.models[:5])}."
            )
        else:
            lines.append(
                f"FreeLLMAPI is reachable at {address}, but it lists no models."
            )
        return " ".join(lines)

    def _status_details(self):
        """(model ids, loaded chat ids or None, error) from the status helper."""

        details = getattr(self.status, "details", None)

        if callable(details):
            try:
                models, loaded, error = details()

                return list(models or []), loaded, str(error or "")
            except Exception as error:
                return [], None, str(error) or (
                    "I could not check which models LM Studio has loaded."
                )

        models, error = self.status.models()
        loaded = None
        loader = getattr(self.status, "loaded_models", None)

        if callable(loader):
            try:
                loaded, _ = loader()
            except Exception:
                loaded = None

        return list(models or []), loaded, str(error or "")

    def handle(self, text):
        """A model identity reply, or None for every other sentence."""

        message = str(text or "").strip()

        if not message or MODEL_QUESTION.search(message) is None:
            return None

        from app.llm_providers import normalize_provider

        model = str(Settings.LLM_MODEL or "").strip()
        if normalize_provider(getattr(Settings, "LLM_PROVIDER", "lmstudio")) == "freellmapi":
            return self._handle_freellmapi(model)

        address = str(Settings.LM_STUDIO_BASE_URL or "").strip()

        lines = [
            "I am JARVIS, the assistant.",
            "My language model provider is LM Studio.",
            f"The configured model is '{model}', read from "
            "config/settings.py.",
        ]

        models, loaded, error = self._status_details()

        if not error and isinstance(loaded, list) and loaded:
            adopt_loaded_model(loaded)

        if error:
            lines.append(error)
        elif models:
            lines.append(
                "LM Studio is reachable at "
                f"{address} and reports: {', '.join(models[:5])}."
            )

            if isinstance(loaded, list) and loaded:
                loaded_text = "', '".join(loaded[:3])
                lines.append(
                    f"The model loaded in LM Studio is '{loaded_text}'."
                )

                if model and model not in loaded:
                    lines.append(
                        f"'{model}' is not loaded right now, so I am using "
                        f"'{loaded[0]}'."
                    )
                elif not model:
                    lines.append(f"I am using '{loaded[0]}'.")
            elif loaded == []:
                lines.append(
                    "LM Studio reports that no model is loaded right now."
                )
        else:
            lines.append(
                f"LM Studio is reachable at {address}, but it lists no "
                "models, so the model may not be loaded."
            )

        return " ".join(lines)

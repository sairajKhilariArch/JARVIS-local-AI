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


class LMStudioStatus:
    """Asks LM Studio which models it currently serves."""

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

    def models(self):
        """(model ids, error text). One of the two is always empty."""

        url = f"{self.base_url}/models"
        opener = self.opener or urllib.request.urlopen

        try:
            with opener(url, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except Exception:
            return [], (
                "I could not reach LM Studio at "
                f"{self.base_url} right now, so I cannot confirm that the "
                "model is loaded."
            )

        rows = data.get("data") if isinstance(data, dict) else None

        if not isinstance(rows, list):
            return [], "LM Studio answered, but not with a model list."

        models = [
            str(row.get("id"))
            for row in rows
            if isinstance(row, dict) and row.get("id")
        ]

        return models, ""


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

        models, error = self.status.models()

        if error:
            lines.append(error)
        elif models:
            lines.append(
                "LM Studio is reachable at "
                f"{address} and reports: {', '.join(models[:5])}."
            )
        else:
            lines.append(
                f"LM Studio is reachable at {address}, but it lists no "
                "models, so the model may not be loaded."
            )

        return " ".join(lines)

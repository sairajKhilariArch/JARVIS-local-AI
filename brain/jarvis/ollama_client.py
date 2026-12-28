"""Small Ollama JSON client. It never exits the process."""

import json

import httpx


class PlannerUnavailable(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, base_url, model, timeout_s=120, transport=None):
        self.base_url = str(base_url).rstrip("/")
        self.model = str(model)
        self.timeout_s = float(timeout_s)
        self._transport = transport

    def ask(self, messages):
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0},
        }

        try:
            with httpx.Client(
                timeout=self.timeout_s,
                transport=self._transport,
            ) as client:
                response = client.post(
                    self.base_url + "/api/chat",
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()
        except Exception as error:
            raise PlannerUnavailable(
                f"The planner is unavailable: {error}"
            ) from None

        message = data.get("message", {}) if isinstance(data, dict) else {}
        content = message.get("content", "")

        if not isinstance(content, str) or not content.strip():
            raise PlannerUnavailable(
                "The planner returned an empty answer."
            )

        try:
            parsed = json.loads(content)
        except ValueError:
            raise PlannerUnavailable(
                "The planner did not return JSON."
            ) from None

        if not isinstance(parsed, dict):
            raise PlannerUnavailable("The planner JSON is not an object.")

        return parsed

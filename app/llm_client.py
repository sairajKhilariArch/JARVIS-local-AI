import json
import urllib.request
import urllib.error

from app.llm_providers import active_connection, openai_chat_url
from config.settings import Settings


class LLMClient:

    def __init__(self):
        self.provider = "lmstudio"
        self.label = "LM Studio"
        self.base_url = ""
        self.model = ""
        self.timeout = Settings.LLM_TIMEOUT
        self.api_key = ""
        self._refresh_settings()

    def _refresh_settings(self):
        """Use the active provider's current URL, key, model and settings."""

        connection = active_connection()
        self.provider = connection.provider
        self.label = connection.label
        self.base_url = connection.base_url
        self.model = connection.model
        self.timeout = connection.timeout
        self.api_key = connection.api_key

    def _headers(self):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            # Bearer auth is scoped to this request and never logged.
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _safe_details(self, text):
        value = str(text or "")
        if self.api_key:
            value = value.replace(self.api_key, "[redacted]")
        return value

    def _url(self):
        if not self.base_url:
            raise RuntimeError(
                f"Cannot connect to {self.label}: the base URL is not configured."
            )
        try:
            return openai_chat_url(self.base_url)
        except ValueError as error:
            raise RuntimeError(
                f"Cannot connect to {self.label}: {error}"
            ) from error

    def _http_error(self, error, details):
        details = self._safe_details(details)
        if self.provider == "freellmapi":
            if error.code in (401, 403):
                return (
                    "FreeLLMAPI authentication failed (HTTP "
                    f"{error.code}). Add or replace the unified API key in "
                    "Settings > AI."
                )
            if error.code == 404:
                return (
                    "FreeLLMAPI model unavailable (HTTP 404): "
                    + (details or "the selected model was not found.")
                )
            return f"FreeLLMAPI HTTP Error {error.code}: {details}"
        return f"LM Studio HTTP Error {error.code}: {details}"

    def _connection_error(self, reason):
        safe_reason = self._safe_details(reason)
        if self.provider == "freellmapi":
            return (
                f"Cannot connect to FreeLLMAPI at {self.base_url}: {safe_reason}"
            )
        return f"Cannot connect to LM Studio: {safe_reason}"

    def _invalid_response(self, detail):
        if self.provider == "freellmapi":
            return f"Invalid response received from FreeLLMAPI: {detail}"
        return f"Invalid response received from LM Studio: {detail}"

    def chat(self, messages, temperature=None, tools=None, tool_choice="auto"):
        """The full reply message from the active provider.

        With `tools`, the OpenAI tool list is sent too. The model may answer
        with `tool_calls`; it never runs anything.
        """

        self._refresh_settings()
        url = self._url()

        if temperature is None:
            temperature = Settings.LLM_TEMPERATURE

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": float(temperature),
            "stream": False,
        }

        max_tokens = int(Settings.LLM_MAX_TOKENS or 0)

        if max_tokens > 0:
            payload["max_tokens"] = max_tokens

        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = tool_choice

        data = json.dumps(payload).encode("utf-8")

        request = urllib.request.Request(
            url,
            data=data,
            headers=self._headers(),
            method="POST",
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout,
            ) as response:

                result = json.loads(
                    response.read().decode("utf-8")
                )

                message = result["choices"][0]["message"]

                if not isinstance(message, dict):
                    raise ValueError("missing message")

                return message

        except urllib.error.HTTPError as error:
            error_details = error.read().decode(
                "utf-8",
                errors="replace",
            )
            raise RuntimeError(
                self._http_error(error, error_details)
            ) from error

        except urllib.error.URLError as error:
            raise RuntimeError(
                self._connection_error(error.reason)
            ) from error

        except (KeyError, IndexError, ValueError) as error:
            raise RuntimeError(
                self._invalid_response(error)
            ) from error

    def generate(self, messages, temperature=None):
        """The reply text only, as before."""

        message = self.chat(messages, temperature)
        content = message.get("content")

        if isinstance(content, str):
            return content

        if message.get("tool_calls"):
            return ""

        raise RuntimeError(
            self._invalid_response("no content")
        )

    def generate_stream(self, messages, temperature=None, on_chunk=None,
                        should_stop=None):
        """Stream one reply from the active provider, chunk by chunk.

        Sends stream=True to the same endpoint. Each text piece is passed to
        on_chunk(piece, full_text_so_far). Returns the full reply text. Raises
        RuntimeError with honest text on connection, timeout and bad-data
        problems, like chat().

        on_chunk runs on the calling (worker) thread. It must only queue work
        for the UI; it must never touch widgets. should_stop(), when given, is
        checked between chunks. When it returns True the read loop stops and
        StreamStopped is raised. This is the final chat answer path only. Tool
        selection and code generation keep using generate().
        """
        self._refresh_settings()
        url = self._url()
        if temperature is None:
            temperature = Settings.LLM_TEMPERATURE
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": float(temperature),
            "stream": True,
        }
        max_tokens = int(Settings.LLM_MAX_TOKENS or 0)
        if max_tokens > 0:
            payload["max_tokens"] = max_tokens
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            url, data=data,
            headers=self._headers(),
            method="POST",
        )
        full = ""
        saw_done = False
        try:
            with urllib.request.urlopen(
                request, timeout=self.timeout
            ) as response:
                ctype = str(response.headers.get("Content-Type") or "")
                if "text/event-stream" not in ctype:
                    # Server ignored stream=True. Read the full body and
                    # treat it as one answer, still through this path.
                    body = response.read().decode("utf-8", errors="replace")
                    result = json.loads(body)
                    message = result["choices"][0]["message"]
                    content = message.get("content") if isinstance(message, dict) else None
                    if not isinstance(content, str):
                        raise RuntimeError(
                            self._invalid_response("no content")
                        )
                    if on_chunk is not None and content:
                        on_chunk(content, content)
                    return content
                while True:
                    if should_stop is not None and should_stop():
                        raise StreamStopped()
                    raw_line = response.readline()
                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    if line == "data: [DONE]":
                        saw_done = True
                        break
                    if not line.startswith("data:"):
                        continue
                    payload_text = line[5:].strip()
                    if not payload_text:
                        continue
                    try:
                        chunk = json.loads(payload_text)
                    except ValueError:
                        # One bad event must not kill a good reply.
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    piece = delta.get("content")
                    if piece is None:
                        # Some servers put text in "text" on the choice.
                        piece = choices[0].get("text")
                    if not isinstance(piece, str) or not piece:
                        continue
                    full += piece
                    if on_chunk is not None:
                        on_chunk(piece, full)
        except StreamStopped:
            raise
        except urllib.error.HTTPError as error:
            details = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                self._http_error(error, details)
            ) from error
        except (TimeoutError, ) as error:
            raise RuntimeError(
                f"{self.label} timed out after {self.timeout} seconds: "
                f"{self._safe_details(error)}"
            ) from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, (TimeoutError,)):
                raise RuntimeError(
                    f"{self.label} timed out after {self.timeout} seconds: "
                    f"{self._safe_details(error.reason)}"
                ) from error
            raise RuntimeError(
                self._connection_error(error.reason)
            ) from error
        except (KeyError, IndexError) as error:
            raise RuntimeError(
                self._invalid_response(error)
            ) from error
        return full


class StreamStopped(RuntimeError):
    """Generation was stopped by the user mid-stream."""

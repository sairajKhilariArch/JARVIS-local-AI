
import json
import urllib.request
import urllib.error

from config.settings import Settings


class LLMClient:

    def __init__(self):
        self.base_url = Settings.LM_STUDIO_BASE_URL
        self.model = Settings.LLM_MODEL
        self.timeout = Settings.LLM_TIMEOUT

    def _refresh_settings(self):
        """Use the current model and request settings for each answer."""

        self.base_url = str(Settings.LM_STUDIO_BASE_URL or "").rstrip("/")
        self.model = str(Settings.LLM_MODEL or "")
        self.timeout = Settings.LLM_TIMEOUT

    def chat(self, messages, temperature=None, tools=None, tool_choice="auto"):
        """The full reply message from LM Studio.

        With `tools`, the OpenAI tool list is sent too. The model may answer
        with `tool_calls`; it never runs anything.
        """

        self._refresh_settings()

        url = f"{self.base_url}/chat/completions"

        if temperature is None:
            temperature = Settings.LLM_TEMPERATURE

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": float(temperature),
            "stream": False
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
            headers={
                "Content-Type": "application/json"
            },
            method="POST"
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout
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
                errors="replace"
            )

            raise RuntimeError(
                f"LM Studio HTTP Error {error.code}: {error_details}"
            ) from error

        except urllib.error.URLError as error:
            raise RuntimeError(
                f"Cannot connect to LM Studio: {error.reason}"
            ) from error

        except (KeyError, IndexError, ValueError) as error:
            raise RuntimeError(
                f"Invalid response received from LM Studio: {error}"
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
            "Invalid response received from LM Studio: no content"
        )

    def generate_stream(self, messages, temperature=None, on_chunk=None,
                        should_stop=None):
        """Stream one reply from local LM Studio, chunk by chunk.

        Sends stream=True to the same local endpoint. Each text piece
        is passed to on_chunk(piece, full_text_so_far). Returns the
        full reply text. Raises RuntimeError with honest text on
        connection, timeout and bad-data problems, like chat().

        on_chunk runs on the calling (worker) thread. It must only
        queue work for the UI; it must never touch widgets.
        should_stop(), when given, is checked between chunks. When it
        returns True the read loop stops and StreamStopped is raised.
        This is the final chat answer path only. Tool selection and
        code generation keep using generate().
        """
        self._refresh_settings()
        url = f"{self.base_url}/chat/completions"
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
            headers={"Content-Type": "application/json"},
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
                            "Invalid response received from LM Studio: no content"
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
                f"LM Studio HTTP Error {error.code}: {details}"
            ) from error
        except (TimeoutError, ) as error:
            raise RuntimeError(
                f"LM Studio timed out after {self.timeout} seconds: {error}"
            ) from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, (TimeoutError,)):
                raise RuntimeError(
                    f"LM Studio timed out after {self.timeout} seconds: {error.reason}"
                ) from error
            raise RuntimeError(
                f"Cannot connect to LM Studio: {error.reason}"
            ) from error
        except (KeyError, IndexError) as error:
            raise RuntimeError(
                f"Invalid response received from LM Studio: {error}"
            ) from error
        return full


class StreamStopped(RuntimeError):
    """Generation was stopped by the user mid-stream."""

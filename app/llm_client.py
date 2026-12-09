
import json
import urllib.request
import urllib.error

from config.settings import Settings


class LLMClient:

    def __init__(self):
        self.base_url = Settings.LM_STUDIO_BASE_URL
        self.model = Settings.LLM_MODEL
        self.timeout = Settings.LLM_TIMEOUT

    def chat(self, messages, temperature=0.7, tools=None, tool_choice="auto"):
        """The full reply message from LM Studio.

        With `tools`, the OpenAI tool list is sent too. The model may answer
        with `tool_calls`; it never runs anything.
        """

        url = f"{self.base_url}/chat/completions"

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": False
        }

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

    def generate(self, messages, temperature=0.7):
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

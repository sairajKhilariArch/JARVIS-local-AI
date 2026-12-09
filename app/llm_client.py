
import json
import urllib.request
import urllib.error

from config.settings import Settings


class LLMClient:

    def __init__(self):
        self.base_url = Settings.LM_STUDIO_BASE_URL
        self.model = Settings.LLM_MODEL
        self.timeout = Settings.LLM_TIMEOUT

    def generate(self, messages, temperature=0.7):

        url = f"{self.base_url}/chat/completions"

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": False
        }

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

                return result["choices"][0]["message"]["content"]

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

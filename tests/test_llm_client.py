"""Tests for the local LM Studio request settings."""

import json
import unittest
from unittest.mock import patch

from app.llm_client import LLMClient
from config.settings import Settings


class FakeResponse:
    def __init__(self, content="Hello."):
        self.body = json.dumps({
            "choices": [
                {"message": {"role": "assistant", "content": content}}
            ]
        }).encode("utf-8")

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class LLMClientTests(unittest.TestCase):
    def test_request_uses_live_model_and_answer_settings(self):
        captured = {}

        def opener(request, timeout=None):
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            captured["url"] = request.full_url
            captured["timeout"] = timeout
            return FakeResponse("Ready.")

        client = LLMClient()

        with patch(
            "app.llm_client.urllib.request.urlopen", opener
        ), patch.object(
            Settings, "LLM_MODEL", "saved-model"
        ), patch.object(
            Settings, "LLM_TEMPERATURE", 0.4
        ), patch.object(
            Settings, "LLM_MAX_TOKENS", 2048
        ):
            reply = client.chat([
                {"role": "user", "content": "Hello"}
            ])

        self.assertEqual(reply["content"], "Ready.")
        self.assertEqual(captured["payload"]["model"], "saved-model")
        self.assertEqual(captured["payload"]["temperature"], 0.4)
        self.assertEqual(captured["payload"]["max_tokens"], 2048)
        self.assertTrue(captured["url"].endswith("/chat/completions"))

    def test_zero_max_tokens_is_not_sent(self):
        captured = {}

        def opener(request, timeout=None):
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse()

        client = LLMClient()

        with patch(
            "app.llm_client.urllib.request.urlopen", opener
        ), patch.object(
            Settings, "LLM_MAX_TOKENS", 0
        ):
            client.chat([{"role": "user", "content": "Hello"}])

        self.assertNotIn("max_tokens", captured["payload"])

    def test_explicit_temperature_wins(self):
        captured = {}

        def opener(request, timeout=None):
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse()

        client = LLMClient()

        with patch(
            "app.llm_client.urllib.request.urlopen", opener
        ), patch.object(
            Settings, "LLM_TEMPERATURE", 0.8
        ):
            client.chat(
                [{"role": "user", "content": "Write code"}],
                temperature=0.2,
            )

        self.assertEqual(captured["payload"]["temperature"], 0.2)


if __name__ == "__main__":
    unittest.main()

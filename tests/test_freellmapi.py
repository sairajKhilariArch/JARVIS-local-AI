"""Tests for the FreeLLMAPI provider, secure storage and Settings UI.

These tests use a local fake HTTP server and the in-memory credential
backend. They never need a real FreeLLMAPI installation or a real API key.
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from app import llm_providers, secure_store
from app.llm_client import LLMClient
from app.llm_providers import (
    AUTH_FAILED,
    CONNECTED,
    DISCONNECTED,
    FREELLMAPI,
    LMSTUDIO,
    MODEL_UNAVAILABLE,
    SERVICE_UNAVAILABLE,
    active_connection,
    anthropic_messages_url,
    apply_preferences,
    default_candidates,
    desktop_config_info,
    discover_freellmapi,
    discovery_candidates,
    endpoint_url,
    freellmapi_key_status,
    get_freellmapi_api_key,
    normalize_base_url,
    openai_chat_url,
    openai_embeddings_url,
    openai_responses_url,
    probe_active_provider,
    resolve_freellmapi_base_url,
    save_freellmapi_api_key,
    save_selected_model,
    set_provider,
    test_active_provider_connection,
    test_freellmapi_connection,
)
from app.text_chat import friendly_error
from app.ui.prefs import Preferences
from config.settings import Settings

SECRET = "freellmapi-test-secret-key-123456"
OTHER_SECRET = "freellmapi-wrong-key-999999"


class FakeFreeLLMAPI:
    """Small OpenAI-compatible fake for FreeLLMAPI endpoints."""

    def __init__(self, api_key=SECRET, models=None):
        self.api_key = api_key
        self.models = list(models or ["auto", "model-a", "model-b"])
        self.requests = []
        self.supports_stream = True
        self.force_inference_status = 0
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def _record(self, body=None):
                with owner.lock:
                    owner.requests.append(
                        {
                            "method": self.command,
                            "path": self.path,
                            "headers": dict(self.headers.items()),
                            "body": body,
                        }
                    )

            def _send_json(self, status, payload):
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _authorized(self):
                return self.headers.get("Authorization") == f"Bearer {owner.api_key}"

            def do_GET(self):
                self._record()
                if not self._authorized():
                    self._send_json(
                        401,
                        {"error": {"message": "invalid unified api key"}},
                    )
                    return
                if self.path.split("?")[0] == "/v1/models":
                    self._send_json(
                        200,
                        {
                            "object": "list",
                            "data": [{"id": name} for name in owner.models],
                        },
                    )
                    return
                self._send_json(404, {"error": {"message": "not found"}})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except ValueError:
                    body = {}
                self._record(body)
                path = self.path.split("?")[0]
                if path in ("/v1/chat/completions", "/v1/responses", "/v1/embeddings"):
                    if not self._authorized():
                        self._send_json(
                            401,
                            {"error": {"message": "invalid unified api key"}},
                        )
                        return
                if path != "/v1/chat/completions":
                    self._send_json(404, {"error": {"message": "not found"}})
                    return
                if owner.force_inference_status:
                    self._send_json(
                        owner.force_inference_status,
                        {"error": {"message": "forced inference failure"}},
                    )
                    return
                model = body.get("model")
                if model not in owner.models and model != "auto":
                    self._send_json(
                        404,
                        {"error": {"message": f"model '{model}' not found"}},
                    )
                    return
                if body.get("tools"):
                    message = {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "read_file",
                                    "arguments": "{\"path\": \"README.md\"}",
                                },
                            }
                        ],
                    }
                    self._send_json(200, {"choices": [{"message": message}]})
                    return
                if body.get("stream") and owner.supports_stream:
                    chunks = [
                        {"choices": [{"delta": {"content": "Hel"}}]},
                        {"choices": [{"delta": {"content": "lo."}}]},
                    ]
                    parts = "".join(
                        "data: " + json.dumps(chunk) + "\n\n" for chunk in chunks
                    )
                    parts += "data: [DONE]\n\n"
                    data = parts.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self._send_json(
                    200,
                    {
                        "id": "chatcmpl-test",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "OK.",
                                },
                            }
                        ],
                    },
                )

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def closed_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class FreeLLMAPIBaseCase(unittest.TestCase):
    _SETTINGS_KEYS = (
        "LLM_PROVIDER",
        "LLM_MODEL",
        "LM_STUDIO_MODEL",
        "LM_STUDIO_BASE_URL",
        "FREELLMAPI_BASE_URL",
        "FREELLMAPI_MODEL",
        "FREELLMAPI_ACTIVE_BASE_URL",
        "FREELLMAPI_BASE_URL_SOURCE",
        "FREELLMAPI_STATUS_TIMEOUT",
        "FREELLMAPI_TEST_TIMEOUT",
        "LLM_TIMEOUT",
    )
    _ENV_KEYS = (
        "JARVIS_CREDENTIAL_BACKEND",
        "FREELLMAPI_API_KEY",
        "FREELLMAPI_BASE_URL",
        "FREELLMAPI_CONFIG_DIR",
    )

    def setUp(self):
        self._saved_settings = {
            key: getattr(Settings, key) for key in self._SETTINGS_KEYS
        }
        self._saved_env = {
            key: os.environ.get(key) for key in self._ENV_KEYS
        }
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_dir = Path(self.tmp.name) / "empty-config"
        os.environ["JARVIS_CREDENTIAL_BACKEND"] = "memory"
        os.environ["FREELLMAPI_CONFIG_DIR"] = str(self.config_dir)
        os.environ.pop("FREELLMAPI_API_KEY", None)
        os.environ.pop("FREELLMAPI_BASE_URL", None)
        secure_store.memory_store().clear()
        Settings.LLM_PROVIDER = "lmstudio"
        Settings.LLM_MODEL = "granite-4.2-8b"
        Settings.LM_STUDIO_MODEL = "granite-4.2-8b"
        Settings.LM_STUDIO_BASE_URL = "http://localhost:1234/v1"
        Settings.FREELLMAPI_BASE_URL = ""
        Settings.FREELLMAPI_MODEL = "auto"
        Settings.FREELLMAPI_ACTIVE_BASE_URL = ""
        Settings.FREELLMAPI_BASE_URL_SOURCE = ""
        Settings.FREELLMAPI_STATUS_TIMEOUT = 1
        Settings.FREELLMAPI_TEST_TIMEOUT = 5
        Settings.LLM_TIMEOUT = 5

    def tearDown(self):
        for key, value in self._saved_settings.items():
            setattr(Settings, key, value)
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        secure_store.memory_store().clear()

    def use_freellmapi(self, base_url, model="auto"):
        Settings.LLM_PROVIDER = FREELLMAPI
        Settings.FREELLMAPI_ACTIVE_BASE_URL = base_url
        Settings.FREELLMAPI_MODEL = model
        Settings.LLM_MODEL = model


class DiscoveryAndUrlTests(FreeLLMAPIBaseCase):
    def test_config_schema_and_discovery_priority(self):
        env_dir = Path(self.tmp.name) / "windows"
        appdata = env_dir / "Roaming"
        home = env_dir / "Home"
        config_dir = appdata / "FreeLLMAPI"
        config_dir.mkdir(parents=True)
        (config_dir / "config.json").write_text(
            json.dumps({"port": 31416, "lanAccess": False, "theme": "dark"}),
            encoding="utf-8",
        )
        env = {
            "APPDATA": str(appdata),
            "HOME": str(home),
            "USERPROFILE": str(home),
        }
        info = desktop_config_info(env, home)
        self.assertEqual(info["port"], 31416)
        candidates = discovery_candidates("", env, home)
        self.assertEqual(candidates[0].url, "http://127.0.0.1:31416/v1")
        self.assertEqual(candidates[0].source, "desktop_config")
        urls = [row.url for row in candidates]
        self.assertIn("http://127.0.0.1:31415/v1", urls)
        self.assertIn("http://127.0.0.1:3001/v1", urls)
        # Only documented defaults + config port; no arbitrary scan range.
        self.assertEqual(len(urls), 3)

        # Explicit base URL wins over the desktop config.
        explicit = discovery_candidates("http://127.0.0.1:4000/v1", env, home)
        self.assertEqual(len(explicit), 1)
        self.assertEqual(explicit[0].source, "configured")

    def test_store_package_mac_and_linux_config_locations(self):
        local = Path(self.tmp.name) / "Local"
        store_config = (
            local / "Packages" / "Publisher.FreeLLMAPI_abc123"
            / "LocalCache" / "Roaming" / "FreeLLMAPI"
        )
        store_config.mkdir(parents=True)
        (store_config / "config.json").write_text(
            json.dumps({"port": 31417}), encoding="utf-8"
        )
        env = {
            "LOCALAPPDATA": str(local),
            "HOME": str(Path(self.tmp.name) / "nohome"),
            "USERPROFILE": str(Path(self.tmp.name) / "nohome"),
        }
        info = desktop_config_info(env, Path(env["HOME"]))
        self.assertEqual(info["port"], 31417)

        home = Path(self.tmp.name) / "posix-home"
        mac = home / "Library" / "Application Support" / "FreeLLMAPI"
        mac.mkdir(parents=True)
        (mac / "config.json").write_text("{}", encoding="utf-8")
        # Existing config without port means the documented desktop default.
        self.assertEqual(
            desktop_config_info({"HOME": str(home)}, home)["port"], 31415
        )

        linux = home / ".config" / "FreeLLMAPI"
        linux.mkdir(parents=True)
        (linux / "config.json").write_text(
            json.dumps({"port": 31418}), encoding="utf-8"
        )
        # mac path is checked before Linux; remove it to test Linux alone.
        (mac / "config.json").unlink()
        self.assertEqual(
            desktop_config_info({"HOME": str(home)}, home)["port"], 31418
        )

    def test_corrupt_config_falls_back_to_documented_defaults(self):
        config_dir = Path(self.tmp.name) / "corrupt"
        config_dir.mkdir()
        (config_dir / "config.json").write_text("{not json", encoding="utf-8")
        env = {
            "FREELLMAPI_CONFIG_DIR": str(config_dir),
            "HOME": str(Path(self.tmp.name) / "home2"),
            "USERPROFILE": str(Path(self.tmp.name) / "home2"),
            "APPDATA": "",
            "LOCALAPPDATA": "",
        }
        self.assertIsNone(desktop_config_info(env, Path(env["HOME"])))
        urls = [row.url for row in discovery_candidates("", env, Path(env["HOME"]))]
        self.assertEqual(urls, [
            "http://127.0.0.1:31415/v1",
            "http://127.0.0.1:3001/v1",
        ])

    def test_linux_self_hosted_default_is_first(self):
        with patch.object(llm_providers.sys, "platform", "linux"):
            defaults = default_candidates({"HOME": "/home/test"})
        self.assertEqual(defaults[0][0], "http://127.0.0.1:3001/v1")

    def test_url_normalization_and_endpoints(self):
        for raw in (
            "http://127.0.0.1:31415",
            "http://127.0.0.1:31415/",
            "http://127.0.0.1:31415/v1",
            "http://127.0.0.1:31415/v1/",
            "http://127.0.0.1:31415/v1/v1",
        ):
            self.assertEqual(normalize_base_url(raw), "http://127.0.0.1:31415/v1")
        self.assertEqual(
            openai_chat_url("http://127.0.0.1:31415"),
            "http://127.0.0.1:31415/v1/chat/completions",
        )
        self.assertEqual(
            openai_responses_url("http://127.0.0.1:31415/v1"),
            "http://127.0.0.1:31415/v1/responses",
        )
        self.assertEqual(
            openai_embeddings_url("http://127.0.0.1:31415/v1"),
            "http://127.0.0.1:31415/v1/embeddings",
        )
        self.assertEqual(
            anthropic_messages_url("http://127.0.0.1:31415/v1"),
            "http://127.0.0.1:31415/v1/messages",
        )
        self.assertEqual(
            endpoint_url("https://gateway.example/v1/", "/chat/completions"),
            "https://gateway.example/v1/chat/completions",
        )
        for bad in (
            "ftp://127.0.0.1:31415",
            "not-a-url",
            "http://user:pass@127.0.0.1:31415/v1",
            "http://127.0.0.1:31415/v1?x=1",
        ):
            with self.assertRaises(ValueError):
                normalize_base_url(bad)


class SecureStoreTests(FreeLLMAPIBaseCase):
    def test_memory_store_save_load_delete_and_env_status(self):
        save_freellmapi_api_key(SECRET)
        self.assertEqual(get_freellmapi_api_key(), SECRET)
        status = freellmapi_key_status()
        self.assertTrue(status["configured"])
        self.assertEqual(status["source"], "credential_store")
        self.assertNotIn(SECRET, json.dumps(status))
        self.assertNotIn(SECRET, repr(active_connection()))

        llm_providers.delete_freellmapi_api_key()
        self.assertEqual(get_freellmapi_api_key(), "")
        self.assertFalse(freellmapi_key_status()["configured"])

        os.environ["FREELLMAPI_API_KEY"] = OTHER_SECRET
        self.assertEqual(get_freellmapi_api_key(), OTHER_SECRET)
        status = freellmapi_key_status()
        self.assertTrue(status["configured"])
        self.assertEqual(status["source"], "environment")
        self.assertNotIn(OTHER_SECRET, json.dumps(status))

    def test_empty_and_control_character_keys_are_rejected(self):
        with self.assertRaises(ValueError):
            save_freellmapi_api_key("   ")
        with self.assertRaises(ValueError):
            save_freellmapi_api_key("bad\nkey")


class ConnectionTests(FreeLLMAPIBaseCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeFreeLLMAPI()
        self.addCleanup(self.fake.close)
        save_freellmapi_api_key(SECRET)
        self.use_freellmapi(self.fake.base_url)

    def test_basic_probe_does_not_infer_and_full_test_does(self):
        probe = probe_active_provider()
        self.assertEqual(probe.state, CONNECTED)
        self.assertTrue(probe.reachable)
        self.assertTrue(probe.authenticated)
        self.assertEqual(probe.models, ["auto", "model-a", "model-b"])
        self.assertTrue(probe.model_available)
        self.assertFalse(probe.inference_ok)
        self.assertEqual(
            [(r["method"], r["path"]) for r in self.fake.requests],
            [("GET", "/v1/models")],
        )

        result = test_active_provider_connection()
        self.assertEqual(result.state, CONNECTED)
        self.assertTrue(result.inference_ok)
        posts = [r for r in self.fake.requests if r["method"] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["path"], "/v1/chat/completions")
        self.assertEqual(posts[0]["body"]["max_tokens"], 1)
        self.assertEqual(posts[0]["headers"].get("Authorization"), f"Bearer {SECRET}")

    def test_authentication_failure_is_clear_and_key_never_leaks(self):
        save_freellmapi_api_key(OTHER_SECRET)
        probe = probe_active_provider()
        self.assertEqual(probe.state, AUTH_FAILED)
        self.assertTrue(probe.reachable)
        self.assertFalse(probe.authenticated)
        self.assertIn("authentication failed", probe.message.lower())
        self.assertNotIn(OTHER_SECRET, probe.message)
        # Basic auth failure sends no inference and no model request succeeds.
        self.assertEqual(len(self.fake.requests), 1)

        full = test_active_provider_connection()
        self.assertEqual(full.state, AUTH_FAILED)
        self.assertFalse(full.inference_ok)
        self.assertNotIn(OTHER_SECRET, full.message)

        with self.assertRaises(RuntimeError) as caught:
            LLMClient().chat([{"role": "user", "content": "Hi"}])
        self.assertIn("authentication failed", str(caught.exception).lower())
        self.assertNotIn(OTHER_SECRET, str(caught.exception))
        self.assertIn("API key", friendly_error(caught.exception))
        self.assertNotIn(OTHER_SECRET, friendly_error(caught.exception))

    def test_missing_key_is_reported_as_authentication_failure(self):
        llm_providers.delete_freellmapi_api_key()
        probe = probe_active_provider()
        self.assertEqual(probe.state, AUTH_FAILED)
        self.assertIn("no api key", probe.message.lower())
        self.assertFalse(probe.api_key_configured)
        self.assertNotIn("Bearer", probe.message)

    def test_invalid_model_is_reported_before_inference(self):
        self.use_freellmapi(self.fake.base_url, model="missing-model")
        probe = probe_active_provider()
        self.assertEqual(probe.state, MODEL_UNAVAILABLE)
        self.assertFalse(probe.model_available)
        self.assertIn("missing-model", probe.message)
        self.assertEqual(len(self.fake.requests), 1)

        full = test_freellmapi_connection(self.fake.base_url, "missing-model")
        self.assertEqual(full.state, MODEL_UNAVAILABLE)
        self.assertFalse(full.inference_ok)
        self.assertEqual(len(self.fake.requests), 2)  # two GETs, no POST

        with self.assertRaises(RuntimeError) as caught:
            LLMClient().chat([{"role": "user", "content": "Hi"}])
        self.assertIn("model unavailable", str(caught.exception).lower())
        self.assertIn("not available", friendly_error(caught.exception))

    def test_model_rejected_during_inference_is_model_unavailable(self):
        self.fake.force_inference_status = 404
        full = test_freellmapi_connection(self.fake.base_url, "model-a")
        self.assertEqual(full.state, MODEL_UNAVAILABLE)
        self.assertFalse(full.inference_ok)
        self.assertEqual(
            [r["method"] for r in self.fake.requests], ["GET", "POST"]
        )

    def test_unavailable_server_does_not_use_inference(self):
        port = closed_port()
        url = f"http://127.0.0.1:{port}/v1"
        self.use_freellmapi(url)
        probe = probe_active_provider()
        self.assertEqual(probe.state, SERVICE_UNAVAILABLE)
        self.assertFalse(probe.reachable)
        self.assertIn("not reachable", probe.message.lower())
        self.assertIn("No other ports were scanned", probe.message)
        full = test_active_provider_connection()
        self.assertEqual(full.state, SERVICE_UNAVAILABLE)
        self.assertFalse(full.inference_ok)
        with self.assertRaises(RuntimeError) as caught:
            LLMClient().chat([{"role": "user", "content": "Hi"}])
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertIn("cannot reach FreeLLMAPI", friendly_error(caught.exception))

        # Discovery with a missing service also reports a useful status and
        # checks only the documented candidates.
        result = discover_freellmapi(explicit_url=url)
        self.assertEqual(result["state"], SERVICE_UNAVAILABLE)
        self.assertFalse(result["multiple"])
        self.assertEqual(len(result["candidates"]), 1)

    def test_chat_streaming_tools_and_history_payload(self):
        client = LLMClient()
        messages = [
            {"role": "user", "content": "Earlier question"},
            {"role": "assistant", "content": "Earlier answer"},
            {"role": "user", "content": "Hello"},
        ]
        reply = client.chat(messages)
        self.assertEqual(reply["content"], "OK.")
        post = [r for r in self.fake.requests if r["method"] == "POST"][-1]
        self.assertEqual(post["body"]["messages"], messages)
        self.assertEqual(post["body"]["model"], "auto")
        self.assertFalse(post["body"]["stream"])

        chunks = []
        text = client.generate_stream(
            [{"role": "user", "content": "Hi"}],
            on_chunk=lambda piece, full: chunks.append((piece, full)),
        )
        self.assertEqual(text, "Hello.")
        self.assertEqual(chunks, [("Hel", "Hel"), ("lo.", "Hello.")])

        tools = [
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a file",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]
        message = client.chat(
            [{"role": "user", "content": "Read README"}], tools=tools
        )
        self.assertEqual(message["tool_calls"][0]["function"]["name"], "read_file")
        tool_post = [r for r in self.fake.requests if r["method"] == "POST"][-1]
        self.assertEqual(tool_post["body"]["tools"], tools)
        self.assertEqual(client.generate([{"role": "user", "content": "Hi"}]), "OK.")

    def test_alternate_port_discovered_from_desktop_config(self):
        config_dir = Path(self.tmp.name) / "desktop-config"
        config_dir.mkdir()
        (config_dir / "config.json").write_text(
            json.dumps({"port": self.fake.port, "lanAccess": False}),
            encoding="utf-8",
        )
        os.environ["FREELLMAPI_CONFIG_DIR"] = str(config_dir)
        self.use_freellmapi("")
        Settings.FREELLMAPI_ACTIVE_BASE_URL = ""
        base, source = resolve_freellmapi_base_url()
        self.assertEqual(base, self.fake.base_url)
        self.assertEqual(source, "desktop_config")

        result = discover_freellmapi(explicit_url="")
        self.assertEqual(result["state"], CONNECTED)
        self.assertEqual(result["selected_url"], self.fake.base_url)
        self.assertFalse(result["multiple"])
        self.assertEqual(
            {row["source"] for row in result["candidates"]},
            {"desktop_config", "default"},
        )

        # LLM client uses the config port without any manual base URL.
        self.assertEqual(LLMClient().chat([{"role": "user", "content": "Hi"}])["content"], "OK.")

    def test_multiple_candidates_must_be_chosen_by_user(self):
        second = FakeFreeLLMAPI()
        self.addCleanup(second.close)
        original = llm_providers.discovery_candidates

        def two_candidates(*_args, **_kwargs):
            return [
                llm_providers.DiscoveryCandidate(
                    self.fake.base_url, "desktop_config", "127.0.0.1", self.fake.port
                ),
                llm_providers.DiscoveryCandidate(
                    second.base_url, "default", "127.0.0.1", second.port
                ),
            ]

        with patch.object(llm_providers, "discovery_candidates", two_candidates):
            result = discover_freellmapi(explicit_url="")
        self.assertTrue(result["multiple"])
        self.assertEqual(result["selected_url"], "")
        self.assertEqual(result["state"], DISCONNECTED)
        self.assertEqual(len(result["candidates"]), 2)
        self.assertIn("more than one", result["message"].lower())
        # Discovery only uses GET /models.
        self.assertTrue(all(r["method"] == "GET" for r in self.fake.requests))
        self.assertTrue(all(r["method"] == "GET" for r in second.requests))
        self.assertIs(original, llm_providers.discovery_candidates)

    def test_explicit_invalid_url_is_reported_without_probing(self):
        result = discover_freellmapi(explicit_url="http://bad host")
        self.assertEqual(result["state"], DISCONNECTED)
        self.assertEqual(result["candidates"], [])
        self.assertEqual(len(self.fake.requests), 0)


class PersistenceAndClientTests(FreeLLMAPIBaseCase):
    def test_preferences_persist_provider_and_independent_settings(self):
        prefs_path = Path(self.tmp.name) / "ui_preferences.json"
        prefs = Preferences(prefs_path)
        save_selected_model(prefs, LMSTUDIO, "lm-studio-model")
        save_selected_model(prefs, FREELLMAPI, "model-b")
        prefs.set("freellmapi_base_url", "http://127.0.0.1:31416/v1")
        set_provider(prefs, FREELLMAPI)
        save_freellmapi_api_key(SECRET)

        raw = prefs_path.read_text(encoding="utf-8")
        self.assertNotIn(SECRET, raw)
        reloaded = Preferences(prefs_path)
        self.assertEqual(reloaded.get("llm_provider"), FREELLMAPI)
        self.assertEqual(reloaded.get("freellmapi_model"), "model-b")
        self.assertEqual(reloaded.get("freellmapi_base_url"), "http://127.0.0.1:31416/v1")
        self.assertEqual(reloaded.get("model"), "lm-studio-model")

        connection = apply_preferences(reloaded)
        self.assertEqual(connection.provider, FREELLMAPI)
        self.assertEqual(connection.base_url, "http://127.0.0.1:31416/v1")
        self.assertEqual(connection.model, "model-b")
        self.assertEqual(connection.api_key, SECRET)
        self.assertEqual(Settings.LM_STUDIO_BASE_URL, "http://localhost:1234/v1")

        # Swapping back restores the LM Studio model and keeps FreeLLMAPI intact.
        connection = set_provider(reloaded, LMSTUDIO)
        self.assertEqual(connection.provider, LMSTUDIO)
        self.assertEqual(connection.base_url, "http://localhost:1234/v1")
        self.assertEqual(connection.model, "lm-studio-model")
        self.assertEqual(Settings.FREELLMAPI_MODEL, "model-b")
        self.assertEqual(reloaded.get("freellmapi_base_url"), "http://127.0.0.1:31416/v1")

        connection = set_provider(reloaded, FREELLMAPI)
        self.assertEqual(connection.model, "model-b")

    def test_lm_studio_default_provider_is_unchanged(self):
        prefs = Preferences(Path(self.tmp.name) / "prefs.json")
        connection = apply_preferences(prefs)
        self.assertEqual(connection.provider, LMSTUDIO)
        self.assertEqual(connection.base_url, "http://localhost:1234/v1")
        self.assertEqual(connection.api_key, "")
        self.assertEqual(connection.label, "LM Studio")


class SettingsUiTests(FreeLLMAPIBaseCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.qt_app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QMainWindow
        from app.ui import qt_theme

        self.window = QMainWindow()
        self.prefs = Preferences(Path(self.tmp.name) / "ui.json")
        self.window.prefs = self.prefs
        self.window.colors = qt_theme.palette("studio")
        self.window.fonts = qt_theme.fonts()
        window = self.window

        class FakeLLM:
            model = ""

        class FakeAssistant:
            llm = FakeLLM()

        class FakeService:
            assistant = FakeAssistant()

        self.window.service = FakeService()

        def apply_provider_selection(provider):
            set_provider(self.prefs, provider)
            window._model_combo_cache = None

        self.window._apply_provider_selection = apply_provider_selection
        self.window._closed = True  # keep unrelated window status work out
        self.window._model_combo_cache = None
        self.window._refresh_status = lambda: None

    def _dialog(self):
        from app.ui.qt_settings import QtSettingsDialog

        with patch.object(QtSettingsDialog, "refresh_models", lambda self: None), \
                patch.object(QtSettingsDialog, "_freellmapi_refresh_models", lambda self: None):
            dialog = QtSettingsDialog(self.window, page="ai")
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def test_freeellmapi_section_and_key_is_never_displayed(self):
        from PySide6.QtWidgets import QLineEdit

        save_freellmapi_api_key(SECRET)
        Settings.LLM_PROVIDER = FREELLMAPI
        Settings.FREELLMAPI_ACTIVE_BASE_URL = "http://127.0.0.1:31415/v1"
        dialog = self._dialog()

        self.assertEqual(dialog.provider_box.findData("lmstudio") >= 0, True)
        self.assertEqual(dialog.provider_box.findData("freellmapi") >= 0, True)
        for name in (
            "freellmapi_connection_status",
            "freellmapi_host_label",
            "freellmapi_port_label",
            "freellmapi_base_url_label",
            "freellmapi_selected_model_label",
            "freellmapi_key_status_label",
            "freellmapi_key_edit",
            "freellmapi_candidates_box",
            "test_connection_button",
            "freellmapi_refresh_button",
            "freellmapi_test_button",
            "disconnect_button",
            "refresh_button",
        ):
            self.assertTrue(hasattr(dialog, name), name)
        self.assertEqual(
            dialog.freellmapi_key_edit.echoMode(), QLineEdit.EchoMode.Password
        )
        self.assertNotIn(SECRET, dialog.freellmapi_key_status_label.text())
        self.assertNotIn(SECRET, dialog.freellmapi_key_edit.text())
        self.assertIn("Configured", dialog.freellmapi_key_status_label.text())

        # Saving a new key hides it immediately and never stores it in prefs.
        dialog.freellmapi_key_edit.setText(OTHER_SECRET)
        dialog._save_freellmapi_key()
        self.assertEqual(dialog.freellmapi_key_edit.text(), "")
        self.assertNotIn(OTHER_SECRET, dialog.freellmapi_key_status_label.text())
        self.assertNotIn(OTHER_SECRET, dialog.freellmapi_help_label.text())
        self.assertNotIn(
            OTHER_SECRET,
            Path(self.prefs.path).read_text(encoding="utf-8")
            if Path(self.prefs.path).exists()
            else "",
        )
        self.assertEqual(get_freellmapi_api_key(), OTHER_SECRET)

    def test_status_labels_model_list_and_candidates(self):
        Settings.LLM_PROVIDER = FREELLMAPI
        Settings.FREELLMAPI_MODEL = "model-a"
        Settings.FREELLMAPI_ACTIVE_BASE_URL = "http://127.0.0.1:31415/v1"
        dialog = self._dialog()
        dialog._apply_freellmapi_result(
            {
                "state": AUTH_FAILED,
                "message": "FreeLLMAPI authentication failed. Check the unified API key.",
                "models": [],
                "base_url": "http://127.0.0.1:31415/v1",
                "selected_model": "model-a",
            }
        )
        self.assertEqual(dialog.freellmapi_connection_status.text(), "Authentication failed")
        self.assertEqual(dialog.ai_status.text(), "Authentication failed. FreeLLMAPI authentication failed. Check the unified API key.")

        dialog._apply_freellmapi_result(
            {
                "state": SERVICE_UNAVAILABLE,
                "message": "FreeLLMAPI is not reachable at http://127.0.0.1:31415. Start FreeLLMAPI, then refresh the connection. No other ports were scanned.",
                "models": [],
                "base_url": "http://127.0.0.1:31415/v1",
                "host": "127.0.0.1",
                "port": 31415,
                "selected_model": "model-a",
            }
        )
        self.assertEqual(dialog.freellmapi_connection_status.text(), "Service unavailable")
        self.assertIn("Start FreeLLMAPI", dialog.freellmapi_help_label.text())
        self.assertEqual(dialog.freellmapi_host_label.text(), "127.0.0.1")
        self.assertEqual(dialog.freellmapi_port_label.text(), "31415")

        dialog._apply_freellmapi_result(
            {
                "state": CONNECTED,
                "message": "FreeLLMAPI is reachable and the API key was accepted.",
                "models": ["auto", "model-a", "model-b"],
                "base_url": "http://127.0.0.1:31415/v1",
                "selected_model": "model-a",
            }
        )
        self.assertEqual(dialog.ai_status.text(), "Connected. FreeLLMAPI is reachable and the API key was accepted.")
        items = [dialog.model_box.itemText(i) for i in range(dialog.model_box.count())]
        self.assertEqual(items, ["auto", "model-a", "model-b"])
        self.assertEqual(dialog.freellmapi_selected_model_label.text(), "model-a")

        dialog._apply_freellmapi_result(
            {
                "state": DISCONNECTED,
                "message": "More than one FreeLLMAPI service responded. Choose the service you want to use.",
                "multiple": True,
                "selected_url": "",
                "candidates": [
                    {
                        "url": "http://127.0.0.1:31415/v1",
                        "source": "desktop_config",
                        "state": CONNECTED,
                        "status_label": "Connected",
                    },
                    {
                        "url": "http://127.0.0.1:3001/v1",
                        "source": "default",
                        "state": CONNECTED,
                        "status_label": "Connected",
                    },
                ],
                "models": [],
                "selected_model": "auto",
            }
        )
        self.assertFalse(dialog.freellmapi_candidates_box.isHidden())
        self.assertEqual(dialog.freellmapi_candidates_box.count(), 2)
        self.assertEqual(dialog.freellmapi_connection_status.text(), "Disconnected")

        dialog.freellmapi_candidates_box.setCurrentIndex(1)
        dialog._use_selected_candidate()
        self.assertEqual(self.prefs.get("freellmapi_base_url"), "http://127.0.0.1:3001/v1")
        self.assertEqual(Settings.FREELLMAPI_ACTIVE_BASE_URL, "http://127.0.0.1:3001/v1")
        self.assertTrue(dialog.freellmapi_candidates_box.isHidden())

    def test_test_connection_stages_and_disconnect(self):
        Settings.LLM_PROVIDER = FREELLMAPI
        save_freellmapi_api_key(SECRET)
        dialog = self._dialog()
        dialog._apply_freellmapi_result(
            {
                "state": CONNECTED,
                "message": (
                    "Connected. The server is reachable, the API key was accepted, "
                    "the model list was read, and a minimal inference request succeeded."
                ),
                "inference_ok": True,
                "models": ["auto"],
                "base_url": "http://127.0.0.1:31415/v1",
                "selected_model": "auto",
            }
        )
        self.assertEqual(dialog.freellmapi_connection_status.text(), "Connected")
        self.assertIn("minimal inference request succeeded", dialog.ai_status.text())

        dialog._apply_freellmapi_result(
            {
                "state": MODEL_UNAVAILABLE,
                "message": "Model 'missing' is not available from FreeLLMAPI.",
                "models": ["auto"],
                "base_url": "http://127.0.0.1:31415/v1",
                "selected_model": "missing",
            }
        )
        self.assertEqual(dialog.freellmapi_connection_status.text(), "Model unavailable")
        self.assertIn("missing", dialog.freellmapi_help_label.text())

        # Disconnect removes the stored key and marks the service disconnected.
        dialog._disconnect_freellmapi()
        self.assertEqual(get_freellmapi_api_key(), "")
        self.assertEqual(dialog.freellmapi_connection_status.text(), "Disconnected")
        self.assertEqual(dialog.freellmapi_key_status_label.text(), "Not configured")
        self.assertIn("Disconnected", dialog.ai_status.text())

    def test_provider_switch_keeps_independent_models(self):
        self.prefs.set("model", "lm-model")
        self.prefs.set("freellmapi_model", "model-b")
        Settings.LLM_PROVIDER = LMSTUDIO
        Settings.LM_STUDIO_MODEL = "lm-model"
        Settings.LLM_MODEL = "lm-model"
        dialog = self._dialog()

        index = dialog.provider_box.findData(FREELLMAPI)
        dialog.provider_box.setCurrentIndex(index)
        self.assertEqual(Settings.LLM_PROVIDER, FREELLMAPI)
        self.assertEqual(Settings.LLM_MODEL, "model-b")
        self.assertEqual(self.prefs.get("llm_provider"), FREELLMAPI)
        self.assertEqual(self.prefs.get("model"), "lm-model")

        index = dialog.provider_box.findData(LMSTUDIO)
        dialog.provider_box.setCurrentIndex(index)
        self.assertEqual(Settings.LLM_PROVIDER, LMSTUDIO)
        self.assertEqual(Settings.LLM_MODEL, "lm-model")
        self.assertEqual(self.prefs.get("freellmapi_model"), "model-b")
        self.assertEqual(
            Settings.LM_STUDIO_BASE_URL, "http://localhost:1234/v1"
        )

    def test_manual_base_url_override_validation_and_save(self):
        dialog = self._dialog()
        dialog.freellmapi_url_edit.setText("http://127.0.0.1:31415")
        dialog._save_freellmapi_url()
        self.assertEqual(
            self.prefs.get("freellmapi_base_url"),
            "http://127.0.0.1:31415/v1",
        )
        self.assertEqual(dialog.freellmapi_host_label.text(), "127.0.0.1")
        self.assertEqual(dialog.freellmapi_port_label.text(), "31415")

        dialog.freellmapi_url_edit.setText("http://bad host")
        dialog._save_freellmapi_url()
        self.assertIn("base URL", dialog.freellmapi_help_label.text())
        self.assertEqual(
            self.prefs.get("freellmapi_base_url"),
            "http://127.0.0.1:31415/v1",
        )



class WindowIntegrationTests(FreeLLMAPIBaseCase):
    def _fake_window(self, prefs):
        from PySide6.QtWidgets import QComboBox, QLabel, QWidget
        from app.ui import qt_theme

        class Fake(QWidget):
            pass

        fake = Fake()
        fake.prefs = prefs
        fake.colors = qt_theme.palette("studio")
        fake._closed = True
        fake.busy = False
        fake._model_names = []
        fake._model_combo_provider = LMSTUDIO
        fake._model_combo_cache = None
        fake._populating_models = False
        fake.model_combo = QComboBox()
        fake.model_note = QLabel("")
        fake.status_labels = {key: QLabel("") for key in ("assistant", "ai", "microphone", "computer")}
        fake.detail_labels = {key: QLabel("") for key in ("model", "microphone")}
        fake.connection_summary = QLabel("")
        fake.status_model = QLabel("")
        fake.status_provider = QLabel("")
        fake.dots = {}

        from app.ui.qt_window import QtJarvisWindow

        def set_dots(key, color):
            fake.dots[key] = color

        fake._set_dots = set_dots
        fake._update_voice_controls = lambda: None
        fake._set_activity = lambda *_args: None
        fake._apply_freellmapi_status = (
            lambda probe: QtJarvisWindow._apply_freellmapi_status(fake, probe)
        )
        fake._sync_model_combo = (
            lambda *args, **kwargs: QtJarvisWindow._sync_model_combo(
                fake, *args, **kwargs
            )
        )
        return fake

    def test_startup_settings_persist_provider_across_restart(self):
        from app.ui.qt_window import QtJarvisWindow

        path = Path(self.tmp.name) / "restart.json"
        prefs = Preferences(path)
        prefs.set("model", "lm-studio-saved")
        prefs.set("freellmapi_model", "model-b")
        prefs.set("freellmapi_base_url", "http://127.0.0.1:31416/v1")
        prefs.set("llm_provider", FREELLMAPI)
        prefs.set("temperature", 0.3)
        prefs.set("max_tokens", 1024)
        save_freellmapi_api_key(SECRET)
        Settings.LLM_PROVIDER = LMSTUDIO
        Settings.LLM_MODEL = "granite-4.2-8b"
        Settings.LM_STUDIO_MODEL = "granite-4.2-8b"
        Settings.FREELLMAPI_ACTIVE_BASE_URL = ""

        reloaded = Preferences(path)
        fake = self._fake_window(reloaded)
        QtJarvisWindow._apply_startup_settings(fake)

        self.assertEqual(Settings.LLM_PROVIDER, FREELLMAPI)
        self.assertEqual(Settings.LLM_MODEL, "model-b")
        self.assertEqual(Settings.FREELLMAPI_MODEL, "model-b")
        self.assertEqual(Settings.LLM_TEMPERATURE, 0.3)
        self.assertEqual(Settings.LLM_MAX_TOKENS, 1024)
        connection = active_connection()
        self.assertEqual(connection.base_url, "http://127.0.0.1:31416/v1")
        self.assertEqual(connection.api_key, SECRET)
        # LM Studio settings survive a restart under FreeLLMAPI.
        self.assertEqual(reloaded.get("model"), "lm-studio-saved")
        self.assertEqual(Settings.LM_STUDIO_BASE_URL, "http://localhost:1234/v1")

    def test_main_window_status_labels_for_freellmapi_states(self):
        from app.ui.qt_window import QtJarvisWindow

        self.use_freellmapi("http://127.0.0.1:31415/v1", model="auto")
        prefs = Preferences(Path(self.tmp.name) / "status.json")
        fake = self._fake_window(prefs)
        cases = {
            CONNECTED: "Connected",
            AUTH_FAILED: "Authentication failed",
            SERVICE_UNAVAILABLE: "Service unavailable",
            MODEL_UNAVAILABLE: "Model unavailable",
            DISCONNECTED: "Disconnected",
            "connecting": "Connecting…",
        }
        for state, expected in cases.items():
            probe = {
                "provider": FREELLMAPI,
                "state": state,
                "message": f"state {state}",
                "models": ["auto", "model-a"] if state == CONNECTED else [],
                "selected_model": "auto",
            }
            QtJarvisWindow._apply_status(
                fake,
                {
                    "provider": FREELLMAPI,
                    "provider_probe": probe,
                    "models": probe["models"],
                    "lm_error": "",
                    "microphone": "Test mic",
                    "computer": False,
                },
            )
            self.assertEqual(fake.status_labels["ai"].text(), expected, state)

        QtJarvisWindow._apply_status(
            fake,
            {
                "provider": FREELLMAPI,
                "provider_probe": {
                    "provider": FREELLMAPI,
                    "state": CONNECTED,
                    "message": "connected",
                    "models": ["auto", "model-a"],
                    "selected_model": "model-a",
                },
                "models": ["auto", "model-a"],
                "lm_error": "",
                "microphone": "Test mic",
                "computer": False,
            },
        )
        QtJarvisWindow._sync_model_combo(fake, ["auto", "model-a"], FREELLMAPI, state=CONNECTED)
        texts = [fake.model_combo.itemText(i) for i in range(fake.model_combo.count())]
        self.assertEqual(texts, ["FreeLLMAPI · auto", "FreeLLMAPI · model-a"])
        self.assertIn("FreeLLMAPI", fake.status_provider.text())

    def test_window_combo_keeps_lm_studio_local_labels(self):
        from app.ui.qt_window import QtJarvisWindow

        Settings.LLM_PROVIDER = LMSTUDIO
        Settings.LLM_MODEL = "model-b"
        fake = self._fake_window(Preferences(Path(self.tmp.name) / "lm.json"))
        QtJarvisWindow._sync_model_combo(fake, ["model-a", "model-b"])
        texts = [fake.model_combo.itemText(i) for i in range(fake.model_combo.count())]
        self.assertEqual(texts, ["Local · model-a", "Local · model-b"])
        index = fake.model_combo.findData("model-a")
        fake.model_combo.setCurrentIndex(index)
        QtJarvisWindow._model_selected(fake, index)
        self.assertEqual(Settings.LLM_MODEL, "model-a")
        self.assertEqual(fake.prefs.get("model"), "model-a")
        self.assertEqual(fake.model_note.text(), "LM Studio · local only")


if __name__ == "__main__":
    unittest.main()

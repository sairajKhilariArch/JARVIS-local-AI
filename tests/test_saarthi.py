"""Phase 3.1 Saarthi Studio connection foundation tests.

Network calls are mocked except for one real loopback HTTPS test that uses
OpenSSL to create a throwaway test certificate. No live Saarthi Studio or
external network service is contacted.
"""

import json
import os
import queue
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import requests

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.saarthi import (
    CAPABILITIES_PATH,
    HEALTH_PATH,
    CapabilitiesInfo,
    ConnectionStatus,
    HealthInfo,
    SaarthiAuthenticationError,
    SaarthiClient,
    SaarthiConfig,
    SaarthiConfigError,
    SaarthiConfigurationError,
    SaarthiConnectionError,
    SaarthiConnectionWorker,
    SaarthiError,
    SaarthiForbiddenError,
    SaarthiHttpError,
    SaarthiInvalidResponseError,
    SaarthiRateLimitError,
    SaarthiServerError,
    SaarthiTLSError,
    SaarthiTimeoutError,
    redact_token,
)
from app.saarthi.store import RunMonitorStore
from app.ui.services import DesktopService
from app.ui.store import ConversationStore


TEST_TOKEN = "unit-test-host-token-not-a-real-secret"
HOST_ID = "11111111-1111-4111-8111-111111111111"


def health_payload(api_version="1", ok=True):
    return {
        "ok": ok,
        "product": "Sarthi Studio",
        "api_version": api_version,
        "host_id": HOST_ID,
    }


def capabilities_payload(agent_runs=True, api_version="1"):
    features = {
        "conversation_list": True,
        "conversation_create": True,
        "message_history": True,
        "non_streaming_chat": True,
        "model_list": True,
        "streaming": True,
        "projects": True,
        "skills": True,
        "workflows": True,
        "extensions": True,
        "memory": True,
        "attachments": False,
        "conversation_delete": False,
        "usage_diagnostics": False,
    }
    if agent_runs is not None:
        features["agent_runs"] = agent_runs
    return {
        "api_version": api_version,
        "model_policy": "desktop_configured",
        "features": features,
        "limits": {
            "request_body_bytes": 524288,
            "conversation_page_size": 100,
            "message_page_size": 100,
        },
    }


class FakeResponse:
    def __init__(
        self,
        status_code=200,
        payload=None,
        json_error=None,
        text="",
        headers=None,
    ):
        self.status_code = status_code
        self.payload = payload
        self.json_error = json_error
        self.text = text
        self.headers = headers if headers is not None else {}

    def json(self):
        if self.json_error is not None:
            raise self.json_error
        if self.payload is not None:
            return self.payload
        if self.text:
            return json.loads(self.text)
        raise ValueError("no JSON body")


class FakeSession:
    def __init__(self, responses=None, error=None):
        self.responses = list(responses or [])
        self.error = error
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        if not self.responses:
            raise AssertionError(f"unexpected HTTP request to {url}")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeWorkerClient:
    def __init__(self, result=None, delay=0.0, started=None, release=None):
        self.result = result or ConnectionStatus(
            reachable=True,
            authenticated=True,
            api_version="1",
            host_id=HOST_ID,
            product="Sarthi Studio",
            capabilities=CapabilitiesInfo(
                api_version="1",
                model_policy="desktop_configured",
                features={"agent_runs": True},
                limits={},
            ),
            development_tasks_available=True,
        )
        self.delay = delay
        self.started = started
        self.release = release
        self.calls = 0
        self.closed = False
        self.lock = threading.Lock()

    def check_connection(self):
        with self.lock:
            self.calls += 1
        if self.started is not None:
            self.started.set()
        if self.release is not None:
            self.release.wait(timeout=2.0)
        if self.delay:
            time.sleep(self.delay)
        return self.result

    def close(self):
        self.closed = True


class ConfigTests(unittest.TestCase):
    def enabled_env(self, **extra):
        env = {
            "SAARTHI_ENABLED": "true",
            "SAARTHI_HOST_API_URL": "https://127.0.0.1:8766",
            "SAARTHI_HOST_TOKEN": TEST_TOKEN,
            "SAARTHI_VERIFY_TLS": "true",
        }
        env.update(extra)
        return env

    def test_safe_defaults_disabled(self):
        config = SaarthiConfig.from_env({})
        self.assertFalse(config.enabled)
        self.assertEqual(config.base_url, "https://127.0.0.1:8766")
        self.assertTrue(config.verify_tls)
        self.assertIsNone(config.ca_cert_path)
        self.assertEqual(config.connection_timeout, 2.0)
        self.assertEqual(config.read_timeout, 10.0)
        self.assertEqual(config.timeout, (2.0, 10.0))
        self.assertEqual(config.poll_interval, 2.0)
        self.assertEqual(config.host_token, "")

    def test_disabled_integration_does_not_connect(self):
        config = SaarthiConfig.from_env({"SAARTHI_ENABLED": "false"})
        session = FakeSession(responses=[FakeResponse(payload=health_payload())])
        client = SaarthiClient(config, session=session)

        status = client.check_connection()
        self.assertFalse(status.reachable)
        self.assertEqual(status.error_category, "configuration")
        with self.assertRaises(SaarthiConfigurationError):
            client.health()
        with self.assertRaises(SaarthiConfigurationError):
            client.capabilities()
        self.assertFalse(client.is_reachable())
        self.assertEqual(session.calls, [])

        worker = SaarthiConnectionWorker(config, client=FakeWorkerClient())
        self.assertFalse(worker.start())
        self.assertFalse(worker.request_check())
        self.assertEqual(worker.client.calls, 0)
        self.assertTrue(worker.stop())

    def test_missing_or_malformed_token_is_rejected(self):
        with self.assertRaises(SaarthiConfigError):
            SaarthiConfig.from_env(self.enabled_env(SAARTHI_HOST_TOKEN=""))
        with self.assertRaises(SaarthiConfigError):
            SaarthiConfig.from_env(self.enabled_env(SAARTHI_HOST_TOKEN="   "))
        with self.assertRaises(SaarthiConfigError):
            SaarthiConfig.from_env(
                self.enabled_env(SAARTHI_HOST_TOKEN=" leading-space")
            )
        with self.assertRaises(SaarthiConfigError):
            SaarthiConfig.from_env(
                self.enabled_env(SAARTHI_HOST_TOKEN="line\nbreak")
            )
        with self.assertRaises(SaarthiConfigError):
            SaarthiConfig(enabled=True, host_token="")

    def test_invalid_urls_are_rejected(self):
        for url in (
            "",
            "not-a-url",
            "https://",
            "https://127.0.0.1:8766/api/host/v1",
            "https://127.0.0.1:8766?x=1",
            "https://127.0.0.1:8766#fragment",
            "https://user:pass@127.0.0.1:8766",
            "https://127.0.0.1:99999",
            "https://127.0.0.1:0",
        ):
            with self.subTest(url=url):
                with self.assertRaises(SaarthiConfigError):
                    SaarthiConfig.from_env(self.enabled_env(SAARTHI_HOST_API_URL=url))

    def test_http_urls_are_rejected(self):
        with self.assertRaises(SaarthiConfigError):
            SaarthiConfig.from_env(
                self.enabled_env(SAARTHI_HOST_API_URL="http://127.0.0.1:8766")
            )

    def test_non_loopback_urls_are_rejected(self):
        for url in (
            "https://example.com:8766",
            "https://192.168.1.10:8766",
            "https://10.0.0.5:8766",
            "https://0.0.0.0:8766",
            "https://[::]:8766",
            "https://[2001:db8::1]:8766",
            "https://localhost.example.test:8766",
        ):
            with self.subTest(url=url):
                with self.assertRaises(SaarthiConfigError):
                    SaarthiConfig.from_env(self.enabled_env(SAARTHI_HOST_API_URL=url))

    def test_loopback_urls_are_normalized(self):
        cases = {
            "https://127.0.0.1:8766/": "https://127.0.0.1:8766",
            "https://127.0.0.2:9000": "https://127.0.0.2:9000",
            "https://[::1]:8766": "https://[::1]:8766",
            "https://localhost:8766/": "https://localhost:8766",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                config = SaarthiConfig.from_env(
                    self.enabled_env(SAARTHI_HOST_API_URL=raw)
                )
                self.assertEqual(config.base_url, expected)

    def test_tls_verification_cannot_be_disabled(self):
        for value in ("false", "False", "0", "no", "off", ""):
            with self.subTest(value=value):
                with self.assertRaises(SaarthiConfigError):
                    SaarthiConfig.from_env(
                        self.enabled_env(SAARTHI_VERIFY_TLS=value)
                    )
        with self.assertRaises(SaarthiConfigError):
            SaarthiConfig(enabled=True, host_token=TEST_TOKEN, verify_tls=False)

    def test_valid_ca_configuration_is_accepted_and_used(self):
        with tempfile.TemporaryDirectory() as temp:
            ca_path = Path(temp) / "ca.pem"
            ca_path.write_text("test CA placeholder", encoding="utf-8")
            config = SaarthiConfig.from_env(
                self.enabled_env(SAARTHI_CA_CERT_PATH=str(ca_path))
            )
            self.assertEqual(config.ca_cert_path, ca_path)
            self.assertTrue(config.verify_tls)

            session = FakeSession(
                responses=[FakeResponse(payload=health_payload())]
            )
            client = SaarthiClient(config, session=session)
            client.health()
            _, kwargs = session.calls[0]
            self.assertEqual(kwargs["verify"], str(ca_path))
            self.assertIsNot(kwargs["verify"], False)

    def test_invalid_ca_configuration_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(SaarthiConfigError):
                SaarthiConfig.from_env(
                    self.enabled_env(
                        SAARTHI_CA_CERT_PATH=str(Path(temp) / "missing.pem")
                    )
                )
            with self.assertRaises(SaarthiConfigError):
                SaarthiConfig.from_env(
                    self.enabled_env(SAARTHI_CA_CERT_PATH=temp)
                )

    def test_poll_interval_is_clamped_and_timeouts_validated(self):
        low = SaarthiConfig.from_env(self.enabled_env(SAARTHI_POLL_INTERVAL="0.1"))
        high = SaarthiConfig.from_env(self.enabled_env(SAARTHI_POLL_INTERVAL="99"))
        middle = SaarthiConfig.from_env(self.enabled_env(SAARTHI_POLL_INTERVAL="3.5"))
        self.assertEqual(low.poll_interval, 1.0)
        self.assertEqual(high.poll_interval, 10.0)
        self.assertEqual(middle.poll_interval, 3.5)

        custom = SaarthiConfig.from_env(
            self.enabled_env(
                SAARTHI_CONNECT_TIMEOUT="1.5",
                SAARTHI_READ_TIMEOUT="7",
            )
        )
        self.assertEqual(custom.timeout, (1.5, 7.0))

        for name, value in (
            ("SAARTHI_CONNECT_TIMEOUT", "0"),
            ("SAARTHI_CONNECT_TIMEOUT", "-1"),
            ("SAARTHI_CONNECT_TIMEOUT", "nan"),
            ("SAARTHI_READ_TIMEOUT", "abc"),
            ("SAARTHI_POLL_INTERVAL", "not-a-number"),
        ):
            with self.subTest(name=name, value=value):
                with self.assertRaises(SaarthiConfigError):
                    SaarthiConfig.from_env(self.enabled_env(**{name: value}))

    def test_token_read_from_environment_and_hidden_in_repr(self):
        env = self.enabled_env()
        with patch.dict(os.environ, env, clear=True):
            config = SaarthiConfig.from_env()
        self.assertEqual(config.host_token, TEST_TOKEN)
        self.assertNotIn(TEST_TOKEN, repr(config))
        self.assertNotIn(TEST_TOKEN, str(config))


class ClientTests(unittest.TestCase):
    def make_client(self, responses=None, **kwargs):
        config = SaarthiConfig(
            enabled=True,
            base_url="https://127.0.0.1:8766",
            host_token=TEST_TOKEN,
            **kwargs,
        )
        session = FakeSession(responses=responses)
        return SaarthiClient(config, session=session), session

    def test_successful_authenticated_health_request(self):
        client, session = self.make_client(
            responses=[FakeResponse(payload=health_payload())]
        )
        health = client.health()
        self.assertIsInstance(health, HealthInfo)
        self.assertTrue(health.ok)
        self.assertEqual(health.api_version, "1")
        self.assertEqual(health.host_id, HOST_ID)
        self.assertEqual(health.product, "Sarthi Studio")
        self.assertEqual(len(session.calls), 1)
        url, kwargs = session.calls[0]
        self.assertEqual(url, "https://127.0.0.1:8766" + HEALTH_PATH)
        self.assertEqual(
            kwargs["headers"]["Authorization"], f"Bearer {TEST_TOKEN}"
        )
        self.assertEqual(kwargs["headers"]["Accept"], "application/json")
        self.assertEqual(kwargs["timeout"], (2.0, 10.0))
        self.assertIs(kwargs["verify"], True)
        self.assertIs(kwargs["allow_redirects"], False)

    def test_successful_capabilities_request(self):
        client, session = self.make_client(
            responses=[FakeResponse(payload=capabilities_payload(agent_runs=True))]
        )
        capabilities = client.get_capabilities()
        self.assertIsInstance(capabilities, CapabilitiesInfo)
        self.assertEqual(capabilities.api_version, "1")
        self.assertTrue(capabilities.features["agent_runs"])
        self.assertTrue(capabilities.development_tasks_available)
        self.assertEqual(capabilities.limits["request_body_bytes"], 524288)
        self.assertEqual(
            session.calls[0][0], "https://127.0.0.1:8766" + CAPABILITIES_PATH
        )

    def test_development_tasks_require_agent_runs_true(self):
        client, _ = self.make_client(
            responses=[FakeResponse(payload=capabilities_payload(agent_runs=None))]
        )
        self.assertFalse(client.development_tasks_available())
        client, _ = self.make_client(
            responses=[FakeResponse(payload=capabilities_payload(agent_runs=False))]
        )
        self.assertFalse(client.development_tasks_available())
        client, _ = self.make_client(
            responses=[
                FakeResponse(payload=health_payload()),
                FakeResponse(payload=capabilities_payload(agent_runs=False)),
            ]
        )
        status = client.check_connection()
        self.assertTrue(status.reachable)
        self.assertTrue(status.authenticated)
        self.assertEqual(status.api_version, "1")
        self.assertFalse(status.development_tasks_available)
        self.assertFalse(status.ready)
        self.assertIsNone(status.error_category)

    def test_check_connection_ready_requires_valid_health_and_capabilities(self):
        client, session = self.make_client(
            responses=[
                FakeResponse(payload=health_payload()),
                FakeResponse(payload=capabilities_payload(agent_runs=True)),
            ]
        )
        status = client.check_connection()
        self.assertTrue(status.reachable)
        self.assertTrue(status.authenticated)
        self.assertEqual(status.api_version, "1")
        self.assertEqual(status.host_id, HOST_ID)
        self.assertEqual(status.product, "Sarthi Studio")
        self.assertTrue(status.development_tasks_available)
        self.assertTrue(status.ready)
        self.assertIsNone(status.error_category)
        self.assertEqual(len(session.calls), 2)

    def test_check_connection_reports_unsupported_api_version(self):
        client, _ = self.make_client(
            responses=[
                FakeResponse(payload=health_payload(api_version="2")),
                FakeResponse(payload=capabilities_payload(api_version="2")),
            ]
        )
        status = client.check_connection()
        self.assertTrue(status.reachable)
        self.assertTrue(status.authenticated)
        self.assertEqual(status.api_version, "2")
        self.assertFalse(status.development_tasks_available)
        self.assertFalse(status.ready)
        self.assertEqual(status.error_category, "unsupported_version")

    def test_check_connection_reports_inconsistent_api_versions(self):
        client, _ = self.make_client(
            responses=[
                FakeResponse(payload=health_payload(api_version="1")),
                FakeResponse(payload=capabilities_payload(api_version="2")),
            ]
        )
        status = client.check_connection()
        self.assertTrue(status.reachable)
        self.assertTrue(status.authenticated)
        self.assertFalse(status.ready)
        self.assertEqual(status.error_category, "invalid_response")

    def test_invalid_token_401_standard_error_shape(self):
        request_id = "22222222-2222-4222-8222-222222222222"
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=401,
                    payload={
                        "error": {
                            "code": "unauthorized",
                            "message": "Authentication required.",
                            "request_id": request_id,
                        }
                    },
                ),
                FakeResponse(
                    status_code=401,
                    payload={
                        "error": {
                            "code": "unauthorized",
                            "message": "Authentication required.",
                            "request_id": request_id,
                        }
                    },
                ),
            ]
        )
        with self.assertRaises(SaarthiAuthenticationError) as raised:
            client.health()
        error = raised.exception
        self.assertEqual(error.category, "authentication")
        self.assertEqual(error.status, 401)
        self.assertEqual(error.code, "unauthorized")
        self.assertEqual(error.request_id, request_id)
        self.assertEqual(error.shape, "standard")
        self.assertNotIn(TEST_TOKEN, str(error))

        status = client.check_connection()
        self.assertTrue(status.reachable)
        self.assertFalse(status.authenticated)
        self.assertFalse(status.ready)
        self.assertEqual(status.error_category, "authentication")
        self.assertEqual(status.status_code, 401)

    def test_http_403_is_authentication_family_failure(self):
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=403,
                    payload={
                        "error": {
                            "code": "forbidden",
                            "message": "Access denied.",
                            "request_id": "33333333-3333-4333-8333-333333333333",
                        }
                    },
                )
            ]
        )
        with self.assertRaises(SaarthiForbiddenError) as raised:
            client.health()
        self.assertIsInstance(raised.exception, SaarthiAuthenticationError)
        self.assertEqual(raised.exception.status, 403)
        self.assertEqual(raised.exception.category, "forbidden")
        self.assertEqual(raised.exception.code, "forbidden")

    def test_http_429_compact_shape_and_retry_after(self):
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=429,
                    payload={
                        "error": {
                            "code": "rate_limited",
                            "message": "The desktop host is receiving too many requests. Retry later.",
                        }
                    },
                    headers={"Retry-After": "7"},
                )
            ]
        )
        with self.assertRaises(SaarthiRateLimitError) as raised:
            client.health()
        error = raised.exception
        self.assertEqual(error.category, "rate_limit")
        self.assertEqual(error.status, 429)
        self.assertEqual(error.code, "rate_limited")
        self.assertEqual(error.shape, "compact")
        self.assertEqual(error.retry_after, 7)
        self.assertIn("rate_limited", str(error))
        self.assertNotIn(TEST_TOKEN, str(error))

    def test_http_503_compact_shape_and_retry_after(self):
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=503,
                    payload={
                        "error": {
                            "code": "host_busy",
                            "message": "The desktop host is busy. Retry shortly.",
                        }
                    },
                    headers={"retry-after": "1"},
                ),
                FakeResponse(
                    status_code=503,
                    payload={
                        "error": {
                            "code": "host_busy",
                            "message": "The desktop host is busy. Retry shortly.",
                        }
                    },
                    headers={"retry-after": "1"},
                ),
            ]
        )
        with self.assertRaises(SaarthiServerError) as raised:
            client.health()
        error = raised.exception
        self.assertEqual(error.category, "server")
        self.assertEqual(error.status, 503)
        self.assertEqual(error.code, "host_busy")
        self.assertEqual(error.shape, "compact")
        self.assertEqual(error.retry_after, 1)
        status = client.check_connection()
        self.assertTrue(status.reachable)
        self.assertFalse(status.authenticated)
        self.assertEqual(status.error_category, "server")
        self.assertEqual(status.retry_after, 1)

    def test_http_503_standard_shape_without_retry_after(self):
        request_id = "44444444-4444-4444-8444-444444444444"
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=503,
                    payload={
                        "error": {
                            "code": "host_not_configured",
                            "message": "The desktop host's AI router is not configured.",
                            "request_id": request_id,
                        }
                    },
                )
            ]
        )
        with self.assertRaises(SaarthiServerError) as raised:
            client.health()
        error = raised.exception
        self.assertEqual(error.shape, "standard")
        self.assertEqual(error.code, "host_not_configured")
        self.assertEqual(error.request_id, request_id)
        self.assertIsNone(error.retry_after)

    def test_all_documented_error_response_shapes(self):
        # Shape 1: standard envelope with request_id.
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=400,
                    payload={
                        "error": {
                            "code": "invalid_request",
                            "message": "The request is malformed or contains invalid fields.",
                            "request_id": "55555555-5555-4555-8555-555555555555",
                        }
                    },
                )
            ]
        )
        with self.assertRaises(SaarthiHttpError) as raised:
            client.health()
        self.assertEqual(raised.exception.shape, "standard")
        self.assertEqual(raised.exception.code, "invalid_request")
        self.assertIsNotNone(raised.exception.request_id)

        # Shape 2: compact guard envelope without request_id.
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=503,
                    payload={
                        "error": {
                            "code": "host_busy",
                            "message": "The desktop host is busy. Retry shortly.",
                        }
                    },
                    headers={"Retry-After": "1"},
                )
            ]
        )
        with self.assertRaises(SaarthiServerError) as raised:
            client.health()
        self.assertEqual(raised.exception.shape, "compact")
        self.assertIsNone(raised.exception.request_id)

        # Shape 3: non-JSON body and empty body.
        secret_text = f"<html>gateway failure {TEST_TOKEN}</html>"
        client, _ = self.make_client(
            responses=[
                FakeResponse(status_code=502, text=secret_text),
                FakeResponse(status_code=502, text=""),
            ]
        )
        with self.assertRaises(SaarthiServerError) as raised:
            client.health()
        error = raised.exception
        self.assertEqual(error.shape, "non_json")
        self.assertIsNone(error.code)
        self.assertNotIn("gateway failure", str(error))
        self.assertNotIn(TEST_TOKEN, str(error))
        with self.assertRaises(SaarthiServerError) as raised:
            client.health()
        self.assertEqual(raised.exception.shape, "empty")

    def test_top_level_message_error_shape_is_sanitized(self):
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=502,
                    payload={
                        "code": "upstream_failure",
                        "message": f"bad gateway Bearer {TEST_TOKEN}",
                    },
                )
            ]
        )
        with self.assertRaises(SaarthiServerError) as raised:
            client.health()
        self.assertEqual(raised.exception.shape, "message")
        self.assertEqual(raised.exception.code, "upstream_failure")
        self.assertNotIn(TEST_TOKEN, str(raised.exception))

    def test_connection_refused(self):
        client, _ = self.make_client()
        client._session.error = requests.exceptions.ConnectionError("refused")
        with self.assertRaises(SaarthiConnectionError) as raised:
            client.health()
        self.assertEqual(raised.exception.category, "connection_refused")
        self.assertNotIn(TEST_TOKEN, str(raised.exception))
        status = client.check_connection()
        self.assertFalse(status.reachable)
        self.assertEqual(status.error_category, "connection_refused")

    def test_connection_timeout(self):
        for error in (
            requests.exceptions.ConnectTimeout("timed out"),
            requests.exceptions.ReadTimeout("timed out"),
        ):
            with self.subTest(error=type(error).__name__):
                client, _ = self.make_client()
                client._session.error = error
                with self.assertRaises(SaarthiTimeoutError) as raised:
                    client.health()
                self.assertEqual(raised.exception.category, "timeout")
                status = client.check_connection()
                self.assertFalse(status.reachable)
                self.assertEqual(status.error_category, "timeout")

    def test_tls_verification_failure(self):
        client, _ = self.make_client()
        client._session.error = requests.exceptions.SSLError(
            f"certificate verify failed Bearer {TEST_TOKEN}"
        )
        with self.assertRaises(SaarthiTLSError) as raised:
            client.health()
        self.assertEqual(raised.exception.category, "tls")
        self.assertNotIn(TEST_TOKEN, str(raised.exception))
        status = client.check_connection()
        self.assertFalse(status.reachable)
        self.assertEqual(status.error_category, "tls")

    def test_malformed_json_is_invalid_response(self):
        client, _ = self.make_client(
            responses=[FakeResponse(json_error=ValueError("bad json"))]
        )
        with self.assertRaises(SaarthiInvalidResponseError) as raised:
            client.health()
        self.assertEqual(raised.exception.category, "invalid_response")
        self.assertEqual(raised.exception.reason, "malformed_json")
        client, _ = self.make_client(
            responses=[FakeResponse(json_error=ValueError("bad json"))]
        )
        status = client.check_connection()
        self.assertTrue(status.reachable)
        self.assertFalse(status.authenticated)
        self.assertFalse(status.ready)
        self.assertEqual(status.error_category, "invalid_response")

    def test_invalid_api_response_payloads_are_rejected(self):
        health_cases = [
            [],
            {"ok": False, "api_version": "1", "host_id": HOST_ID},
            {"ok": True, "host_id": HOST_ID},
            {"ok": True, "api_version": "1"},
            {"ok": True, "api_version": "", "host_id": HOST_ID},
            {"ok": True, "api_version": "1", "host_id": 7},
            {"ok": True, "api_version": "1", "host_id": HOST_ID, "product": 3},
        ]
        for payload in health_cases:
            with self.subTest(payload=payload):
                client, _ = self.make_client(
                    responses=[FakeResponse(payload=payload)]
                )
                with self.assertRaises(SaarthiInvalidResponseError) as raised:
                    client.health()
                self.assertEqual(raised.exception.reason, "invalid_payload")

        capability_cases = [
            [],
            {"features": {"agent_runs": True}},
            {"api_version": "1", "features": []},
            {"api_version": "1", "features": {"agent_runs": "yes"}},
            {"api_version": "1", "features": {"agent_runs": True}, "limits": []},
            {"api_version": "1", "features": {"agent_runs": True}, "model_policy": 1},
        ]
        for payload in capability_cases:
            with self.subTest(payload=payload):
                client, _ = self.make_client(
                    responses=[FakeResponse(payload=payload)]
                )
                with self.assertRaises(SaarthiInvalidResponseError) as raised:
                    client.capabilities()
                self.assertEqual(raised.exception.reason, "invalid_payload")

    def test_token_redaction_in_errors_and_redactor(self):
        message = f"bad token {TEST_TOKEN} and Authorization: Bearer {TEST_TOKEN}"
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=401,
                    payload={
                        "error": {
                            "code": "unauthorized",
                            "message": message,
                            "request_id": "66666666-6666-4666-8666-666666666666",
                        }
                    },
                )
            ]
        )
        with self.assertRaises(SaarthiAuthenticationError) as raised:
            client.health()
        text = str(raised.exception)
        self.assertNotIn(TEST_TOKEN, text)
        self.assertIn("[redacted]", redact_token(message, TEST_TOKEN))
        self.assertNotIn(TEST_TOKEN, redact_token(message, TEST_TOKEN))

    def test_is_reachable_reports_network_or_auth_reachability(self):
        client, _ = self.make_client(
            responses=[FakeResponse(payload=health_payload())]
        )
        self.assertTrue(client.is_reachable())
        client, _ = self.make_client(
            responses=[
                FakeResponse(
                    status_code=401,
                    payload={
                        "error": {
                            "code": "unauthorized",
                            "message": "Authentication required.",
                            "request_id": "77777777-7777-4777-8777-777777777777",
                        }
                    },
                )
            ]
        )
        self.assertTrue(client.is_reachable())
        client, _ = self.make_client()
        client._session.error = requests.exceptions.ConnectionError("refused")
        self.assertFalse(client.is_reachable())


class WorkerTests(unittest.TestCase):
    def setUp(self):
        # Every worker gets its own run store. The default store path holds
        # real runtime records, and a leftover "watching" record would make
        # the worker auto-start a monitor in these tests.
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store_path = Path(self.temp.name) / "saarthi_runs.json"

    def fresh_store(self):
        return RunMonitorStore(path=self.store_path)

    def enabled_config(self, poll_interval=1.0):
        return SaarthiConfig(
            enabled=True,
            base_url="https://127.0.0.1:8766",
            host_token=TEST_TOKEN,
            poll_interval=poll_interval,
        )

    def test_start_is_non_blocking_and_event_is_emitted(self):
        client = FakeWorkerClient(delay=0.25)
        worker = SaarthiConnectionWorker(
            self.enabled_config(),
            events=queue.Queue(),
            client=client,
            run_store=self.fresh_store(),
        )
        started = time.monotonic()
        self.assertTrue(worker.start())
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.2)
        event = worker.events.get(timeout=2.0)
        self.assertEqual(event["type"], "saarthi_status")
        self.assertTrue(event["status"]["reachable"])
        self.assertTrue(event["status"]["authenticated"])
        self.assertTrue(event["status"]["ready"])
        self.assertNotIn(TEST_TOKEN, json.dumps(event, default=str))
        self.assertTrue(worker.stop())

    def test_duplicate_checks_and_duplicate_start_are_prevented(self):
        started = threading.Event()
        release = threading.Event()
        client = FakeWorkerClient(started=started, release=release)
        worker = SaarthiConnectionWorker(
            self.enabled_config(),
            events=queue.Queue(),
            client=client,
            run_store=self.fresh_store(),
        )
        self.assertTrue(worker.start())
        self.assertFalse(worker.start())
        self.assertTrue(started.wait(timeout=2.0))
        self.assertFalse(worker.request_check())
        self.assertEqual(client.calls, 1)
        release.set()
        worker.events.get(timeout=2.0)
        self.assertTrue(worker.stop())
        self.assertEqual(client.calls, 1)

    def test_shutdown_is_safe_and_does_not_emit_after_stop(self):
        release = threading.Event()
        started = threading.Event()
        client = FakeWorkerClient(started=started, release=release)
        worker = SaarthiConnectionWorker(
            self.enabled_config(),
            events=queue.Queue(),
            client=client,
            run_store=self.fresh_store(),
        )
        self.assertTrue(worker.start())
        self.assertTrue(started.wait(timeout=2.0))
        self.assertFalse(worker.stop(timeout=0.05))
        release.set()
        self.assertTrue(worker.stop(timeout=2.0))
        self.assertTrue(worker.stop(timeout=2.0))
        self.assertFalse(worker.start())
        self.assertFalse(worker.request_check())
        with self.assertRaises(queue.Empty):
            worker.events.get_nowait()

    def test_worker_redacts_token_from_unexpected_errors(self):
        class ExplodingClient:
            def check_connection(self):
                raise RuntimeError(f"boom Bearer {TEST_TOKEN}")

            def close(self):
                pass

        worker = SaarthiConnectionWorker(
            self.enabled_config(),
            events=queue.Queue(),
            client=ExplodingClient(),
            run_store=self.fresh_store(),
        )
        self.assertTrue(worker.start())
        event = worker.events.get(timeout=2.0)
        self.assertFalse(event["status"]["reachable"])
        self.assertNotIn(TEST_TOKEN, json.dumps(event, default=str))
        worker.stop()

    def test_qt_event_loop_stays_responsive_during_slow_check(self):
        try:
            from PySide6.QtCore import QEventLoop, QTimer
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PySide6 is not installed")

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        client = FakeWorkerClient(delay=0.4)
        worker = SaarthiConnectionWorker(
            self.enabled_config(poll_interval=1.0),
            events=queue.Queue(),
            client=client,
            run_store=self.fresh_store(),
        )
        fired = []
        self.assertTrue(worker.start())
        QTimer.singleShot(40, lambda: fired.append("timer"))
        loop = QEventLoop()
        QTimer.singleShot(140, loop.quit)
        loop.exec()
        self.assertEqual(fired, ["timer"])
        self.assertTrue(worker.running)
        self.assertGreaterEqual(client.calls, 1)
        worker.stop(timeout=2.0)

    def test_jarvis_remains_usable_when_saarthi_is_unavailable(self):
        class OfflineClient:
            def check_connection(self):
                return ConnectionStatus(
                    reachable=False,
                    authenticated=False,
                    error_category="connection_refused",
                    error_message="Could not connect to Saarthi host.",
                )

            def close(self):
                pass

        class FakeAssistant:
            def __init__(self):
                self.conversation = []
                self.calls = 0

            def reset(self):
                pass

            def ask(self, message):
                self.calls += 1
                return "JARVIS is still working."

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            events = queue.Queue()
            worker = SaarthiConnectionWorker(
                self.enabled_config(),
                events=events,
                client=OfflineClient(),
                run_store=self.fresh_store(),
            )
            store = ConversationStore(path=root / "conversations.json")
            assistant = FakeAssistant()
            service = DesktopService(
                assistant=assistant,
                store=store,
                events=events,
                saarthi=worker,
            )
            try:
                offline = events.get(timeout=2.0)
                self.assertEqual(offline["type"], "saarthi_status")
                self.assertFalse(offline["status"]["reachable"])
                self.assertEqual(
                    offline["status"]["error_category"], "connection_refused"
                )
                reply = service.send("hello")
                self.assertEqual(reply, "JARVIS is still working.")
                self.assertEqual(assistant.calls, 1)
            finally:
                service.close()
            self.assertFalse(worker.running)


class RealLoopbackHttpsTests(unittest.TestCase):
    def setUp(self):
        if shutil.which("openssl") is None:
            self.skipTest("openssl is not available to generate a test certificate")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cert = self.root / "server-cert.pem"
        self.key = self.root / "server-key.pem"
        self.wrong_cert = self.root / "wrong-ca.pem"
        self.wrong_key = self.root / "wrong-key.pem"
        self._generate_cert(self.cert, self.key)
        self._generate_cert(self.wrong_cert, self.wrong_key)

    def _generate_cert(self, cert, key):
        completed = subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-nodes",
                "-keyout",
                str(key),
                "-out",
                str(cert),
                "-days",
                "2",
                "-subj",
                "/CN=127.0.0.1",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if completed.returncode != 0:
            self.fail(f"openssl failed: {completed.stderr}")

    def test_real_https_health_and_capabilities_with_ca_and_tls_failure(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.headers.get("Authorization") != f"Bearer {TEST_TOKEN}":
                    body = json.dumps(
                        {
                            "error": {
                                "code": "unauthorized",
                                "message": "Authentication required.",
                                "request_id": "88888888-8888-4888-8888-888888888888",
                            }
                        }
                    ).encode("utf-8")
                    self.send_response(401)
                elif self.path == HEALTH_PATH:
                    body = json.dumps(health_payload()).encode("utf-8")
                    self.send_response(200)
                elif self.path == CAPABILITIES_PATH:
                    body = json.dumps(capabilities_payload(agent_runs=True)).encode(
                        "utf-8"
                    )
                    self.send_response(200)
                else:
                    body = b""
                    self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certfile=str(self.cert), keyfile=str(self.key))
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        good_config = SaarthiConfig(
            enabled=True,
            base_url=f"https://127.0.0.1:{port}",
            host_token=TEST_TOKEN,
            ca_cert_path=self.cert,
        )
        with SaarthiClient(good_config) as client:
            status = client.check_connection()
            self.assertTrue(status.reachable)
            self.assertTrue(status.authenticated)
            self.assertEqual(status.api_version, "1")
            self.assertEqual(status.host_id, HOST_ID)
            self.assertTrue(status.development_tasks_available)
            self.assertTrue(status.ready)

        wrong_ca_config = SaarthiConfig(
            enabled=True,
            base_url=f"https://127.0.0.1:{port}",
            host_token=TEST_TOKEN,
            ca_cert_path=self.wrong_cert,
        )
        with SaarthiClient(wrong_ca_config) as client:
            with self.assertRaises(SaarthiTLSError) as raised:
                client.health()
            self.assertEqual(raised.exception.category, "tls")
            self.assertNotIn(TEST_TOKEN, str(raised.exception))

        bad_token_config = SaarthiConfig(
            enabled=True,
            base_url=f"https://127.0.0.1:{port}",
            host_token="wrong-token",
            ca_cert_path=self.cert,
        )
        with SaarthiClient(bad_token_config) as client:
            with self.assertRaises(SaarthiAuthenticationError) as raised:
                client.health()
            self.assertEqual(raised.exception.status, 401)


if __name__ == "__main__":
    unittest.main()

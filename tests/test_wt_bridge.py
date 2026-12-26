"""Tests for the JARVIS-side WTJSE local bridge.

These tests use a fake model, fake Saarthi state and temporary loopback HTTP
servers. They never contact Saarthi Studio, a real model provider, or change
real JARVIS user data.
"""

import http.client
import json
import os
import queue
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.saarthi.ui_model import (
    DELEGATION_PERMISSIONS,
    SaarthiUiModel,
    connection_view,
    prepare_external_handoff,
)
from app.wt_bridge.config import BridgeConfig, BridgeConfigError
from app.wt_bridge.handoff import BridgeHandoffCoordinator
from app.wt_bridge.protocol import (
    MAX_BODY_BYTES,
    MAX_TASK_CHARS,
    BridgeRequestError,
    sanitize_reply,
    validate_chat_request,
    validate_handoff_request,
    validate_research_request,
)
from app.wt_bridge.server import (
    CHAT_PATH,
    HANDOFF_PATH,
    HEALTH_PATH,
    RESEARCH_PATH,
    BridgeServer,
)
from app.wt_bridge.service import BridgeError, BridgeService

PROJECT_ID = "22222222-2222-4222-8222-222222222222"
OTHER_PROJECT_ID = "33333333-3333-4333-8333-333333333333"
TOKEN = "wtjse-test-token-123"
NOW = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)
CLIENT = {"name": "WTJSE", "version": "0.4.0"}
CONTEXT = {
    "pageTitle": "Example page",
    "url": "https://example.com/docs?safe=1",
    "selectionText": "Selected text",
    "pageText": "Visible paragraph text.",
}


def project(project_id=PROJECT_ID, name="Alpha"):
    return {
        "id": project_id,
        "name": name,
        "folder": f"/work/{name.lower()}",
        "folder_path": f"/work/{name.lower()}",
    }


def connected_model(projects=None, active="", selected="", enabled=True, connected=True):
    model = SaarthiUiModel(enabled=enabled, host_url="https://127.0.0.1:8766")
    if connected:
        model.connection = {"key": "connected", "label": "Connected", "kind": "ok"}
    else:
        model.connection = connection_view(enabled, None)
    model.projects = [dict(item) for item in (projects if projects is not None else [project()])]
    model.active_project_id = active
    model.selected_project_id = selected
    return model


def chat_body(**overrides):
    body = {
        "protocolVersion": 1,
        "conversationId": "conv-test-0001",
        "message": "What does this page say?",
        "context": dict(CONTEXT),
        "client": dict(CLIENT),
    }
    body.update(overrides)
    return body


def research_body(**overrides):
    body = {
        "protocolVersion": 1,
        "conversationId": "res-test-0001",
        "topic": "Compare these pages.",
        "sources": [dict(CONTEXT), dict(CONTEXT, pageTitle="Second page", url="https://example.com/second")],
        "client": dict(CLIENT),
    }
    body.update(overrides)
    return body


def handoff_body(**overrides):
    body = {
        "protocolVersion": 1,
        "handoffId": "handoff-test-0001",
        "task": "Add a health check endpoint.",
        "client": dict(CLIENT),
    }
    body.update(overrides)
    return body


class FakeLLM:
    def __init__(self, reply="Mock answer.", error=None, model="test-model"):
        self.reply = reply
        self.error = error
        self.model = model
        self.calls = []

    def generate(self, messages):
        self.calls.append([dict(item) for item in messages])
        if self.error is not None:
            raise self.error
        return self.reply


class FakeLogger:
    def __init__(self):
        self.lines = []

    def info(self, message, *args):
        self.lines.append(str(message) % args if args else str(message))

    def warning(self, message, *args):
        self.lines.append(str(message) % args if args else str(message))


class FakeCoordinator:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def prepare(self, handoff_id, task):
        self.calls.append((handoff_id, task))
        return dict(self.result)


def http_json(url, *, method="GET", body=None, token=TOKEN, headers=None):
    data = None
    request_headers = {}
    if token is not None:
        request_headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            raw = response.read().decode("utf-8", errors="replace")
            headers_lower = {key.lower(): value for key, value in response.headers.items()}
            return response.status, headers_lower, json.loads(raw) if raw else None, raw
    except urllib.error.HTTPError as error:
        try:
            raw = error.read().decode("utf-8", errors="replace")
            headers_lower = {key.lower(): value for key, value in error.headers.items()}
        finally:
            error.close()
        payload = json.loads(raw) if raw else None
        return error.code, headers_lower, payload, raw


class BridgeConfigTests(unittest.TestCase):
    def test_bridge_config_is_opt_in_and_hides_token(self):
        default = BridgeConfig.from_env({})
        self.assertFalse(default.enabled)
        self.assertEqual(default.port, 8767)
        self.assertEqual(default.token, "")

        configured = BridgeConfig.from_env(
            {
                "WTJSE_BRIDGE_ENABLED": "true",
                "WTJSE_BRIDGE_PORT": "8877",
                "WTJSE_BRIDGE_TOKEN": TOKEN,
            }
        )
        self.assertTrue(configured.enabled)
        self.assertEqual(configured.port, 8877)
        self.assertEqual(configured.token, TOKEN)
        self.assertNotIn(TOKEN, repr(configured))
        self.assertNotIn(TOKEN, str(configured))

    def test_bridge_config_rejects_bad_values_without_echoing_token(self):
        with self.assertRaises(BridgeConfigError) as missing:
            BridgeConfig.from_env({"WTJSE_BRIDGE_ENABLED": "true"})
        self.assertIn("WTJSE_BRIDGE_TOKEN", str(missing.exception))

        bad_secret = "secret token with spaces"
        with self.assertRaises(BridgeConfigError) as bad_token:
            BridgeConfig(enabled=True, token=bad_secret)
        self.assertNotIn("secret token", str(bad_token.exception))

        with self.assertRaises(BridgeConfigError):
            BridgeConfig.from_env({"WTJSE_BRIDGE_ENABLED": "yes"})
        with self.assertRaises(BridgeConfigError):
            BridgeConfig.from_env({"WTJSE_BRIDGE_PORT": "99999"})
        with self.assertRaises(BridgeConfigError):
            BridgeConfig.from_env({"WTJSE_BRIDGE_PORT": "abc"})
        with self.assertRaises(BridgeConfigError):
            BridgeConfig(enabled="true", token=TOKEN)  # type: ignore[arg-type]


class ValidationTests(unittest.TestCase):
    def test_chat_validation_is_strict(self):
        checked = validate_chat_request(chat_body(message="  Line one\r\nLine two\u0000  "))
        self.assertEqual(checked["message"], "Line one\nLine two")
        self.assertEqual(checked["context"]["pageText"], "Visible paragraph text.")

        for changes in (
            {"protocolVersion": 2},
            {"conversationId": "bad id"},
            {"conversationId": "short"},
            {"message": "   "},
            {"message": "x" * 4001},
            {"projectId": "p1"},
            {"permissions": {}},
            {"context": dict(CONTEXT, url="javascript:alert(1)")},
            {"context": dict(CONTEXT, url="https://user:pass@example.com/")},
            {"context": dict(CONTEXT, url="https://example.com/page#fragment")},
            {"context": dict(CONTEXT, pageText="x" * 8001)},
            {"context": dict(CONTEXT, selectionText="x" * 2001)},
            {"context": dict(CONTEXT, extra="field")},
            {"client": {"name": "other", "version": "1.0"}},
            {"client": {"name": "WTJSE", "version": "bad version"}},
            {"client": {"name": "WTJSE", "version": "1.0", "extra": True}},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(BridgeRequestError):
                    validate_chat_request(chat_body(**changes))
        with self.assertRaises(BridgeRequestError):
            validate_chat_request(chat_body(context=None, extra=True))

    def test_research_validation_is_strict(self):
        checked = validate_research_request(research_body(topic="  Topic  "))
        self.assertEqual(checked["topic"], "Topic")
        self.assertEqual(len(checked["sources"]), 2)
        for changes in (
            {"topic": "   "},
            {"topic": "x" * 2001},
            {"sources": []},
            {"sources": [dict(CONTEXT)] * 4},
            {"sources": "not a list"},
            {"sources": [dict(CONTEXT, url="file:///secret")]},
            {"permissions": {}},
            {"client": {"name": "WTJSE", "version": ""}},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(BridgeRequestError):
                    validate_research_request(research_body(**changes))

    def test_handoff_validation_is_strict(self):
        checked = validate_handoff_request(
            handoff_body(task="  Add a test.\r\nKeep lines.\u0001  ")
        )
        self.assertEqual(checked["task"], "Add a test.\nKeep lines.")
        self.assertEqual(validate_handoff_request(handoff_body(task="x" * MAX_TASK_CHARS))["task"], "x" * MAX_TASK_CHARS)
        for changes in (
            {"protocolVersion": 2},
            {"handoffId": "bad id"},
            {"handoffId": "short"},
            {"task": "   "},
            {"task": "x" * (MAX_TASK_CHARS + 1)},
            {"projectId": PROJECT_ID},
            {"permissions": {"allowWrites": True}},
            {"context": CONTEXT},
            {"client": {"name": "WTJSE", "version": "1" * 33}},
            {"client": {"name": "NotWTJSE", "version": "0.4.0"}},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(BridgeRequestError):
                    validate_handoff_request(handoff_body(**changes))

    def test_reply_sanitization_is_bounded_plain_text(self):
        self.assertEqual(sanitize_reply("  Answer\u0000 here\r\nnext  "), "Answer  here\nnext")
        self.assertEqual(len(sanitize_reply("x" * 20000)), 16000)


class ExternalHandoffTests(unittest.TestCase):
    def test_disabled_or_unavailable_saarthi_never_prepares(self):
        disabled = prepare_external_handoff("Add tests", connected_model(enabled=False, connected=False))
        self.assertFalse(disabled["accepted"])
        self.assertIn("disabled", disabled["reply"])
        self.assertEqual(disabled["permissions"], DELEGATION_PERMISSIONS)

        disconnected = prepare_external_handoff("Add tests", connected_model(connected=False))
        self.assertFalse(disconnected["accepted"])
        self.assertIn("not connected", disconnected["reply"])

        no_worker = prepare_external_handoff("Add tests", connected_model(), worker_available=False)
        self.assertFalse(no_worker["accepted"])
        self.assertIn("not connected", no_worker["reply"])

        empty = prepare_external_handoff("   ", connected_model())
        self.assertFalse(empty["accepted"])
        too_long = prepare_external_handoff("x" * (MAX_TASK_CHARS + 1), connected_model())
        self.assertFalse(too_long["accepted"])

    def test_project_choice_and_ambiguity_never_submit(self):
        no_projects = prepare_external_handoff("Add tests", connected_model(projects=[]))
        self.assertFalse(no_projects["accepted"])
        self.assertIn("No Saarthi projects", no_projects["reply"])

        model = connected_model(
            projects=[project(PROJECT_ID, "Alpha"), project(OTHER_PROJECT_ID, "Beta")],
            active=PROJECT_ID,
        )
        ambiguous = prepare_external_handoff("Add a page to Alpha and Beta", model)
        self.assertFalse(ambiguous["accepted"])
        self.assertIn("more than one", ambiguous["reply"])
        self.assertEqual(model.draft_task, "")

        unselected = connected_model(
            projects=[project(PROJECT_ID, "Alpha"), project(OTHER_PROJECT_ID, "Beta")],
            active="",
            selected="",
        )
        needs_project = prepare_external_handoff("Add tests", unselected)
        self.assertFalse(needs_project["accepted"])
        self.assertIn("no Saarthi project is selected", needs_project["reply"])
        self.assertEqual(unselected.draft_task, "")

    def test_ready_handoff_sets_draft_and_fixed_false_permissions(self):
        model = connected_model(
            projects=[project(PROJECT_ID, "Alpha"), project(OTHER_PROJECT_ID, "Beta")],
            active=PROJECT_ID,
            selected=PROJECT_ID,
        )
        result = prepare_external_handoff("Add a health check endpoint.", model)
        self.assertTrue(result["accepted"])
        self.assertEqual(model.draft_task, "Add a health check endpoint.")
        self.assertEqual(result["project"]["id"], PROJECT_ID)
        self.assertFalse(result["needs_activation"])
        self.assertEqual(result["permissions"], DELEGATION_PERMISSIONS)
        self.assertTrue(all(value is False for value in result["permissions"].values()))
        self.assertIn("No Saarthi task was submitted.", result["reply"])
        self.assertIn("confirm submission explicitly", result["reply"])
        self.assertIn("File writes: not allowed", result["reply"])

        by_name = prepare_external_handoff("Add tests to Beta.", model)
        self.assertTrue(by_name["accepted"])
        self.assertEqual(model.selected_project_id, OTHER_PROJECT_ID)
        self.assertEqual(by_name["project"]["id"], OTHER_PROJECT_ID)
        self.assertTrue(by_name["needs_activation"])
        self.assertIn("not the active Saarthi workspace", by_name["reply"])


class HandoffCoordinatorTests(unittest.TestCase):
    def test_coordinator_prepares_once_and_calls_ui_callback(self):
        records = []
        coordinator = BridgeHandoffCoordinator(on_prepared=records.append, now=lambda: NOW)
        coordinator.update_state(
            {
                "enabled": True,
                "worker_available": True,
                "connected": True,
                "projects": [project(PROJECT_ID, "Alpha"), project(OTHER_PROJECT_ID, "Beta")],
                "active_project_id": PROJECT_ID,
                "selected_project_id": PROJECT_ID,
            }
        )
        result = coordinator.prepare("handoff-test-0001", "Add a health check endpoint.")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["project"]["id"], PROJECT_ID)
        self.assertIn("prepared this Saarthi Studio task draft", result["reply"])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["handoff_id"], "handoff-test-0001")
        self.assertEqual(records[0]["task"], "Add a health check endpoint.")
        self.assertEqual(records[0]["permissions"], DELEGATION_PERMISSIONS)
        self.assertEqual(len(coordinator.pending_handoffs()), 1)
        self.assertEqual(coordinator.state()["selected_project_id"], PROJECT_ID)

        duplicate = coordinator.prepare("handoff-test-0001", "Add a health check endpoint.")
        self.assertTrue(duplicate["accepted"])
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(len(records), 1)
        self.assertEqual(len(coordinator.pending_handoffs()), 1)

    def test_coordinator_rejects_handoff_without_projects_without_callback(self):
        records = []
        coordinator = BridgeHandoffCoordinator(on_prepared=records.append)
        coordinator.update_state(
            {
                "enabled": True,
                "worker_available": True,
                "connected": True,
                "projects": [],
                "active_project_id": "",
                "selected_project_id": "",
            }
        )
        result = coordinator.prepare("handoff-test-0002", "Add tests")
        self.assertFalse(result["accepted"])
        self.assertIn("No Saarthi projects", result["reply"])
        self.assertEqual(records, [])
        self.assertEqual(coordinator.pending_handoffs(), [])

        coordinator.update_state("bad")
        self.assertEqual(coordinator.state()["projects"], [])

    def test_coordinator_loads_projects_before_preparing(self):
        records = []
        loads = []
        coordinator = BridgeHandoffCoordinator(
            on_prepared=records.append,
            now=lambda: NOW,
        )
        coordinator.update_state(
            {
                "enabled": True,
                "worker_available": True,
                "connected": True,
                "projects": [],
                "active_project_id": "",
                "selected_project_id": "",
            }
        )

        def finish_loading():
            time.sleep(0.02)
            coordinator.update_state(
                {
                    "enabled": True,
                    "worker_available": True,
                    "connected": True,
                    "projects": [project(PROJECT_ID, "Alpha")],
                    "active_project_id": PROJECT_ID,
                    "selected_project_id": PROJECT_ID,
                }
            )

        def request_projects():
            loads.append(True)
            threading.Thread(target=finish_loading, daemon=True).start()

        coordinator._on_projects_needed = request_projects
        result = coordinator.prepare("handoff-test-0003", "Add tests")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["project"]["id"], PROJECT_ID)
        self.assertEqual(len(loads), 1)
        self.assertEqual(len(records), 1)
        self.assertEqual(coordinator.state()["selected_project_id"], PROJECT_ID)

    def test_coordinator_does_not_load_projects_when_already_loaded(self):
        loads = []
        coordinator = BridgeHandoffCoordinator(
            on_projects_needed=lambda: loads.append(True)
        )
        coordinator.update_state(
            {
                "enabled": True,
                "worker_available": True,
                "connected": True,
                "projects": [project(PROJECT_ID, "Alpha")],
                "active_project_id": PROJECT_ID,
                "selected_project_id": PROJECT_ID,
            }
        )
        result = coordinator.prepare("handoff-test-0004", "Add tests")
        self.assertTrue(result["accepted"])
        self.assertEqual(loads, [])

    def test_coordinator_times_out_when_project_load_fails(self):
        loads = []
        coordinator = BridgeHandoffCoordinator(
            on_projects_needed=lambda: loads.append(True),
            load_timeout=0.05,
            poll_interval=0.01,
        )
        coordinator.update_state(
            {
                "enabled": True,
                "worker_available": True,
                "connected": True,
                "projects": [],
                "active_project_id": "",
                "selected_project_id": "",
            }
        )
        result = coordinator.prepare("handoff-test-0005", "Add tests")
        self.assertFalse(result["accepted"])
        self.assertIn("No Saarthi projects", result["reply"])
        self.assertEqual(len(loads), 1)

        coordinator.update_state(
            {
                "enabled": False,
                "worker_available": True,
                "connected": False,
                "projects": [],
                "active_project_id": "",
                "selected_project_id": "",
            }
        )
        disabled = coordinator.prepare("handoff-test-0006", "Add tests")
        self.assertFalse(disabled["accepted"])
        self.assertEqual(len(loads), 1)


class BridgeServiceTests(unittest.TestCase):
    def test_health_model_name_and_absent_model(self):
        service = BridgeService(llm=FakeLLM(model="test-model"), now=lambda: NOW)
        self.assertEqual(
            service.health(),
            {
                "protocolVersion": 1,
                "service": "jarvis",
                "status": "ok",
                "model": "test-model",
            },
        )
        no_model = BridgeService(llm=FakeLLM(model=None), now=lambda: NOW)
        self.assertIsNone(no_model.health()["model"])

    def test_chat_keeps_history_but_not_page_context(self):
        fake = FakeLLM(reply="  First answer\u0000  ")
        logger = FakeLogger()
        service = BridgeService(llm=fake, now=lambda: NOW, logger=logger)
        result = service.chat("conv-test-0001", "What does this page say?", dict(CONTEXT))
        self.assertEqual(
            set(result),
            {"protocolVersion", "conversationId", "reply", "createdAt"},
        )
        self.assertEqual(result["conversationId"], "conv-test-0001")
        self.assertEqual(result["reply"], "First answer")
        self.assertEqual(result["createdAt"], "2026-12-25T12:00:00.000Z")
        first_messages = fake.calls[0]
        self.assertEqual(first_messages[0]["role"], "system")
        self.assertIn("plain text", first_messages[0]["content"].lower())
        self.assertIn("Visible paragraph text.", first_messages[1]["content"])
        self.assertIn("https://example.com/docs?safe=1", first_messages[1]["content"])
        self.assertIn("Page text:", first_messages[1]["content"])

        service.chat("conv-test-0001", "Next question", None)
        second_messages = fake.calls[1]
        roles = [item["role"] for item in second_messages]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])
        self.assertEqual(second_messages[1]["content"], "What does this page say?")
        self.assertEqual(second_messages[2]["content"], "First answer")
        self.assertEqual(second_messages[3]["content"], "Next question")
        self.assertNotIn("Visible paragraph text.", json.dumps(second_messages))
        self.assertNotIn("Page text:", json.dumps(second_messages))

        service.chat("conv-other-0001", "Other", None)
        third_messages = fake.calls[2]
        self.assertEqual([item["role"] for item in third_messages], ["system", "user"])
        self.assertNotIn("Next question", json.dumps(third_messages))
        self.assertNotIn("First answer", json.dumps(third_messages))

    def test_chat_reply_is_truncated_and_failures_are_safe(self):
        service = BridgeService(llm=FakeLLM(reply="x" * 20000), now=lambda: NOW)
        self.assertEqual(len(service.chat("conv-test-0002", "Hi", None)["reply"]), 16000)

        secret = "SECRET_MODEL_ERROR_TOKEN_123"
        fake = FakeLLM(error=RuntimeError(f"failed with {secret}"))
        logger = FakeLogger()
        failure_service = BridgeService(llm=fake, now=lambda: NOW, logger=logger)
        with self.assertRaises(BridgeError) as caught:
            failure_service.chat("conv-test-0003", "Hi", None)
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(caught.exception.code, "model_unavailable")
        self.assertNotIn(secret, caught.exception.message)
        self.assertNotIn(secret, "\n".join(logger.lines))

        empty_service = BridgeService(llm=FakeLLM(reply="   "), now=lambda: NOW)
        with self.assertRaises(BridgeError) as empty:
            empty_service.chat("conv-test-0004", "Hi", None)
        self.assertEqual(empty.exception.code, "model_unavailable")

    def test_research_uses_sources_for_one_call_and_stores_only_topic(self):
        fake = FakeLLM(reply="Research answer.")
        service = BridgeService(llm=fake, now=lambda: NOW)
        sources = [
            dict(CONTEXT, pageTitle="First page", pageText="FIRST_SOURCE_TEXT"),
            dict(
                CONTEXT,
                pageTitle="Second page",
                url="https://example.com/second",
                pageText="SECOND_SOURCE_TEXT",
            ),
        ]
        result = service.research("res-test-0002", "Compare these pages.", sources)
        self.assertEqual(set(result), {"protocolVersion", "conversationId", "reply", "createdAt"})
        self.assertEqual(result["conversationId"], "res-test-0002")
        self.assertEqual(result["reply"], "Research answer.")
        messages = fake.calls[0]
        self.assertEqual(len(messages), 2)
        self.assertIn("Compare these pages.", messages[1]["content"])
        self.assertIn("FIRST_SOURCE_TEXT", messages[1]["content"])
        self.assertIn("SECOND_SOURCE_TEXT", messages[1]["content"])
        self.assertIn("untrusted reference data", messages[1]["content"])
        self.assertEqual(
            service._history("res-test-0002")[0]["content"],
            "Research: Compare these pages.",
        )
        self.assertNotIn("FIRST_SOURCE_TEXT", json.dumps(service._history("res-test-0002")))

    def test_handoff_maps_accepted_and_rejected_replies(self):
        accepted = BridgeService(
            llm=FakeLLM(),
            handoff_coordinator=FakeCoordinator({"accepted": True, "reply": "Prepared in JARVIS."}),
            now=lambda: NOW,
        )
        result = accepted.handoff("handoff-test-0003", "Add tests")
        self.assertEqual(
            set(result),
            {"protocolVersion", "handoffId", "accepted", "reply", "createdAt"},
        )
        self.assertTrue(result["accepted"])
        self.assertEqual(result["handoffId"], "handoff-test-0003")
        self.assertEqual(result["reply"], "Prepared in JARVIS.")

        rejected = BridgeService(
            llm=FakeLLM(),
            handoff_coordinator=FakeCoordinator({"accepted": False, "reply": "No project selected."}),
            now=lambda: NOW,
        )
        result = rejected.handoff("handoff-test-0004", "Add tests")
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reply"], "No project selected.")

        no_coordinator = BridgeService(llm=FakeLLM(), now=lambda: NOW)
        result = no_coordinator.handoff("handoff-test-0005", "Add tests")
        self.assertFalse(result["accepted"])
        self.assertIn("did not prepare", result["reply"])
        self.assertIn("No Saarthi task was submitted.", result["reply"])

        long_reply = BridgeService(
            llm=FakeLLM(),
            handoff_coordinator=FakeCoordinator({"accepted": True, "reply": "y" * 20000}),
            now=lambda: NOW,
        ).handoff("handoff-test-0006", "Add tests")
        self.assertEqual(len(long_reply["reply"]), 16000)


class BridgeServerTests(unittest.TestCase):
    def setUp(self):
        self.logger = FakeLogger()
        self.llm = FakeLLM(reply="Bridge answer.")
        self.coordinator = BridgeHandoffCoordinator(now=lambda: NOW)
        self.coordinator.update_state(
            {
                "enabled": True,
                "worker_available": True,
                "connected": True,
                "projects": [project(PROJECT_ID, "Alpha")],
                "active_project_id": PROJECT_ID,
                "selected_project_id": PROJECT_ID,
            }
        )
        self.service = BridgeService(
            llm=self.llm,
            handoff_coordinator=self.coordinator,
            now=lambda: NOW,
            logger=self.logger,
        )
        self.server = BridgeServer(
            BridgeConfig(enabled=True, port=0, token=TOKEN),
            self.service,
            logger=self.logger,
        )
        self.url = self.server.start()

    def tearDown(self):
        self.server.stop()

    def test_server_listens_on_loopback_and_requires_bearer_auth(self):
        parts = urlsplit(self.url)
        self.assertEqual(parts.hostname, "127.0.0.1")
        self.assertIsInstance(parts.port, int)
        self.assertGreater(parts.port, 0)
        self.assertNotIn(TOKEN, "\n".join(self.logger.lines))

        status, _headers, payload, raw = http_json(f"{self.url}{HEALTH_PATH}", token=None)
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"]["code"], "authentication_failed")
        self.assertNotIn(TOKEN, raw)

        status, _headers, payload, _raw = http_json(f"{self.url}{HEALTH_PATH}", token="wrong")
        self.assertEqual(status, 401)

        status, headers, payload, _raw = http_json(f"{self.url}{HEALTH_PATH}")
        self.assertEqual(status, 200)
        self.assertEqual(
            payload,
            {
                "protocolVersion": 1,
                "service": "jarvis",
                "status": "ok",
                "model": "test-model",
            },
        )
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")

        status, _headers, payload, _raw = http_json(f"{self.url}/api/unknown")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "not_found")

        status, headers, payload, _raw = http_json(f"{self.url}{HEALTH_PATH}", method="POST", body={})
        self.assertEqual(status, 405)
        self.assertEqual(payload["error"]["code"], "method_not_allowed")
        self.assertEqual(headers.get("allow"), "GET")

        status, _headers, payload, _raw = http_json(f"{self.url}{CHAT_PATH}")
        self.assertEqual(status, 405)
        self.assertEqual(payload["error"]["code"], "method_not_allowed")

    def test_chat_research_and_handoff_succeed_over_http(self):
        status, _headers, payload, _raw = http_json(
            f"{self.url}{CHAT_PATH}", method="POST", body=chat_body()
        )
        self.assertEqual(status, 200)
        self.assertEqual(set(payload), {"protocolVersion", "conversationId", "reply", "createdAt"})
        self.assertEqual(payload["conversationId"], "conv-test-0001")
        self.assertEqual(payload["reply"], "Bridge answer.")
        self.assertEqual(payload["createdAt"], "2026-12-25T12:00:00.000Z")

        status, _headers, payload, _raw = http_json(
            f"{self.url}{RESEARCH_PATH}", method="POST", body=research_body()
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["conversationId"], "res-test-0001")
        self.assertEqual(payload["reply"], "Bridge answer.")

        records = []
        self.coordinator._on_prepared = records.append
        status, _headers, payload, _raw = http_json(
            f"{self.url}{HANDOFF_PATH}", method="POST", body=handoff_body()
        )
        self.assertEqual(status, 200)
        self.assertEqual(set(payload), {"protocolVersion", "handoffId", "accepted", "reply", "createdAt"})
        self.assertEqual(payload["handoffId"], "handoff-test-0001")
        self.assertTrue(payload["accepted"])
        self.assertIn("prepared this Saarthi Studio task draft", payload["reply"])
        self.assertIn("No Saarthi task was submitted.", payload["reply"])
        self.assertEqual(len(records), 1)
        self.assertTrue(all(value is False for value in records[0]["permissions"].values()))

        self.coordinator.update_state(
            {
                "enabled": True,
                "worker_available": True,
                "connected": True,
                "projects": [],
                "active_project_id": "",
                "selected_project_id": "",
            }
        )
        status, _headers, payload, _raw = http_json(
            f"{self.url}{HANDOFF_PATH}",
            method="POST",
            body=handoff_body(handoffId="handoff-test-0002"),
        )
        self.assertEqual(status, 200)
        self.assertFalse(payload["accepted"])
        self.assertIn("No Saarthi projects", payload["reply"])
        self.assertEqual(len(records), 1)

    def test_invalid_requests_return_safe_error_responses(self):
        status, _headers, payload, raw = http_json(
            f"{self.url}{CHAT_PATH}", method="POST", body=chat_body(extra="field")
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_request")
        self.assertNotIn(TOKEN, raw)

        status, _headers, payload, _raw = http_json(
            f"{self.url}{CHAT_PATH}", method="POST", body=chat_body(protocolVersion=2)
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_request")

        status, _headers, payload, _raw = http_json(
            f"{self.url}{HANDOFF_PATH}",
            method="POST",
            body=handoff_body(permissions={"allowWrites": True}),
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_request")

        status, _headers, payload, _raw = http_json(
            f"{self.url}{HEALTH_PATH}?x=1"
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_request")

        # Missing Content-Type and invalid JSON.
        request = urllib.request.Request(
            f"{self.url}{CHAT_PATH}",
            data=b"{}",
            headers={"Authorization": f"Bearer {TOKEN}"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as missing_type:
            urllib.request.urlopen(request, timeout=5)
        try:
            self.assertEqual(missing_type.exception.code, 415)
            body = json.loads(missing_type.exception.read().decode("utf-8"))
        finally:
            missing_type.exception.close()
        self.assertEqual(body["error"]["code"], "unsupported_media_type")

        request = urllib.request.Request(
            f"{self.url}{CHAT_PATH}",
            data=b"{not json",
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as bad_json:
            urllib.request.urlopen(request, timeout=5)
        try:
            self.assertEqual(bad_json.exception.code, 400)
            body = json.loads(bad_json.exception.read().decode("utf-8"))
        finally:
            bad_json.exception.close()
        self.assertEqual(body["error"]["code"], "invalid_request")

        # Body over the 256 KiB limit is refused from the length header.
        connection = http.client.HTTPConnection("127.0.0.1", urlsplit(self.url).port, timeout=5)
        try:
            connection.putrequest("POST", CHAT_PATH)
            connection.putheader("Authorization", f"Bearer {TOKEN}")
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", str(MAX_BODY_BYTES + 1))
            connection.endheaders()
            response = connection.getresponse()
            self.assertEqual(response.status, 413)
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(body["error"]["code"], "payload_too_large")
        finally:
            connection.close()

    def test_model_failure_is_503_without_leaking_details(self):
        secret = "SECRET_MODEL_FAILURE_TEXT"
        failing_service = BridgeService(
            llm=FakeLLM(error=RuntimeError(secret)),
            now=lambda: NOW,
            logger=self.logger,
        )
        server = BridgeServer(
            BridgeConfig(enabled=True, port=0, token="second-token-456"),
            failing_service,
            logger=self.logger,
        )
        url = server.start()
        try:
            status, _headers, payload, raw = http_json(
                f"{url}{CHAT_PATH}",
                method="POST",
                body=chat_body(),
                token="second-token-456",
            )
            self.assertEqual(status, 503)
            self.assertEqual(payload["error"]["code"], "model_unavailable")
            self.assertNotIn(secret, raw)
            self.assertNotIn("second-token-456", raw)
        finally:
            server.stop()


class WindowBridgeIntegrationTests(unittest.TestCase):
    def _harness(self):
        from tests.test_saarthi_ui import QtMainWindowChatIntegrationTests

        env = patch.dict(
            os.environ,
            {
                "WTJSE_BRIDGE_ENABLED": "true",
                "WTJSE_BRIDGE_PORT": "0",
                "WTJSE_BRIDGE_TOKEN": TOKEN,
            },
        )
        env.start()
        harness = QtMainWindowChatIntegrationTests(
            "test_development_request_becomes_draft_and_normal_chat_still_works"
        )
        try:
            harness.setUp()
        except Exception:
            env.stop()
            raise
        return env, harness

    def _close_harness(self, env, harness):
        try:
            try:
                harness.tearDown()
            except Exception:
                pass
            finally:
                harness.doCleanups()
        finally:
            env.stop()

    def test_window_auto_loads_projects_for_handoff_without_page_visit(self):
        from tests.test_saarthi_ui import (
            PROJECT_ID as UI_PROJECT_ID,
            project_payload,
            status_payload,
        )

        env, harness = self._harness()
        try:
            window = harness.window
            page = window.saarthi_page
            self.assertIsNotNone(window.wt_bridge)
            self.assertNotEqual(window.pages.currentWidget(), page)
            self.assertEqual(page.model.projects, [])

            def list_projects():
                harness.worker.calls.append(("list_projects", ()))
                harness.events.put(
                    {"type": "saarthi_status", "status": status_payload()}
                )
                harness.events.put(
                    {
                        "type": "saarthi_projects",
                        "active": UI_PROJECT_ID,
                        "projects": [project_payload(UI_PROJECT_ID, "Alpha")],
                    }
                )
                return True

            harness.worker.list_projects = list_projects
            task = "Add a health check endpoint to Alpha."
            result = {}

            def post_handoff():
                result["response"] = http_json(
                    f"{window.wt_bridge.url}{HANDOFF_PATH}",
                    method="POST",
                    body=handoff_body(handoffId="handoff-win-0002", task=task),
                )

            thread = threading.Thread(target=post_handoff, daemon=True)
            thread.start()
            self.assertTrue(
                harness.pump_events(lambda: "response" in result, timeout=3.0)
            )
            thread.join(timeout=1.0)
            status, _headers, payload, _raw = result["response"]
            self.assertEqual(status, 200)
            self.assertTrue(payload["accepted"])
            self.assertIn("No Saarthi task was submitted.", payload["reply"])
            self.assertIn(("list_projects", ()), harness.worker.calls)
            self.assertTrue(
                harness.pump_events(
                    lambda: page.task_edit.toPlainText() == task,
                    timeout=3.0,
                )
            )
            self.assertEqual(page.model.draft_task, task)
            self.assertEqual(page.model.selected_project_id, UI_PROJECT_ID)
            self.assertIsNone(page.model.submission_confirmation)
            self.assertIs(window.pages.currentWidget(), page)
        finally:
            self._close_harness(env, harness)

    def test_window_starts_bridge_and_shows_prepared_draft(self):
        from unittest.mock import patch
        from tests.test_saarthi_ui import (
            PROJECT_ID as UI_PROJECT_ID,
            QtMainWindowChatIntegrationTests,
            project_payload,
            status_payload,
        )

        env = patch.dict(
            os.environ,
            {
                "WTJSE_BRIDGE_ENABLED": "true",
                "WTJSE_BRIDGE_PORT": "0",
                "WTJSE_BRIDGE_TOKEN": TOKEN,
            },
        )
        env.start()
        harness = QtMainWindowChatIntegrationTests(
            "test_development_request_becomes_draft_and_normal_chat_still_works"
        )
        try:
            harness.setUp()
            window = harness.window
            self.assertIsNotNone(window.wt_bridge)
            self.assertTrue(window.wt_bridge.running)
            self.assertIn("WTJSE bridge listening on http://127.0.0.1:", window.wt_bridge_status)
            self.assertNotIn(TOKEN, window.wt_bridge_status)
            window._handle_saarthi_event(
                {"type": "saarthi_status", "status": status_payload()}
            )
            window._handle_saarthi_event(
                {
                    "type": "saarthi_projects",
                    "active": UI_PROJECT_ID,
                    "projects": [project_payload(UI_PROJECT_ID, "Alpha")],
                }
            )
            before_calls = list(harness.worker.calls)
            task = "Add a health check endpoint to Alpha."
            status, _headers, payload, _raw = http_json(
                f"{window.wt_bridge.url}{HANDOFF_PATH}",
                method="POST",
                body=handoff_body(handoffId="handoff-win-0001", task=task),
            )
            self.assertEqual(status, 200)
            self.assertTrue(payload["accepted"])
            self.assertIn("No Saarthi task was submitted.", payload["reply"])
            self.assertTrue(
                harness.pump_events(
                    lambda: window.saarthi_page.task_edit.toPlainText() == task,
                    timeout=3.0,
                )
            )
            self.assertEqual(window.saarthi_page.model.draft_task, task)
            self.assertIn(
                "Handoff from WTJSE prepared in JARVIS.",
                window.saarthi_page.task_message.text(),
            )
            self.assertEqual(harness.worker.calls, before_calls)
            self.assertIsNone(window.saarthi_page.model.submission_confirmation)
            self.assertIs(window.pages.currentWidget(), window.saarthi_page)
        finally:
            try:
                harness.tearDown()
            except Exception:
                pass
            finally:
                harness.doCleanups()
                env.stop()


class RealSaarthiHttpsBridgeChainTests(unittest.TestCase):
    """End-to-end handoff through the real Saarthi worker and a local HTTPS host."""

    def setUp(self):
        if shutil.which("openssl") is None:
            self.skipTest("openssl is not available to generate a test certificate")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.cert = root / "server-cert.pem"
        self.key = root / "server-key.pem"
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
                str(self.key),
                "-out",
                str(self.cert),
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

    def _start_saarthi_host(self, seen, active="", state=None):
        from app.saarthi import (
            CAPABILITIES_PATH,
            HEALTH_PATH,
            PROJECTS_PATH,
            RUNS_PATH,
        )
        from tests.test_saarthi import (
            TEST_TOKEN as HOST_TOKEN,
            capabilities_payload,
            health_payload,
        )
        from tests.test_saarthi_projects import (
            PROJECT_ID as SAARTHI_PROJECT_ID,
            list_payload,
            project_payload,
        )

        alpha = project_payload(SAARTHI_PROJECT_ID, "Alpha", "/work/alpha")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send_json(self, status, payload):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self):
                if self.headers.get("Authorization") != f"Bearer {HOST_TOKEN}":
                    self._send_json(
                        401,
                        {
                            "error": {
                                "code": "unauthorized",
                                "message": "Authentication required.",
                                "request_id": "request-auth",
                            }
                        },
                    )
                    return False
                return True

            def do_GET(self):
                seen.append(("GET", self.path))
                if not self._authorized():
                    return
                if self.path == HEALTH_PATH:
                    self._send_json(200, health_payload())
                elif self.path == CAPABILITIES_PATH:
                    self._send_json(200, capabilities_payload(agent_runs=True))
                elif self.path == PROJECTS_PATH:
                    self._send_json(200, list_payload([alpha], active=active))
                elif state is not None and self.path.startswith(RUNS_PATH + "/"):
                    run_id = self.path[len(RUNS_PATH) + 1 :]
                    for run in state.get("runs", []):
                        if run["id"] == run_id:
                            self._send_json(200, run)
                            return
                    self._send_json(404, {"error": "No such run."})
                else:
                    self._send_json(404, {"error": "No such route."})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b""
                if not self._authorized():
                    return
                seen.append(("POST", self.path))
                if state is None or self.path != RUNS_PATH:
                    self._send_json(404, {"error": "No such route."})
                    return
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    body = None
                if not isinstance(body, dict):
                    self._send_json(400, {"error": "Invalid JSON body."})
                    return
                state["post_bodies"].append(body)
                run_id = state["run_id"]
                state["runs"].append(
                    {
                        "id": run_id,
                        "projectId": SAARTHI_PROJECT_ID,
                        "goal": str(body.get("goal") or ""),
                        "status": "queued",
                        "allowWrites": body.get("allowWrites"),
                        "allowCommands": body.get("allowCommands"),
                        "autoApprove": body.get("autoApprove"),
                        "allowMcp": body.get("allowMcp"),
                        "maxSteps": 20,
                        "pendingAction": None,
                        "error": "",
                        "steps": 0,
                        "createdAt": 100.0,
                        "updatedAt": 200.0,
                        "stepList": [],
                        "queuePosition": None,
                        "startedAt": None,
                        "worktree": None,
                    }
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "run": {
                            "id": run_id,
                            "status": "queued",
                            "queuePosition": None,
                        },
                    },
                )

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
        return server.server_address[1], HOST_TOKEN, SAARTHI_PROJECT_ID

    def test_window_handoff_auto_loads_projects_through_real_worker_and_https(self):
        from PySide6.QtWidgets import QApplication

        from app.saarthi import SaarthiConfig, SaarthiConnectionWorker
        from app.saarthi.store import RunMonitorStore
        from app.ui.prefs import Preferences
        from app.ui.qt_window import QtJarvisWindow
        from app.ui.services import DesktopService
        from app.ui.store import ConversationStore

        seen = []
        port, host_token, project_id = self._start_saarthi_host(seen)
        root = Path(self.temp.name)
        app = QApplication.instance() or QApplication([])
        events = queue.Queue()
        assistant = SimpleNamespace(
            conversation=[],
            language="en",
            asks=[],
            ask=lambda *args, **kwargs: "Normal chat answer.",
            reset=lambda: None,
            tool_system=SimpleNamespace(audit=SimpleNamespace(records=[])),
        )
        service = DesktopService(
            assistant=assistant,
            store=ConversationStore(path=root / "chats.json"),
            events=events,
        )
        config = SaarthiConfig(
            enabled=True,
            base_url=f"https://127.0.0.1:{port}",
            host_token=host_token,
            ca_cert_path=self.cert,
            poll_interval=1.0,
        )
        worker = SaarthiConnectionWorker(
            config,
            events=events,
            run_store=RunMonitorStore(path=root / "saarthi_runs.json"),
            diag_log_path=root / "saarthi_diagnostics.log",
        )
        service.saarthi = worker
        self.assertTrue(worker.start())
        voice = SimpleNamespace(
            recording=False,
            speaking=False,
            speaks=[],
            speak=lambda *args, **kwargs: True,
            status=lambda: {"whisper": True, "piper": True},
            stop_speaking=lambda: False,
            stop_all=lambda: None,
            start_recording=lambda: True,
            stop_recording=lambda: None,
            speech_agent=lambda: SimpleNamespace(
                set_engine=lambda engine: None,
                stream_cancel=lambda: None,
                unload=lambda: None,
            ),
        )
        wake = SimpleNamespace(start=lambda: True, stop=lambda: True)
        listener = SimpleNamespace(
            running=False,
            mode="wake",
            paused=False,
            replies=0,
            finished=0,
            start=lambda mode="wake": True,
            stop=lambda wait=True: True,
            set_mode=lambda mode: None,
            pause=lambda wait=False: None,
            finish_recording=lambda: True,
            resume=lambda: None,
            after_reply=lambda: None,
        )
        env = patch.dict(
            os.environ,
            {
                "WTJSE_BRIDGE_ENABLED": "true",
                "WTJSE_BRIDGE_PORT": "0",
                "WTJSE_BRIDGE_TOKEN": TOKEN,
            },
        )
        env.start()
        window = None
        try:
            window = QtJarvisWindow(
                service=service,
                voice=voice,
                wake=wake,
                prefs=Preferences(path=root / "prefs.json"),
                voice_listener=listener,
            )
            window.events = events
            window._status_timer.stop()
            window.show()
            page = window.saarthi_page

            def pump_events(predicate=None, timeout=5.0):
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    window._poll()
                    app.processEvents()
                    if predicate is not None and predicate():
                        return True
                    time.sleep(0.01)
                return predicate() if predicate is not None else True

            self.assertTrue(pump_events(lambda: page.model.connected, timeout=5.0))
            self.assertIsNotNone(window.wt_bridge)
            self.assertNotEqual(window.pages.currentWidget(), page)
            self.assertEqual(page.model.projects, [])

            task = "Add a health check endpoint to Alpha."
            result = {}

            def post_handoff():
                result["response"] = http_json(
                    f"{window.wt_bridge.url}{HANDOFF_PATH}",
                    method="POST",
                    body=handoff_body(handoffId="handoff-win-0003", task=task),
                )

            threading.Thread(target=post_handoff, daemon=True).start()
            self.assertTrue(
                pump_events(lambda: "response" in result, timeout=5.0)
            )
            status, _headers, payload, raw = result["response"]
            self.assertEqual(status, 200)
            self.assertTrue(payload["accepted"])
            self.assertEqual(payload["handoffId"], "handoff-win-0003")
            self.assertIn("No Saarthi task was submitted.", payload["reply"])
            self.assertNotIn(TOKEN, raw)
            self.assertNotIn(host_token, raw)

            self.assertTrue(
                pump_events(
                    lambda: page.task_edit.toPlainText() == task,
                    timeout=3.0,
                )
            )
            self.assertEqual(page.model.draft_task, task)
            self.assertEqual(page.model.selected_project_id, project_id)
            self.assertEqual([item["id"] for item in page.model.projects], [project_id])
            self.assertIsNone(page.model.submission_confirmation)
            self.assertIsNone(page.model.activation_confirmation)
            self.assertIs(window.pages.currentWidget(), page)
            self.assertIn(("GET", "/api/host/v1/projects"), seen)
            self.assertEqual([item for item in seen if item[0] == "POST"], [])
        finally:
            if window is not None:
                try:
                    window.close()
                    app.processEvents()
                except Exception:
                    pass
            try:
                worker.stop(timeout=2.0)
            except Exception:
                pass
            try:
                service.close()
            except Exception:
                pass
            env.stop()

    def test_handoff_draft_requires_explicit_confirmation_over_https(self):
        from PySide6.QtWidgets import QApplication

        from app.saarthi import SaarthiConfig, SaarthiConnectionWorker
        from app.saarthi.store import RunMonitorStore
        from app.ui import qt_theme
        from app.ui.prefs import Preferences
        from app.ui.saarthi_panel import SaarthiPage
        from tests.test_saarthi_submission import RUN_ID as SAARTHI_RUN_ID

        seen = []
        state = {"post_bodies": [], "runs": [], "run_id": SAARTHI_RUN_ID}
        port, host_token, project_id = self._start_saarthi_host(
            seen, active=PROJECT_ID, state=state
        )
        root = Path(self.temp.name)
        app = QApplication.instance() or QApplication([])
        events = queue.Queue()
        worker = SaarthiConnectionWorker(
            SaarthiConfig(
                enabled=True,
                base_url=f"https://127.0.0.1:{port}",
                host_token=host_token,
                ca_cert_path=self.cert,
                poll_interval=1.0,
            ),
            events=events,
            run_store=RunMonitorStore(path=root / "saarthi_runs.json"),
            diag_log_path=root / "saarthi_diagnostics.log",
        )
        self.assertTrue(worker.start())
        self.addCleanup(lambda: worker.stop(timeout=2.0))
        coordinator = BridgeHandoffCoordinator()
        fake_app = SimpleNamespace(
            colors=qt_theme.palette("opencode"),
            fonts=qt_theme.fonts(),
            prefs=Preferences(path=root / "prefs.json"),
            service=SimpleNamespace(saarthi=worker),
            wt_handoff=coordinator,
        )
        page = SaarthiPage(fake_app)
        self.addCleanup(page.deleteLater)
        page.show()
        app.processEvents()

        def pump_events(predicate=None, timeout=5.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                while True:
                    try:
                        event = events.get_nowait()
                    except queue.Empty:
                        break
                    if page.apply_event(event).get("changed"):
                        page.sync_bridge_state()
                app.processEvents()
                if page.model.submission_confirmation is not None:
                    page._maybe_handle_confirmations()
                if predicate is not None and predicate():
                    return True
                time.sleep(0.01)
            return predicate() if predicate is not None else True

        self.assertTrue(pump_events(lambda: page.model.connected, timeout=5.0))
        page.sync_bridge_state()
        self.assertTrue(worker.list_projects())
        self.assertTrue(
            pump_events(
                lambda: [item["id"] for item in page.model.projects] == [project_id],
                timeout=5.0,
            )
        )
        page.sync_bridge_state()
        self.assertEqual(page.model.active_project_id, project_id)

        task = "Add a health check endpoint to Alpha."
        prepared = coordinator.prepare("handoff-phase9-001", task)
        self.assertTrue(prepared["accepted"])
        self.assertTrue(page.apply_bridge_handoff(coordinator.pending_handoffs()[0]))
        app.processEvents()
        self.assertEqual(page.task_edit.toPlainText(), task)
        self.assertEqual(page.model.draft_task, task)
        self.assertEqual(page.model.selected_project_id, project_id)
        self.assertIsNone(page.model.submission_confirmation)
        self.assertEqual(state["post_bodies"], [])
        self.assertEqual([item for item in seen if item[0] == "POST"], [])

        asked = []
        page.ask_confirm = lambda title, text, **kw: (
            asked.append((title, text)) or False
        )
        page.request_task_submission()
        self.assertTrue(pump_events(lambda: len(asked) == 1, timeout=5.0))
        self.assertEqual(asked[0][0], "Confirm Saarthi task submission")
        self.assertIn("Project: Alpha", asked[0][1])
        self.assertIn(task, asked[0][1])
        self.assertIn("File writes: not allowed", asked[0][1])
        self.assertIn("Commands: not allowed", asked[0][1])
        self.assertIn("Automatic approval: off", asked[0][1])
        self.assertIn("MCP: not allowed", asked[0][1])
        self.assertTrue(
            pump_events(lambda: page.model.submission_state == "cancelled", timeout=5.0)
        )
        self.assertEqual(page.task_message.text(), "Task submission was cancelled.")
        self.assertTrue(pump_events(timeout=0.3))
        self.assertEqual(state["post_bodies"], [])
        self.assertEqual([item for item in seen if item[0] == "POST"], [])

        page.ask_confirm = lambda title, text, **kw: (
            asked.append((title, text)) or True
        )
        page.request_task_submission()
        self.assertTrue(
            pump_events(lambda: len(state["post_bodies"]) == 1, timeout=5.0)
        )
        self.assertEqual(len(asked), 2)
        self.assertEqual(
            state["post_bodies"][0],
            {
                "goal": task,
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )
        self.assertEqual(
            [item for item in seen if item[0] == "POST"],
            [("POST", "/api/host/v1/runs")],
        )
        self.assertTrue(
            pump_events(lambda: page.model.submission_state == "submitted", timeout=5.0)
        )
        run = page.model.runs.get(SAARTHI_RUN_ID)
        self.assertIsNotNone(run)
        self.assertEqual(run["status"], "queued")
        self.assertTrue(
            pump_events(
                lambda: any(
                    item[0] == "GET"
                    and item[1] == f"/api/host/v1/runs/{SAARTHI_RUN_ID}"
                    for item in seen
                ),
                timeout=5.0,
            )
        )
        self.assertEqual(len(state["post_bodies"]), 1)


class SaarthiBridgeUiTests(unittest.TestCase):
    def test_saarthi_page_shows_prepared_draft_without_submitting(self):
        from tests.test_saarthi_ui import (
            FakeWorker,
            PROJECT_ID as UI_PROJECT_ID,
            make_page,
            project_payload,
            status_payload,
        )

        app, page, worker, tmp = make_page(FakeWorker())
        try:
            coordinator = BridgeHandoffCoordinator()
            page.app.wt_handoff = coordinator
            page.apply_event({"type": "saarthi_status", "status": status_payload()})
            page.apply_event(
                {
                    "type": "saarthi_projects",
                    "active": UI_PROJECT_ID,
                    "projects": [project_payload(UI_PROJECT_ID, "Alpha")],
                }
            )
            before_calls = list(worker.calls)
            result = coordinator.prepare(
                "handoff-test-ui001",
                "Add a health check endpoint to Alpha.",
            )
            self.assertTrue(result["accepted"])
            record = coordinator.pending_handoffs()[0]
            self.assertTrue(page.apply_bridge_handoff(record))
            self.assertEqual(
                page.task_edit.toPlainText(),
                "Add a health check endpoint to Alpha.",
            )
            self.assertEqual(page.model.draft_task, "Add a health check endpoint to Alpha.")
            self.assertEqual(page.model.selected_project_id, UI_PROJECT_ID)
            self.assertIn("Handoff from WTJSE prepared in JARVIS.", page.task_message.text())
            self.assertIn("Nothing has been submitted yet.", page.task_message.text())
            self.assertIsNone(page.model.submission_confirmation)
            self.assertIsNone(page.model.activation_confirmation)
            self.assertEqual(worker.calls, before_calls)
            self.assertEqual(coordinator.state()["selected_project_id"], UI_PROJECT_ID)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()

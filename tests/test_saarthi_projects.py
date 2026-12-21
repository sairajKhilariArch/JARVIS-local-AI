"""Phase 3.2 Saarthi Studio project and workspace management tests.

HTTP calls are mocked. No live Saarthi Studio instance is contacted.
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

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import requests

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.saarthi.store import RunMonitorStore  # noqa: E402

from app.saarthi import (
    EVENT_ACTIVATION,
    EVENT_ACTIVATION_CANCELLED,
    EVENT_ACTIVATION_CONFIRMATION,
    EVENT_ERROR,
    EVENT_PROJECT_CREATED,
    EVENT_PROJECTS,
    PROJECTS_PATH,
    ConnectionStatus,
    ProjectIdentity,
    ProjectInfo,
    ProjectList,
    SaarthiAuthenticationError,
    SaarthiClient,
    SaarthiConfirmationRequiredError,
    SaarthiConnectionError,
    SaarthiForbiddenError,
    SaarthiHttpError,
    SaarthiInvalidResponseError,
    SaarthiNotFoundError,
    SaarthiRateLimitError,
    SaarthiServerError,
    SaarthiTimeoutError,
    SaarthiTLSError,
    SaarthiValidationError,
    SaarthiWorkspaceActivationError,
    WorkspaceActivationConfirmation,
    WorkspaceActivationProposal,
    WorkspaceActivationResult,
    SaarthiConfig,
    SaarthiConnectionWorker,
)


TEST_TOKEN = "unit-test-host-token-not-a-real-secret"
HOST_ID = "11111111-1111-4111-8111-111111111111"
PROJECT_ID = "22222222-2222-4222-8222-222222222222"
PROJECT_ID_2 = "33333333-3333-4333-8333-333333333333"
BASE_URL = "https://127.0.0.1:8766"
PROJECTS_URL = f"{BASE_URL}{PROJECTS_PATH}"
ACTIVATE_URL = f"{PROJECTS_URL}/{PROJECT_ID}/activate"


def project_payload(
    project_id=PROJECT_ID,
    name="Alpha",
    folder="/work/alpha",
    archived=False,
    archived_at=None,
):
    return {
        "id": project_id,
        "name": name,
        "folder": folder,
        "folder_path": folder,
        "created_at": 100.0,
        "updated_at": 200.0,
        "archived": archived,
        "archived_at": archived_at,
        "thinking": "high",
        "model": "local-model",
        "token_budget": 8000,
    }


def list_payload(projects, active=""):
    return {"ok": True, "active": active, "projects": list(projects)}


def created_payload(project):
    identity = {
        "id": project["id"],
        "name": project["name"],
        "folder": project["folder"],
        "folder_path": project["folder_path"],
    }
    return {
        "ok": True,
        **identity,
        "project": dict(identity),
    }


def activation_payload(project, open_value=True, workspace=None):
    body = {
        "ok": True,
        "id": project["id"],
        "name": project["name"],
        "folder": project["folder"],
        "folder_path": project["folder_path"],
        "workspace": workspace,
    }
    if workspace is None:
        if open_value:
            body["workspace"] = {
                "open": True,
                "name": "alpha-workspace",
                "path": project["folder"] or "/work/fallback",
            }
        else:
            body["workspace"] = {"open": False}
    return body


def project_info(project=None):
    project = project or project_payload()
    return ProjectInfo(
        id=project["id"],
        name=project["name"],
        folder=project["folder"],
        folder_path=project["folder_path"],
        created_at=float(project["created_at"]),
        updated_at=float(project["updated_at"]),
        archived=project["archived"],
        archived_at=project["archived_at"],
        thinking=project["thinking"],
        model=project["model"],
        token_budget=project["token_budget"],
    )


def enabled_config(**extra):
    values = {
        "enabled": True,
        "base_url": BASE_URL,
        "host_token": TEST_TOKEN,
        "poll_interval": 1.0,
    }
    values.update(extra)
    return SaarthiConfig(**values)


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

    def _send(self, method, url, kwargs):
        self.calls.append((method, url, kwargs))
        if self.error is not None:
            raise self.error
        if not self.responses:
            raise AssertionError(f"unexpected HTTP request to {url}")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url, **kwargs):
        return self._send("GET", url, kwargs)

    def post(self, url, **kwargs):
        return self._send("POST", url, kwargs)


def client_with(responses=None, error=None, config=None):
    session = FakeSession(responses=responses, error=error)
    client = SaarthiClient(config or enabled_config(), session=session)
    return client, session


def approved_confirmation(project=None):
    return WorkspaceActivationConfirmation(
        confirmation_id="confirm-1",
        project=project_info(project),
        approved=True,
    )


def wait_for_event(events, predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise queue.Empty("timed out waiting for matching event")
        event = events.get(timeout=remaining)
        if predicate(event):
            return event


class ProjectListingTests(unittest.TestCase):
    def test_successful_listing_request_and_structure(self):
        project = project_payload()
        client, session = client_with(
            [FakeResponse(payload=list_payload([project], active=PROJECT_ID))]
        )

        result = client.list_projects()

        self.assertEqual(len(session.calls), 1)
        method, url, kwargs = session.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(url, PROJECTS_URL)
        self.assertEqual(kwargs["headers"]["Authorization"], f"Bearer {TEST_TOKEN}")
        self.assertEqual(kwargs["headers"]["Accept"], "application/json")
        self.assertEqual(kwargs["timeout"], (2.0, 10.0))
        self.assertIs(kwargs["verify"], True)
        self.assertFalse(kwargs["allow_redirects"])

        self.assertEqual(result.active_project_id, PROJECT_ID)
        self.assertEqual(len(result.projects), 1)
        item = result.projects[0]
        self.assertIsInstance(item, ProjectInfo)
        self.assertEqual(item.id, PROJECT_ID)
        self.assertEqual(item.name, "Alpha")
        self.assertEqual(item.folder, "/work/alpha")
        self.assertEqual(item.folder_path, "/work/alpha")
        self.assertEqual(item.created_at, 100.0)
        self.assertEqual(item.updated_at, 200.0)
        self.assertFalse(item.archived)
        self.assertIsNone(item.archived_at)
        self.assertEqual(item.thinking, "high")
        self.assertEqual(item.model, "local-model")
        self.assertEqual(item.token_budget, 8000)
        self.assertEqual(result.to_dict()["active"], PROJECT_ID)

    def test_empty_project_list_is_valid(self):
        client, _ = client_with([FakeResponse(payload=list_payload([]))])

        result = client.list_projects()

        self.assertEqual(result.projects, ())
        self.assertEqual(result.active_project_id, "")

    def test_multiple_projects_are_preserved_in_order(self):
        first = project_payload(PROJECT_ID, "Alpha", "/work/alpha")
        second = project_payload(
            PROJECT_ID_2,
            "Archived Beta",
            "/work/beta",
            archived=True,
            archived_at=300.0,
        )
        client, _ = client_with(
            [FakeResponse(payload=list_payload([first, second], active=PROJECT_ID))]
        )

        result = client.list_projects()

        self.assertEqual([item.id for item in result.projects], [PROJECT_ID, PROJECT_ID_2])
        self.assertFalse(result.projects[0].archived)
        self.assertTrue(result.projects[1].archived)
        self.assertEqual(result.projects[1].archived_at, 300.0)

    def test_malformed_project_responses_are_rejected(self):
        valid = project_payload()
        missing_fields = project_payload()
        missing_fields.pop("folder_path")
        bad_budget = project_payload()
        bad_budget["token_budget"] = True
        cases = {
            "not_ok": {"ok": False, "active": "", "projects": []},
            "projects_not_list": {"ok": True, "active": "", "projects": {}},
            "active_not_text": {"ok": True, "active": 5, "projects": []},
            "project_not_object": list_payload(["bad"]),
            "missing_fields": list_payload([missing_fields]),
            "bad_budget": list_payload([bad_budget]),
            "duplicate_ids": list_payload([valid, dict(valid)]),
        }
        for label, payload in cases.items():
            with self.subTest(case=label):
                client, session = client_with([FakeResponse(payload=payload)])
                with self.assertRaises(SaarthiInvalidResponseError) as raised:
                    client.list_projects()
                self.assertNotIn(TEST_TOKEN, str(raised.exception))
                self.assertEqual(len(session.calls), 1)

    def test_malformed_json_listing_is_rejected(self):
        client, _ = client_with(
            [FakeResponse(json_error=ValueError("not valid JSON"))]
        )
        with self.assertRaises(SaarthiInvalidResponseError) as raised:
            client.list_projects()
        self.assertEqual(raised.exception.reason, "malformed_json")

    def test_listing_authentication_failure(self):
        payload = {
            "error": {
                "code": "unauthorized",
                "message": "Authentication required.",
                "request_id": "request-1",
            }
        }
        client, session = client_with([FakeResponse(status_code=401, payload=payload)])

        with self.assertRaises(SaarthiAuthenticationError) as raised:
            client.list_projects()

        self.assertEqual(raised.exception.category, "authentication")
        self.assertEqual(raised.exception.status, 401)
        self.assertEqual(raised.exception.request_id, "request-1")
        self.assertEqual(len(session.calls), 1)

    def test_listing_offline_timeout_and_tls_errors(self):
        cases = [
            (requests.exceptions.ConnectionError("offline"), SaarthiConnectionError, "connection_refused"),
            (requests.exceptions.Timeout("slow"), SaarthiTimeoutError, "timeout"),
            (requests.exceptions.SSLError("bad cert"), SaarthiTLSError, "tls"),
        ]
        for error, exception_type, category in cases:
            with self.subTest(error=category):
                client, session = client_with(error=error)
                with self.assertRaises(exception_type) as raised:
                    client.list_projects()
                self.assertEqual(raised.exception.category, category)
                self.assertEqual(len(session.calls), 1)
                self.assertNotIn(TEST_TOKEN, str(raised.exception))


class ProjectCreationTests(unittest.TestCase):
    def test_successful_creation_uses_only_project_post(self):
        project = project_payload(PROJECT_ID, "Alpha Project", "/work/alpha")
        client, session = client_with(
            [FakeResponse(status_code=201, payload=created_payload(project))]
        )

        created = client.create_project("  Alpha   Project  ", " /work/alpha ")

        self.assertIsInstance(created, ProjectIdentity)
        self.assertEqual(created.id, PROJECT_ID)
        self.assertEqual(created.name, "Alpha Project")
        self.assertEqual(created.folder, "/work/alpha")
        self.assertEqual(len(session.calls), 1)
        method, url, kwargs = session.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, PROJECTS_URL)
        self.assertNotIn("activate", url)
        self.assertEqual(kwargs["json"], {"name": "Alpha Project", "folder": "/work/alpha"})
        self.assertEqual(kwargs["headers"]["Authorization"], f"Bearer {TEST_TOKEN}")
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")
        self.assertEqual(kwargs["timeout"], (2.0, 10.0))
        self.assertIs(kwargs["verify"], True)
        self.assertFalse(kwargs["allow_redirects"])

    def test_creation_requires_explicit_non_empty_name(self):
        for name in ("", "   ", None, 12):
            with self.subTest(name=name):
                client, session = client_with()
                with self.assertRaises(SaarthiValidationError):
                    client.create_project(name)
                self.assertEqual(session.calls, [])

    def test_invalid_project_name_and_folder_are_rejected_before_request(self):
        client, session = client_with()
        for name in ("Bad\nName", "Bad\x00Name", "x" * 65):
            with self.subTest(name=name):
                with self.assertRaises(SaarthiValidationError):
                    client.create_project(name)
        with self.assertRaises(SaarthiValidationError):
            client.create_project("Valid", "/work/bad\x00path")
        with self.assertRaises(SaarthiValidationError):
            client.create_project("Valid", "x" * 4001)
        self.assertEqual(session.calls, [])

    def test_malformed_creation_responses_are_rejected(self):
        project = project_payload(PROJECT_ID, "Alpha", "/work/alpha")
        valid = created_payload(project)
        inconsistent = created_payload(project)
        inconsistent["project"]["id"] = PROJECT_ID_2
        missing_nested = created_payload(project)
        missing_nested.pop("project")
        wrong_name = created_payload(project_payload(PROJECT_ID, "Other", "/work/alpha"))
        cases = {
            "not_ok": {**valid, "ok": False},
            "missing_nested": missing_nested,
            "inconsistent_nested": inconsistent,
            "missing_id": {key: value for key, value in valid.items() if key != "id"},
            "wrong_name": wrong_name,
        }
        for label, payload in cases.items():
            with self.subTest(case=label):
                client, session = client_with([FakeResponse(status_code=201, payload=payload)])
                with self.assertRaises(SaarthiInvalidResponseError):
                    client.create_project("Alpha", "/work/alpha")
                self.assertEqual(len(session.calls), 1)
                self.assertEqual(session.calls[0][0], "POST")

    def test_server_rejection_is_reported_without_retry(self):
        payload = {
            "error": {
                "code": "invalid_request",
                "message": "The request is malformed or contains invalid fields.",
                "request_id": "request-2",
            }
        }
        client, session = client_with([FakeResponse(status_code=400, payload=payload)])

        with self.assertRaises(SaarthiHttpError) as raised:
            client.create_project("Alpha")

        self.assertEqual(raised.exception.status, 400)
        self.assertEqual(raised.exception.code, "invalid_request")
        self.assertEqual(len(session.calls), 1)

    def test_rate_limit_and_busy_errors_preserve_retry_after(self):
        cases = [
            (429, "rate_limited", "7", SaarthiRateLimitError, 7),
            (503, "host_busy", "4", SaarthiServerError, 4),
        ]
        for status, code, retry, exception_type, expected_retry in cases:
            with self.subTest(status=status):
                payload = {
                    "error": {
                        "code": code,
                        "message": "Retry later.",
                    }
                }
                client, session = client_with(
                    [
                        FakeResponse(
                            status_code=status,
                            payload=payload,
                            headers={"Retry-After": retry},
                        )
                    ]
                )
                with self.assertRaises(exception_type) as raised:
                    client.create_project("Alpha")
                self.assertEqual(raised.exception.retry_after, expected_retry)
                self.assertEqual(len(session.calls), 1)

    def test_ambiguous_creation_timeout_sends_one_post(self):
        client, session = client_with(error=requests.exceptions.Timeout("slow"))

        with self.assertRaises(SaarthiTimeoutError):
            client.create_project("Alpha")

        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0][0], "POST")
        self.assertEqual(session.calls[0][1], PROJECTS_URL)


class WorkspaceActivationTests(unittest.TestCase):
    def test_successful_activation_with_open_workspace(self):
        project = project_payload()
        client, session = client_with(
            [FakeResponse(payload=activation_payload(project, open_value=True))]
        )

        result = client.activate_project(
            PROJECT_ID, confirmation=approved_confirmation(project)
        )

        self.assertIsInstance(result, WorkspaceActivationResult)
        self.assertTrue(result.activated)
        self.assertTrue(result.workspace_open)
        self.assertEqual(result.project.id, PROJECT_ID)
        self.assertEqual(result.workspace_name, "alpha-workspace")
        self.assertEqual(result.workspace_path, "/work/alpha")
        self.assertEqual(len(session.calls), 1)
        method, url, kwargs = session.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, ACTIVATE_URL)
        self.assertEqual(kwargs["json"], {})
        self.assertEqual(kwargs["headers"]["Authorization"], f"Bearer {TEST_TOKEN}")
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")
        self.assertIs(kwargs["verify"], True)
        self.assertFalse(kwargs["allow_redirects"])

    def test_confirmation_is_required_before_activation_request(self):
        client, session = client_with()

        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.activate_project(PROJECT_ID)
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.activate_project(
                PROJECT_ID,
                confirmation=WorkspaceActivationConfirmation(
                    confirmation_id="confirm-1",
                    project=project_info(),
                    approved=False,
                ),
            )
        other = project_info(project_payload(PROJECT_ID_2, "Beta", "/work/beta"))
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.activate_project(
                PROJECT_ID,
                confirmation=WorkspaceActivationConfirmation(
                    confirmation_id="confirm-1",
                    project=other,
                    approved=True,
                ),
            )
        self.assertEqual(session.calls, [])

    def test_prepare_activation_shows_identity_and_sends_only_get(self):
        project = project_payload()
        client, session = client_with(
            [FakeResponse(payload=list_payload([project], active=""))]
        )

        proposal = client.prepare_workspace_activation(PROJECT_ID)

        self.assertIsInstance(proposal, WorkspaceActivationProposal)
        self.assertTrue(proposal.confirmation_id)
        self.assertEqual(proposal.project.id, PROJECT_ID)
        self.assertIn("Alpha", proposal.prompt)
        self.assertIn(PROJECT_ID, proposal.prompt)
        self.assertIn("/work/alpha", proposal.prompt)
        self.assertIn("does not grant permission", proposal.prompt)
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0][0], "GET")
        self.assertEqual(session.calls[0][1], PROJECTS_URL)

    def test_confirmation_cancel_sends_no_request(self):
        proposal = WorkspaceActivationProposal(
            confirmation_id="confirm-1",
            project=project_info(),
            prompt="Confirm?",
        )
        confirmation = proposal.confirm(False)
        client, session = client_with()
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.activate_project(PROJECT_ID, confirmation=confirmation)
        self.assertEqual(session.calls, [])
        with self.assertRaises(SaarthiValidationError):
            proposal.confirm("yes")

    def test_activation_confirmation_cannot_be_reused(self):
        project = project_payload()
        confirmation = approved_confirmation(project)
        client, session = client_with(
            [
                FakeResponse(payload=activation_payload(project)),
                FakeResponse(payload=activation_payload(project)),
            ]
        )

        client.activate_project(PROJECT_ID, confirmation=confirmation)
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.activate_project(PROJECT_ID, confirmation=confirmation)

        self.assertEqual(len(session.calls), 1)

    def test_workspace_open_false_is_rejected(self):
        project = project_payload()
        client, session = client_with(
            [
                FakeResponse(
                    payload=activation_payload(
                        project,
                        workspace={
                            "open": False,
                            "message": "The workspace folder is missing.",
                        },
                    )
                )
            ]
        )

        with self.assertRaises(SaarthiWorkspaceActivationError) as raised:
            client.activate_project(
                PROJECT_ID, confirmation=approved_confirmation(project)
            )

        self.assertEqual(raised.exception.category, "workspace_not_open")
        self.assertIn("did not open", str(raised.exception))
        self.assertIn("folder is missing", str(raised.exception))
        self.assertEqual(len(session.calls), 1)

    def test_http_200_with_invalid_activation_response_is_rejected(self):
        project = project_payload()
        valid = activation_payload(project, open_value=True)
        cases = []

        missing_workspace = dict(valid)
        missing_workspace.pop("workspace")
        cases.append(("missing_workspace", missing_workspace))

        cases.append(("workspace_not_object", {**valid, "workspace": "open"}))
        cases.append(
            ("open_not_bool", activation_payload(project, workspace={"open": "yes"}))
        )
        cases.append(
            (
                "open_true_missing_details",
                activation_payload(project, workspace={"open": True, "name": "ws"}),
            )
        )
        cases.append(("not_ok", {**valid, "ok": False}))
        cases.append(("wrong_id", {**valid, "id": PROJECT_ID_2}))
        cases.append(("wrong_name", {**valid, "name": "Changed"}))
        cases.append(("wrong_folder", {**valid, "folder": "/work/other"}))

        for label, payload in cases:
            with self.subTest(case=label):
                client, session = client_with([FakeResponse(payload=payload)])
                with self.assertRaises(SaarthiInvalidResponseError):
                    client.activate_project(
                        PROJECT_ID, confirmation=approved_confirmation(project)
                    )
                self.assertEqual(len(session.calls), 1)

    def test_project_not_found_http_and_listing_cases(self):
        project = project_payload(PROJECT_ID_2, "Beta", "/work/beta")
        client, session = client_with(
            [FakeResponse(status_code=404, payload={"error": "No such project."})]
        )
        with self.assertRaises(SaarthiNotFoundError) as raised:
            client.activate_project(
                PROJECT_ID, confirmation=approved_confirmation()
            )
        self.assertEqual(raised.exception.category, "not_found")
        self.assertEqual(raised.exception.status, 404)
        self.assertIn("No such project.", str(raised.exception))
        self.assertEqual(len(session.calls), 1)

        client2, session2 = client_with(
            [FakeResponse(payload=list_payload([project]))]
        )
        with self.assertRaises(SaarthiNotFoundError):
            client2.prepare_workspace_activation(PROJECT_ID)
        self.assertEqual(len(session2.calls), 1)
        self.assertEqual(session2.calls[0][0], "GET")

    def test_activation_authentication_and_permission_failures(self):
        cases = [
            (401, SaarthiAuthenticationError, "authentication"),
            (403, SaarthiForbiddenError, "forbidden"),
        ]
        for status, exception_type, category in cases:
            with self.subTest(status=status):
                payload = {
                    "error": {
                        "code": "unauthorized" if status == 401 else "forbidden",
                        "message": "Access refused.",
                    }
                }
                client, session = client_with(
                    [FakeResponse(status_code=status, payload=payload)]
                )
                with self.assertRaises(exception_type) as raised:
                    client.activate_project(
                        PROJECT_ID, confirmation=approved_confirmation()
                    )
                self.assertEqual(raised.exception.category, category)
                self.assertEqual(len(session.calls), 1)

    def test_activation_timeout_sends_no_retry(self):
        client, session = client_with(error=requests.exceptions.Timeout("slow"))

        with self.assertRaises(SaarthiTimeoutError):
            client.activate_project(
                PROJECT_ID, confirmation=approved_confirmation()
            )

        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0][0], "POST")
        self.assertEqual(session.calls[0][1], ACTIVATE_URL)

    def test_activation_rate_limit_and_busy_preserve_retry_after(self):
        cases = [
            (429, SaarthiRateLimitError, 9),
            (503, SaarthiServerError, 3),
        ]
        for status, exception_type, expected in cases:
            with self.subTest(status=status):
                payload = {"error": {"code": "busy", "message": "Retry later."}}
                client, session = client_with(
                    [
                        FakeResponse(
                            status_code=status,
                            payload=payload,
                            headers={"Retry-After": str(expected)},
                        )
                    ]
                )
                with self.assertRaises(exception_type) as raised:
                    client.activate_project(
                        PROJECT_ID, confirmation=approved_confirmation()
                    )
                self.assertEqual(raised.exception.retry_after, expected)
                self.assertEqual(len(session.calls), 1)

    def test_activation_error_redacts_server_message_token(self):
        project = project_payload()
        client, _ = client_with(
            [
                FakeResponse(
                    payload=activation_payload(
                        project,
                        workspace={
                            "open": False,
                            "message": f"failed with Bearer {TEST_TOKEN}",
                        },
                    )
                )
            ]
        )
        with self.assertRaises(SaarthiWorkspaceActivationError) as raised:
            client.activate_project(
                PROJECT_ID, confirmation=approved_confirmation(project)
            )
        self.assertNotIn(TEST_TOKEN, str(raised.exception))


class FakeProjectClient:
    def __init__(self):
        project = project_info(project_payload())
        self.project = project
        self.list_result = ProjectList(projects=(project,), active_project_id="")
        self.created = ProjectIdentity(
            id=PROJECT_ID, name="Alpha", folder="/work/alpha", folder_path="/work/alpha"
        )
        self.activation_result = WorkspaceActivationResult(
            project=ProjectIdentity(
                id=project.id,
                name=project.name,
                folder=project.folder,
                folder_path=project.folder_path,
            ),
            workspace_name="alpha-workspace",
            workspace_path="/work/alpha",
        )
        self.lock = threading.Lock()
        self.check_calls = 0
        self.list_calls = 0
        self.create_calls = []
        self.activate_calls = []
        self.prepare_calls = []
        self.method_threads = []
        self.closed = False
        self.delays = {}
        self.errors = {}
        self.blocked_operation = None
        self.started = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def _enter(self, name):
        with self.lock:
            self.method_threads.append((name, threading.current_thread().ident, threading.current_thread().name))
        if self.blocked_operation == name:
            self.started.set()
            self.release.wait(timeout=2.0)
        delay = self.delays.get(name, 0)
        if delay:
            time.sleep(delay)

    def _maybe_raise(self, name):
        error = self.errors.get(name)
        if error is not None:
            raise error

    def check_connection(self):
        self._enter("check_connection")
        with self.lock:
            self.check_calls += 1
        self._maybe_raise("check_connection")
        return ConnectionStatus(
            reachable=True,
            authenticated=True,
            api_version="1",
            host_id=HOST_ID,
            product="Sarthi Studio",
            development_tasks_available=True,
        )

    def list_projects(self):
        self._enter("list_projects")
        with self.lock:
            self.list_calls += 1
        self._maybe_raise("list_projects")
        return self.list_result

    def create_project(self, name, folder=""):
        self._enter("create_project")
        with self.lock:
            self.create_calls.append((name, folder))
        self._maybe_raise("create_project")
        return self.created

    def prepare_workspace_activation(self, project_id):
        self._enter("prepare_workspace_activation")
        with self.lock:
            self.prepare_calls.append(project_id)
        self._maybe_raise("prepare_workspace_activation")
        if project_id != self.project.id:
            raise SaarthiNotFoundError("No Saarthi project was found with the requested ID.")
        return WorkspaceActivationProposal(
            confirmation_id="confirm-test-1",
            project=self.project,
            prompt=(
                f'Activate Saarthi Studio project "{self.project.name}" '
                f"(ID: {self.project.id})?\nWorkspace folder: {self.project.folder}\n"
                "Confirm only if you want to activate this exact project."
            ),
        )

    def activate_project(self, project_id, *, confirmation=None):
        self._enter("activate_project")
        with self.lock:
            self.activate_calls.append((project_id, confirmation))
        self._maybe_raise("activate_project")
        return self.activation_result

    def close(self):
        self.closed = True


class WorkerProjectTests(unittest.TestCase):
    def setUp(self):
        # Isolated store and journal: tests must not read or write the user's
        # real runtime records in memory/.
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store_path = Path(self.temp.name) / "saarthi_runs.json"

    def start_worker(self, client, poll_interval=1.0):
        worker = SaarthiConnectionWorker(
            enabled_config(poll_interval=poll_interval),
            events=queue.Queue(),
            client=client,
            run_store=RunMonitorStore(path=self.store_path),
        )
        self.addCleanup(lambda: worker.stop(timeout=2.0))
        self.assertTrue(worker.start())
        return worker

    def test_project_list_event_delivery(self):
        client = FakeProjectClient()
        worker = self.start_worker(client)

        self.assertTrue(worker.list_projects())
        event = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_PROJECTS
        )

        self.assertTrue(event["ok"])
        self.assertEqual(event["active"], "")
        self.assertEqual(event["projects"][0]["id"], PROJECT_ID)
        self.assertEqual(event["projects"][0]["name"], "Alpha")
        self.assertEqual(client.list_calls, 1)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_project_creation_event_delivery(self):
        client = FakeProjectClient()
        worker = self.start_worker(client)

        self.assertTrue(worker.create_project("Alpha", "/work/alpha"))
        event = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_PROJECT_CREATED
        )

        self.assertTrue(event["ok"])
        self.assertFalse(event["activated"])
        self.assertEqual(event["project"]["id"], PROJECT_ID)
        self.assertEqual(event["project"]["name"], "Alpha")
        self.assertEqual(client.create_calls, [("Alpha", "/work/alpha")])
        self.assertEqual(client.activate_calls, [])
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_requires_confirmation_and_respects_cancellation(self):
        client = FakeProjectClient()
        worker = self.start_worker(client)

        self.assertTrue(worker.request_activation(PROJECT_ID))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_ACTIVATION_CONFIRMATION,
        )
        self.assertTrue(prompt["requires_confirmation"])
        self.assertEqual(prompt["project"]["id"], PROJECT_ID)
        self.assertIn("Alpha", prompt["prompt"])
        self.assertIn(PROJECT_ID, prompt["prompt"])
        self.assertEqual(client.activate_calls, [])
        self.assertEqual(client.prepare_calls, [PROJECT_ID])

        self.assertTrue(worker.confirm_activation(prompt["confirmation_id"], False))
        cancelled = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_ACTIVATION_CANCELLED
        )
        self.assertTrue(cancelled["cancelled"])
        self.assertFalse(cancelled["activated"])
        self.assertEqual(cancelled["project"]["id"], PROJECT_ID)
        self.assertEqual(client.activate_calls, [])
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_activation_success_event_has_verified_workspace(self):
        client = FakeProjectClient()
        worker = self.start_worker(client)

        self.assertTrue(worker.request_activation(PROJECT_ID))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_ACTIVATION_CONFIRMATION,
        )
        self.assertTrue(worker.confirm_activation(prompt["confirmation_id"], True))
        event = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_ACTIVATION
        )

        self.assertTrue(event["ok"])
        self.assertTrue(event["activated"])
        self.assertTrue(event["workspace_open"])
        self.assertEqual(event["project_id"], PROJECT_ID)
        self.assertEqual(event["project"]["id"], PROJECT_ID)
        self.assertEqual(event["workspace"]["open"], True)
        self.assertEqual(event["workspace"]["name"], "alpha-workspace")
        self.assertEqual(len(client.activate_calls), 1)
        project_id, confirmation = client.activate_calls[0]
        self.assertEqual(project_id, PROJECT_ID)
        self.assertIsInstance(confirmation, WorkspaceActivationConfirmation)
        self.assertTrue(confirmation.approved)
        self.assertEqual(confirmation.project.id, PROJECT_ID)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_rejects_confirmation_without_matching_prompt(self):
        client = FakeProjectClient()
        worker = self.start_worker(client)

        self.assertTrue(worker.confirm_activation("unknown-id", True))
        event = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_ERROR
        )
        self.assertEqual(event["operation"], "activate_project")
        self.assertFalse(event["ambiguous"])
        self.assertEqual(event["error"]["category"], "validation")
        self.assertEqual(client.activate_calls, [])
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_missing_project_reports_not_found(self):
        client = FakeProjectClient()
        worker = self.start_worker(client)

        self.assertTrue(worker.request_activation(PROJECT_ID_2))
        event = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_ERROR
        )
        self.assertEqual(event["operation"], "prepare_activation")
        self.assertEqual(event["error"]["category"], "not_found")
        self.assertEqual(client.activate_calls, [])
        self.assertTrue(worker.stop(timeout=2.0))

    def test_duplicate_create_and_activation_requests_are_prevented(self):
        client = FakeProjectClient()
        client.delays["create_project"] = 0.25
        worker = self.start_worker(client)

        self.assertTrue(worker.create_project("Alpha", "/work/alpha"))
        self.assertFalse(worker.create_project("Alpha", "/work/alpha"))
        event = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_PROJECT_CREATED
        )
        self.assertTrue(event["ok"])
        self.assertEqual(len(client.create_calls), 1)

        client.delays["activate_project"] = 0.25
        self.assertTrue(worker.request_activation(PROJECT_ID))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_ACTIVATION_CONFIRMATION,
        )
        self.assertTrue(worker.confirm_activation(prompt["confirmation_id"], True))
        self.assertFalse(worker.confirm_activation(prompt["confirmation_id"], True))
        wait_for_event(worker.events, lambda item: item.get("type") == EVENT_ACTIVATION)
        self.assertEqual(len(client.activate_calls), 1)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_duplicate_list_requests_are_prevented(self):
        client = FakeProjectClient()
        client.delays["list_projects"] = 0.25
        worker = self.start_worker(client)

        self.assertTrue(worker.list_projects())
        self.assertFalse(worker.list_projects())
        wait_for_event(worker.events, lambda item: item.get("type") == EVENT_PROJECTS)
        self.assertEqual(client.list_calls, 1)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_operation_shutdown_is_safe_and_silent(self):
        client = FakeProjectClient()
        client.blocked_operation = "list_projects"
        client.release.clear()
        worker = self.start_worker(client)

        self.assertTrue(worker.list_projects())
        self.assertTrue(client.started.wait(timeout=2.0))
        self.assertFalse(worker.stop(timeout=0.05))
        client.release.set()
        self.assertTrue(worker.stop(timeout=2.0))
        self.assertFalse(worker.start())
        self.assertFalse(worker.list_projects())
        self.assertTrue(client.closed)
        events = []
        while True:
            try:
                events.append(worker.events.get_nowait())
            except queue.Empty:
                break
        self.assertFalse(
            any(event.get("type") == EVENT_PROJECTS for event in events)
        )

    def test_worker_reports_offline_auth_and_malformed_errors(self):
        cases = [
            (
                SaarthiConnectionError("Could not connect to Saarthi host."),
                "connection_refused",
            ),
            (
                SaarthiAuthenticationError("Saarthi host returned HTTP 401."),
                "authentication",
            ),
            (
                SaarthiInvalidResponseError("Saarthi host returned malformed JSON."),
                "invalid_response",
            ),
        ]
        for error, category in cases:
            with self.subTest(category=category):
                client = FakeProjectClient()
                client.errors["list_projects"] = error
                worker = self.start_worker(client)
                self.assertTrue(worker.list_projects())
                event = wait_for_event(
                    worker.events, lambda item: item.get("type") == EVENT_ERROR
                )
                self.assertEqual(event["operation"], "list_projects")
                self.assertEqual(event["error"]["category"], category)
                self.assertFalse(event["ambiguous"])
                self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_creation_timeout_is_ambiguous_and_not_retried(self):
        client = FakeProjectClient()
        client.errors["create_project"] = SaarthiTimeoutError(
            "Saarthi host request timed out."
        )
        worker = self.start_worker(client)

        self.assertTrue(worker.create_project("Alpha", "/work/alpha"))
        event = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_ERROR
        )
        self.assertEqual(event["operation"], "create_project")
        self.assertEqual(event["error"]["category"], "timeout")
        self.assertTrue(event["ambiguous"])
        self.assertIn("unknown", event["error"]["message"].lower())
        self.assertIn("Inspect Saarthi Studio", event["error"]["message"])
        time.sleep(0.1)
        self.assertEqual(len(client.create_calls), 1)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_activation_timeout_is_ambiguous_and_not_retried(self):
        client = FakeProjectClient()
        client.errors["activate_project"] = SaarthiTimeoutError(
            "Saarthi host request timed out."
        )
        worker = self.start_worker(client)

        self.assertTrue(worker.request_activation(PROJECT_ID))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_ACTIVATION_CONFIRMATION,
        )
        self.assertTrue(worker.confirm_activation(prompt["confirmation_id"], True))
        event = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_ERROR
        )
        self.assertEqual(event["operation"], "activate_project")
        self.assertEqual(event["error"]["category"], "timeout")
        self.assertTrue(event["ambiguous"])
        self.assertIn("unknown", event["error"]["message"].lower())
        self.assertIn("Inspect Saarthi Studio", event["error"]["message"])
        time.sleep(0.1)
        self.assertEqual(len(client.activate_calls), 1)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_activation_open_false_and_invalid_response_errors(self):
        for error, expected_category, ambiguous in (
            (
                SaarthiWorkspaceActivationError(
                    "Saarthi reported that the workspace did not open.",
                    status=200,
                ),
                "workspace_not_open",
                False,
            ),
            (
                SaarthiInvalidResponseError(
                    "Saarthi host activation response has an invalid workspace.open value."
                ),
                "invalid_response",
                True,
            ),
        ):
            with self.subTest(category=expected_category):
                client = FakeProjectClient()
                client.errors["activate_project"] = error
                worker = self.start_worker(client)
                self.assertTrue(worker.request_activation(PROJECT_ID))
                prompt = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_ACTIVATION_CONFIRMATION,
                )
                self.assertTrue(
                    worker.confirm_activation(prompt["confirmation_id"], True)
                )
                event = wait_for_event(
                    worker.events, lambda item: item.get("type") == EVENT_ERROR
                )
                self.assertEqual(event["operation"], "activate_project")
                self.assertEqual(event["error"]["category"], expected_category)
                self.assertEqual(event["ambiguous"], ambiguous)
                if ambiguous:
                    self.assertIn("unknown", event["error"]["message"].lower())
                self.assertEqual(len(client.activate_calls), 1)
                self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_redacts_token_from_project_errors(self):
        client = FakeProjectClient()
        client.errors["list_projects"] = SaarthiConnectionError(
            f"failed with Bearer {TEST_TOKEN}"
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.list_projects())
        event = wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_ERROR
        )
        self.assertNotIn(TEST_TOKEN, json.dumps(event, default=str))
        self.assertTrue(worker.stop(timeout=2.0))

    def test_operations_run_on_worker_thread_not_ui_thread(self):
        main_ident = threading.main_thread().ident
        client = FakeProjectClient()
        worker = self.start_worker(client)

        self.assertTrue(worker.list_projects())
        wait_for_event(worker.events, lambda item: item.get("type") == EVENT_PROJECTS)
        self.assertTrue(worker.create_project("Alpha", "/work/alpha"))
        wait_for_event(
            worker.events, lambda item: item.get("type") == EVENT_PROJECT_CREATED
        )
        self.assertTrue(worker.request_activation(PROJECT_ID))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_ACTIVATION_CONFIRMATION,
        )
        self.assertTrue(worker.confirm_activation(prompt["confirmation_id"], True))
        wait_for_event(worker.events, lambda item: item.get("type") == EVENT_ACTIVATION)

        for name, ident, thread_name in client.method_threads:
            with self.subTest(method=name):
                self.assertNotEqual(ident, main_ident)
                self.assertEqual(thread_name, "saarthi-connection")
        self.assertTrue(worker.stop(timeout=2.0))

    def test_qt_ui_thread_stays_responsive_during_slow_project_list(self):
        try:
            from PySide6.QtCore import QEventLoop, QTimer
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PySide6 is not installed")

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        client = FakeProjectClient()
        client.delays["list_projects"] = 0.4
        worker = self.start_worker(client)
        fired = []
        self.assertTrue(worker.list_projects())
        QTimer.singleShot(40, lambda: fired.append("timer"))
        loop = QEventLoop()
        QTimer.singleShot(140, loop.quit)
        loop.exec()

        self.assertEqual(fired, ["timer"])
        self.assertTrue(worker.running)
        wait_for_event(worker.events, lambda item: item.get("type") == EVENT_PROJECTS)
        self.assertTrue(worker.stop(timeout=2.0))


class RealLoopbackProjectHttpsTests(unittest.TestCase):
    """Real TLS loopback server test for project endpoints (mock host)."""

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

    def test_real_https_project_list_create_and_confirmed_activation(self):
        alpha = project_payload(PROJECT_ID, "Alpha", "/work/alpha")
        beta = project_payload(PROJECT_ID_2, "Beta", "/work/beta")
        seen = []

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
                if self.headers.get("Authorization") != f"Bearer {TEST_TOKEN}":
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
                seen.append(("GET", self.path, None))
                if not self._authorized():
                    return
                if self.path == PROJECTS_PATH:
                    self._send_json(200, list_payload([alpha], active=""))
                else:
                    self._send_json(404, {"error": "No such project."})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b"{}"
                body = json.loads(raw.decode("utf-8"))
                seen.append(("POST", self.path, body))
                if not self._authorized():
                    return
                if self.path == PROJECTS_PATH:
                    if body.get("name") != "Beta" or body.get("folder") != "/work/beta":
                        self._send_json(400, {"error": "bad project"})
                        return
                    self._send_json(201, created_payload(beta))
                elif self.path == f"{PROJECTS_PATH}/{PROJECT_ID}/activate":
                    if body != {}:
                        self._send_json(400, {"error": "bad activation body"})
                        return
                    self._send_json(200, activation_payload(alpha, open_value=True))
                else:
                    self._send_json(404, {"error": "No such project."})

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

        config = SaarthiConfig(
            enabled=True,
            base_url=f"https://127.0.0.1:{port}",
            host_token=TEST_TOKEN,
            ca_cert_path=self.cert,
        )
        with SaarthiClient(config) as client:
            listed = client.list_projects()
            self.assertEqual([item.id for item in listed.projects], [PROJECT_ID])

            created = client.create_project("Beta", "/work/beta")
            self.assertEqual(created.id, PROJECT_ID_2)
            self.assertEqual(created.name, "Beta")

            proposal = client.prepare_workspace_activation(PROJECT_ID)
            self.assertIn(PROJECT_ID, proposal.prompt)
            result = client.activate_project(
                PROJECT_ID, confirmation=proposal.confirm(True)
            )
            self.assertTrue(result.activated)
            self.assertTrue(result.workspace_open)
            self.assertEqual(result.workspace_name, "alpha-workspace")

        self.assertEqual(
            seen,
            [
                ("GET", PROJECTS_PATH, None),
                ("POST", PROJECTS_PATH, {"name": "Beta", "folder": "/work/beta"}),
                ("GET", PROJECTS_PATH, None),
                ("POST", f"{PROJECTS_PATH}/{PROJECT_ID}/activate", {}),
            ],
        )

        bad_config = SaarthiConfig(
            enabled=True,
            base_url=f"https://127.0.0.1:{port}",
            host_token="wrong-token",
            ca_cert_path=self.cert,
        )
        with SaarthiClient(bad_config) as client:
            with self.assertRaises(SaarthiAuthenticationError) as raised:
                client.list_projects()
            self.assertEqual(raised.exception.status, 401)


if __name__ == "__main__":
    unittest.main()

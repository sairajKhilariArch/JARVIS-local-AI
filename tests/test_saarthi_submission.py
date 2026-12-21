"""Phase 3.3 Saarthi Studio development task submission tests.

Most HTTP calls are mocked. Two loopback HTTPS tests use a throwaway OpenSSL
certificate and a local mock host; no live Saarthi Studio instance is contacted.
"""

import json
import os
import queue
import shutil
import socket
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
    EVENT_SUBMISSION_CANCELLED,
    EVENT_SUBMISSION_CONFIRMATION,
    EVENT_SUBMISSION_FAILED,
    EVENT_SUBMISSION_STARTED,
    EVENT_SUBMISSION_SUCCEEDED,
    EVENT_SUBMISSION_UNKNOWN,
    MAX_TASK_DESCRIPTION_LENGTH,
    PROJECTS_PATH,
    RUNS_PATH,
    RUN_STATUSES,
    TASK_PERMISSIONS,
    ProjectIdentity,
    ProjectInfo,
    ProjectList,
    RunList,
    RunRecord,
    SaarthiAuthenticationError,
    SaarthiClient,
    SaarthiConfig,
    SaarthiConfirmationRequiredError,
    SaarthiConnectionWorker,
    SaarthiForbiddenError,
    SaarthiInvalidResponseError,
    SaarthiNotFoundError,
    SaarthiProjectContextError,
    SaarthiRateLimitError,
    SaarthiServerError,
    SaarthiSubmissionOutcomeUnknownError,
    SaarthiSubmissionRejectedError,
    SaarthiTLSError,
    SaarthiTimeoutError,
    SaarthiValidationError,
    SaarthiWorkspaceNotOpenError,
    TaskPermissions,
    TaskSubmissionConfirmation,
    TaskSubmissionProposal,
    TaskSubmissionResult,
)

TEST_TOKEN = "unit-test-host-token-not-a-real-secret"
HOST_ID = "11111111-1111-4111-8111-111111111111"
PROJECT_ID = "22222222-2222-4222-8222-222222222222"
PROJECT_ID_2 = "33333333-3333-4333-8333-333333333333"
RUN_ID = "44444444-4444-4444-8444-444444444444"
RUN_ID_2 = "55555555-5555-4555-8555-555555555555"
RUN_ID_3 = "66666666-6666-4666-8666-666666666666"
BASE_URL = "https://127.0.0.1:8766"
PROJECTS_URL = f"{BASE_URL}{PROJECTS_PATH}"
RUNS_URL = f"{BASE_URL}{RUNS_PATH}"
TASK = "Add a /health endpoint and a small test for it."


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
        "thinking": "",
        "model": "",
        "token_budget": 0,
    }


def list_payload(projects, active=""):
    return {"ok": True, "active": active, "projects": list(projects)}


def active_projects(projects=None, active=PROJECT_ID):
    projects = projects if projects is not None else [project_payload()]
    return list_payload(projects, active=active)


def run_start_payload(
    run_id=RUN_ID, status="queued", queue_position=1, project_id=None
):
    run = {"id": run_id, "status": status, "queuePosition": queue_position}
    if project_id is not None:
        run["projectId"] = project_id
    return {"ok": True, "run": run}


def run_record_payload(
    run_id=RUN_ID,
    project_id=PROJECT_ID,
    goal=TASK,
    status="queued",
    created_at=None,
    allow_writes=False,
    allow_commands=False,
    auto_approve=False,
    allow_mcp=False,
    queue_position=None,
):
    return {
        "id": run_id,
        "projectId": project_id,
        "goal": goal,
        "status": status,
        "createdAt": time.time() if created_at is None else created_at,
        "allowWrites": allow_writes,
        "allowCommands": allow_commands,
        "autoApprove": auto_approve,
        "allowMcp": allow_mcp,
        "queuePosition": queue_position,
    }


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


def prepare(client, description=TASK, project_id=PROJECT_ID):
    return client.prepare_task_submission(project_id, description)


def post_calls(session):
    return [call for call in session.calls if call[0] == "POST"]


def get_calls(session):
    return [call for call in session.calls if call[0] == "GET"]


def project_info():
    return ProjectInfo(
        id=PROJECT_ID,
        name="Alpha",
        folder="/work/alpha",
        folder_path="/work/alpha",
        created_at=100.0,
        updated_at=200.0,
        archived=False,
        archived_at=None,
        thinking="",
        model="",
        token_budget=0,
    )


def manual_confirmation(
    approved=True,
    project=None,
    description=TASK,
    confirmation_id="confirm-1",
    permissions=None,
):
    return TaskSubmissionConfirmation(
        confirmation_id=confirmation_id,
        project=project or project_info(),
        task_description=description,
        permissions=permissions or TASK_PERMISSIONS,
        approved=approved,
    )


class TaskValidationTests(unittest.TestCase):
    def test_empty_whitespace_non_string_and_control_descriptions_rejected(self):
        cases = ["", "   \n\t ", None, 123, ["task"], "bad\x00task", "bad\x07task"]
        for description in cases:
            with self.subTest(description=repr(description)):
                client, session = client_with()
                with self.assertRaises(SaarthiValidationError):
                    client.prepare_task_submission(PROJECT_ID, description)
                self.assertEqual(session.calls, [])

    def test_oversized_description_rejected_and_limit_accepted(self):
        client, session = client_with()
        with self.assertRaises(SaarthiValidationError):
            client.prepare_task_submission(
                PROJECT_ID, "x" * (MAX_TASK_DESCRIPTION_LENGTH + 1)
            )
        self.assertEqual(session.calls, [])

        long_description = "x" * MAX_TASK_DESCRIPTION_LENGTH
        client2, session2 = client_with([FakeResponse(payload=active_projects())])
        proposal = client2.prepare_task_submission(PROJECT_ID, long_description)
        self.assertEqual(proposal.task_description, long_description)
        self.assertEqual(len(get_calls(session2)), 1)

    def test_missing_project_identity_is_rejected_before_any_request(self):
        for project_id in (None, "", "   ", 123, False, "../escape"):
            with self.subTest(project_id=project_id):
                client, session = client_with()
                with self.assertRaises(SaarthiValidationError):
                    client.prepare_task_submission(project_id, TASK)
                self.assertEqual(session.calls, [])

        client, session = client_with()
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.submit_development_task(PROJECT_ID, TASK)
        self.assertEqual(session.calls, [])

    def test_invalid_project_and_workspace_context_is_rejected_without_post(self):
        cases = [
            (
                "unknown",
                active_projects([project_payload(PROJECT_ID_2, "Beta")]),
                PROJECT_ID,
                SaarthiNotFoundError,
                "not_found",
            ),
            (
                "archived",
                active_projects([project_payload(archived=True)]),
                PROJECT_ID,
                SaarthiProjectContextError,
                "invalid_project_context",
            ),
            (
                "no_active_project",
                active_projects([project_payload()], active=""),
                PROJECT_ID,
                SaarthiProjectContextError,
                "invalid_project_context",
            ),
            (
                "different_active_project",
                active_projects(
                    [project_payload(), project_payload(PROJECT_ID_2, "Beta", "/work/beta")],
                    active=PROJECT_ID_2,
                ),
                PROJECT_ID,
                SaarthiProjectContextError,
                "invalid_project_context",
            ),
            (
                "no_workspace_folder",
                active_projects([project_payload(folder="")]),
                PROJECT_ID,
                SaarthiWorkspaceNotOpenError,
                "workspace_not_open",
            ),
        ]
        for label, payload, project_id, error_type, category in cases:
            with self.subTest(case=label):
                client, session = client_with([FakeResponse(payload=payload)])
                with self.assertRaises(error_type) as raised:
                    client.prepare_task_submission(project_id, TASK)
                self.assertEqual(raised.exception.category, category)
                self.assertEqual(post_calls(session), [])
                self.assertEqual(len(get_calls(session)), 1)

    def test_submission_revalidates_project_and_workspace_context_before_post(self):
        cases = [
            (
                "inactive",
                active_projects([project_payload()], active=""),
                SaarthiProjectContextError,
            ),
            (
                "archived",
                active_projects([project_payload(archived=True)]),
                SaarthiProjectContextError,
            ),
            (
                "renamed",
                active_projects([project_payload(name="Changed")]),
                SaarthiProjectContextError,
            ),
        ]
        for label, second_payload, error_type in cases:
            with self.subTest(case=label):
                client, session = client_with(
                    [
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=second_payload),
                    ]
                )
                proposal = prepare(client)
                with self.assertRaises(error_type):
                    client.submit_development_task(
                        PROJECT_ID, TASK, confirmation=proposal.confirm(True)
                    )
                self.assertEqual(post_calls(session), [])
                self.assertEqual(len(get_calls(session)), 2)

        empty_project = ProjectInfo(
            id=PROJECT_ID,
            name="Alpha",
            folder="",
            folder_path="",
            created_at=100.0,
            updated_at=200.0,
            archived=False,
            archived_at=None,
            thinking="",
            model="",
            token_budget=0,
        )
        client, session = client_with(
            [FakeResponse(payload=active_projects([project_payload(folder="")]))]
        )
        with self.assertRaises(SaarthiWorkspaceNotOpenError):
            client.submit_development_task(
                PROJECT_ID,
                TASK,
                confirmation=manual_confirmation(project=empty_project),
            )
        self.assertEqual(post_calls(session), [])
        self.assertEqual(len(get_calls(session)), 1)

    def test_correct_request_schema_and_trimmed_description(self):
        description = "  Fix the build.\nKeep tests passing.  "
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=run_start_payload()),
            ]
        )
        proposal = prepare(client, description)
        self.assertEqual(
            proposal.task_description, "Fix the build.\nKeep tests passing."
        )
        result = client.submit_development_task(
            PROJECT_ID, proposal.task_description, confirmation=proposal.confirm(True)
        )
        self.assertEqual(result.run_id, RUN_ID)
        calls = post_calls(session)
        self.assertEqual(len(calls), 1)
        method, url, kwargs = calls[0]
        self.assertEqual(url, RUNS_URL)
        self.assertEqual(
            kwargs["json"],
            {
                "goal": "Fix the build.\nKeep tests passing.",
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )
        self.assertEqual(
            set(kwargs["json"]),
            {"goal", "allowWrites", "allowCommands", "autoApprove", "allowMcp"},
        )
        config = enabled_config()
        self.assertEqual(
            kwargs["timeout"], (config.connection_timeout, config.read_timeout)
        )
        self.assertFalse(kwargs["allow_redirects"])
        self.assertIn("Authorization", kwargs["headers"])


class TaskConfirmationTests(unittest.TestCase):
    def test_confirmation_required_before_post(self):
        client, session = client_with(
            [FakeResponse(payload=active_projects())]
        )
        proposal = prepare(client)
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.submit_development_task(PROJECT_ID, TASK)
        self.assertEqual(post_calls(session), [])
        self.assertEqual(len(get_calls(session)), 1)

    def test_cancelled_confirmation_sends_no_request_at_all(self):
        client, session = client_with(
            [FakeResponse(payload=active_projects())]
        )
        proposal = prepare(client)
        cancelled = proposal.confirm(False)
        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.submit_development_task(PROJECT_ID, TASK, confirmation=cancelled)
        self.assertEqual(post_calls(session), [])
        self.assertEqual(len(session.calls), 1)

    def test_prompt_shows_project_identity_task_permissions_and_run_effect(self):
        description = "Line one\nLine two: add tests and docs."
        client, session = client_with(
            [FakeResponse(payload=active_projects())]
        )
        proposal = prepare(client, description)
        prompt = proposal.prompt
        self.assertIn("Alpha", prompt)
        self.assertIn(PROJECT_ID, prompt)
        self.assertIn("/work/alpha", prompt)
        self.assertIn(description, prompt)
        self.assertIn("allowWrites: false", prompt)
        self.assertIn("allowCommands: false", prompt)
        self.assertIn("autoApprove: false", prompt)
        self.assertIn("allowMcp: false", prompt)
        self.assertIn("development agent run", prompt)
        self.assertIn("does not grant permission", prompt)
        self.assertIn("approval mechanism", prompt)
        self.assertNotIn(TEST_TOKEN, prompt)
        self.assertEqual(post_calls(session), [])
        self.assertEqual(len(get_calls(session)), 1)

    def test_prompt_redacts_token_from_task_description(self):
        description = f"Please inspect {TEST_TOKEN} safely."
        client, session = client_with(
            [FakeResponse(payload=active_projects())]
        )
        proposal = prepare(client, description)
        self.assertNotIn(TEST_TOKEN, proposal.prompt)
        self.assertIn("[redacted]", proposal.prompt)

    def test_confirmation_accepted_sends_exactly_one_post_and_cannot_be_reused(self):
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=run_start_payload()),
            ]
        )
        proposal = prepare(client)
        confirmation = proposal.confirm(True)
        result = client.submit_development_task(
            PROJECT_ID, TASK, confirmation=confirmation
        )
        self.assertEqual(result.run_id, RUN_ID)
        self.assertEqual(len(post_calls(session)), 1)

        with self.assertRaises(SaarthiConfirmationRequiredError):
            client.submit_development_task(
                PROJECT_ID, TASK, confirmation=confirmation
            )
        self.assertEqual(len(post_calls(session)), 1)

    def test_mismatched_confirmation_project_task_or_permissions_sends_no_post(self):
        cases = [
            TaskSubmissionConfirmation(
                confirmation_id="c1",
                project=project_info(),
                task_description="Different task",
                permissions=TASK_PERMISSIONS,
                approved=True,
            ),
            TaskSubmissionConfirmation(
                confirmation_id="c2",
                project=ProjectInfo(
                    id=PROJECT_ID_2,
                    name="Beta",
                    folder="/work/beta",
                    folder_path="/work/beta",
                    created_at=100.0,
                    updated_at=200.0,
                    archived=False,
                    archived_at=None,
                    thinking="",
                    model="",
                    token_budget=0,
                ),
                task_description=TASK,
                permissions=TASK_PERMISSIONS,
                approved=True,
            ),
            TaskSubmissionConfirmation(
                confirmation_id="c3",
                project=project_info(),
                task_description=TASK,
                permissions=TaskPermissions(),
                approved=False,
            ),
        ]
        for confirmation in cases:
            with self.subTest(confirmation=confirmation.confirmation_id):
                client, session = client_with(
                    [FakeResponse(payload=active_projects())]
                )
                with self.assertRaises(SaarthiConfirmationRequiredError):
                    client.submit_development_task(
                        PROJECT_ID, TASK, confirmation=confirmation
                    )
                self.assertEqual(post_calls(session), [])
                self.assertEqual(session.calls, [])

    def test_confirmation_is_not_a_permission_escalation(self):
        for field in (
            "allow_writes",
            "allow_commands",
            "auto_approve",
            "allow_mcp",
        ):
            with self.subTest(field=field):
                with self.assertRaises(SaarthiValidationError):
                    TaskPermissions(**{field: True})
        self.assertFalse(TASK_PERMISSIONS.allow_writes)
        self.assertFalse(TASK_PERMISSIONS.allow_commands)
        self.assertFalse(TASK_PERMISSIONS.auto_approve)
        self.assertFalse(TASK_PERMISSIONS.allow_mcp)


class TaskSubmissionTests(unittest.TestCase):
    def test_successful_submission_extracts_run_and_structured_result(self):
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                FakeResponse(
                    payload=run_start_payload(status="queued", queue_position=3)
                ),
            ]
        )
        proposal = prepare(client)
        result = client.submit_development_task(
            PROJECT_ID, TASK, confirmation=proposal.confirm(True)
        )
        self.assertIsInstance(result, TaskSubmissionResult)
        self.assertEqual(result.run_id, RUN_ID)
        self.assertEqual(result.status, "queued")
        self.assertEqual(result.queue_position, 3)
        self.assertFalse(result.adopted_existing)
        self.assertEqual(result.confirmed_by, "post_response")
        data = result.to_dict()
        self.assertEqual(data["run_id"], RUN_ID)
        self.assertEqual(data["status"], "queued")
        self.assertEqual(data["queue_position"], 3)
        self.assertEqual(data["project"]["id"], PROJECT_ID)
        self.assertEqual(data["project"]["name"], "Alpha")
        self.assertEqual(data["task_description"], TASK)
        self.assertEqual(
            data["permissions"],
            {
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )
        self.assertFalse(data["adopted_existing"])
        self.assertFalse(data["possible_existing_submission"])
        self.assertEqual(data["confirmed_by"], "post_response")
        self.assertEqual(len(post_calls(session)), 1)

    def test_all_known_initial_statuses_are_accepted(self):
        self.assertEqual(
            set(RUN_STATUSES),
            {
                "queued",
                "running",
                "awaiting_approval",
                "paused",
                "succeeded",
                "failed",
                "cancelled",
                "interrupted",
            },
        )
        for status in RUN_STATUSES:
            with self.subTest(status=status):
                client, session = client_with(
                    [
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=run_start_payload(status=status)),
                    ]
                )
                proposal = prepare(client)
                result = client.submit_development_task(
                    PROJECT_ID, TASK, confirmation=proposal.confirm(True)
                )
                self.assertEqual(result.status, status)
                self.assertEqual(len(post_calls(session)), 1)

    def test_invalid_run_id_or_malformed_response_is_inspected_not_claimed(self):
        cases = [
            (
                "bad_run_id",
                run_start_payload(run_id="not-a-run-id"),
                "invalid_run_id",
            ),
            (
                "wrong_uuid_version",
                run_start_payload(run_id="44444444-4444-1444-8444-444444444444"),
                "invalid_run_id",
            ),
            (
                "unknown_status",
                run_start_payload(status="thinking"),
                "invalid_payload",
            ),
            (
                "missing_queue_position",
                {"ok": True, "run": {"id": RUN_ID, "status": "queued"}},
                "invalid_payload",
            ),
            ("not_ok", {"ok": False, "run": {"id": RUN_ID}}, "invalid_payload"),
            ("missing_run", {"ok": True}, "invalid_payload"),
        ]
        for label, payload, original_reason in cases:
            with self.subTest(case=label):
                client, session = client_with(
                    [
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=payload),
                        FakeResponse(payload={"runs": []}),
                    ]
                )
                proposal = prepare(client)
                with self.assertRaises(SaarthiSubmissionOutcomeUnknownError) as raised:
                    client.submit_development_task(
                        PROJECT_ID, TASK, confirmation=proposal.confirm(True)
                    )
                self.assertEqual(raised.exception.reason, "no_match")
                self.assertEqual(raised.exception.original_category, "invalid_response")
                self.assertEqual(raised.exception.original_reason, original_reason)
                self.assertIn("Inspect Saarthi Studio", str(raised.exception))
                self.assertEqual(len(post_calls(session)), 1)
                self.assertEqual(len(get_calls(session)), 3)

    def test_malformed_json_response_is_inspected_and_never_claimed(self):
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                FakeResponse(json_error=ValueError("bad json")),
                FakeResponse(payload={"runs": []}),
            ]
        )
        proposal = prepare(client)
        with self.assertRaises(SaarthiSubmissionOutcomeUnknownError) as raised:
            client.submit_development_task(
                PROJECT_ID, TASK, confirmation=proposal.confirm(True)
            )
        self.assertEqual(raised.exception.reason, "no_match")
        self.assertEqual(raised.exception.original_reason, "malformed_json")
        self.assertEqual(len(post_calls(session)), 1)

    def test_run_response_validates_project_association_if_returned(self):
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=run_start_payload(project_id=PROJECT_ID_2)),
                FakeResponse(payload={"runs": []}),
            ]
        )
        proposal = prepare(client)
        with self.assertRaises(SaarthiSubmissionOutcomeUnknownError):
            client.submit_development_task(
                PROJECT_ID, TASK, confirmation=proposal.confirm(True)
            )
        self.assertEqual(len(post_calls(session)), 1)

    def test_server_rejection_returns_structured_rejection_without_get_runs(self):
        for status in (400, 409, 422):
            with self.subTest(status=status):
                error_payload = {
                    "error": {
                        "code": "invalid_request",
                        "message": "The request is malformed or contains invalid fields.",
                        "request_id": "88888888-8888-4888-8888-888888888888",
                    }
                }
                client, session = client_with(
                    [
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=active_projects()),
                        FakeResponse(status_code=status, payload=error_payload),
                    ]
                )
                proposal = prepare(client)
                with self.assertRaises(SaarthiSubmissionRejectedError) as raised:
                    client.submit_development_task(
                        PROJECT_ID, TASK, confirmation=proposal.confirm(True)
                    )
                self.assertEqual(raised.exception.category, "submission_rejected")
                self.assertEqual(raised.exception.status, status)
                self.assertEqual(raised.exception.code, "invalid_request")
                self.assertIn("HTTP", str(raised.exception))
                self.assertEqual(len(post_calls(session)), 1)
                self.assertEqual(len(get_calls(session)), 2)

    def test_authentication_and_permission_failures_are_not_ambiguous(self):
        cases = [
            (401, SaarthiAuthenticationError, "authentication"),
            (403, SaarthiForbiddenError, "forbidden"),
        ]
        for status, exception_type, category in cases:
            with self.subTest(status=status):
                payload = {
                    "error": {
                        "code": "unauthorized" if status == 401 else "forbidden",
                        "message": f"Access refused Bearer {TEST_TOKEN}",
                    }
                }
                client, session = client_with(
                    [
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=active_projects()),
                        FakeResponse(status_code=status, payload=payload),
                    ]
                )
                proposal = prepare(client)
                with self.assertRaises(exception_type) as raised:
                    client.submit_development_task(
                        PROJECT_ID, TASK, confirmation=proposal.confirm(True)
                    )
                self.assertEqual(raised.exception.category, category)
                self.assertNotIn(TEST_TOKEN, str(raised.exception))
                self.assertEqual(len(post_calls(session)), 1)
                self.assertEqual(len(get_calls(session)), 2)

    def test_rate_limit_and_busy_preserve_retry_after_without_get_runs(self):
        cases = [
            (429, SaarthiRateLimitError, "rate_limit", "11"),
            (503, SaarthiServerError, "server", "17"),
        ]
        for status, exception_type, category, retry_after in cases:
            with self.subTest(status=status):
                client, session = client_with(
                    [
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=active_projects()),
                        FakeResponse(
                            status_code=status,
                            payload={"error": {"message": "Try later."}},
                            headers={"Retry-After": retry_after},
                        ),
                    ]
                )
                proposal = prepare(client)
                with self.assertRaises(exception_type) as raised:
                    client.submit_development_task(
                        PROJECT_ID, TASK, confirmation=proposal.confirm(True)
                    )
                self.assertEqual(raised.exception.status, status)
                self.assertEqual(raised.exception.category, category)
                self.assertEqual(raised.exception.retry_after, int(retry_after))
                self.assertEqual(len(post_calls(session)), 1)
                self.assertEqual(len(get_calls(session)), 2)

    def test_timeout_is_reconciled_with_recent_runs_and_not_retried(self):
        for transport_error, original_category in (
            (requests.exceptions.Timeout("slow"), "timeout"),
            (requests.exceptions.ConnectionError("closed"), "connection_refused"),
        ):
            with self.subTest(category=original_category):
                client, session = client_with(
                    [
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=active_projects()),
                        transport_error,
                        FakeResponse(payload={"runs": []}),
                    ]
                )
                proposal = prepare(client)
                with self.assertRaises(SaarthiSubmissionOutcomeUnknownError) as raised:
                    client.submit_development_task(
                        PROJECT_ID, TASK, confirmation=proposal.confirm(True)
                    )
                self.assertEqual(raised.exception.reason, "no_match")
                self.assertEqual(
                    raised.exception.original_category, original_category
                )
                self.assertEqual(len(post_calls(session)), 1)
                self.assertEqual(
                    [call[1] for call in session.calls],
                    [PROJECTS_URL, PROJECTS_URL, RUNS_URL, RUNS_URL],
                )

    def test_server_500_is_reconciled_with_recent_runs(self):
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                FakeResponse(status_code=500, payload={"error": "boom"}),
                FakeResponse(payload={"runs": []}),
            ]
        )
        proposal = prepare(client)
        with self.assertRaises(SaarthiSubmissionOutcomeUnknownError) as raised:
            client.submit_development_task(
                PROJECT_ID, TASK, confirmation=proposal.confirm(True)
            )
        self.assertEqual(raised.exception.original_category, "server")
        self.assertEqual(len(post_calls(session)), 1)

    def test_tls_failure_is_reported_as_tls_and_not_reconciled(self):
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                requests.exceptions.SSLError("certificate verify failed"),
            ]
        )
        with self.assertRaises(SaarthiTLSError) as raised:
            client.submit_development_task(
                PROJECT_ID, TASK, confirmation=manual_confirmation()
            )
        self.assertEqual(raised.exception.category, "tls")
        self.assertEqual(len(post_calls(session)), 1)
        self.assertEqual(len(get_calls(session)), 1)

        client2, session2 = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                requests.exceptions.SSLError("certificate verify failed"),
            ]
        )
        proposal = prepare(client2)
        with self.assertRaises(SaarthiTLSError):
            client2.submit_development_task(
                PROJECT_ID, TASK, confirmation=proposal.confirm(True)
            )
        self.assertEqual(len(post_calls(session2)), 1)
        self.assertEqual(len(get_calls(session2)), 2)


class DuplicateProtectionTests(unittest.TestCase):
    def test_ambiguous_timeout_adopts_exactly_one_matching_recent_run(self):
        created_at = time.time()
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                requests.exceptions.Timeout("slow"),
                FakeResponse(
                    payload={
                        "runs": [
                            run_record_payload(
                                run_id=RUN_ID,
                                created_at=created_at,
                                status="running",
                                queue_position=2,
                            )
                        ]
                    }
                ),
            ]
        )
        proposal = prepare(client)
        result = client.submit_development_task(
            PROJECT_ID, TASK, confirmation=proposal.confirm(True)
        )
        self.assertTrue(result.adopted_existing)
        self.assertEqual(result.confirmed_by, "recent_runs")
        self.assertEqual(result.run_id, RUN_ID)
        self.assertEqual(result.status, "running")
        self.assertEqual(result.queue_position, 2)
        self.assertEqual(len(post_calls(session)), 1)

    def test_multiple_matching_recent_runs_are_reported_as_unknown(self):
        now = time.time()
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                requests.exceptions.Timeout("slow"),
                FakeResponse(
                    payload={
                        "runs": [
                            run_record_payload(
                                run_id=RUN_ID, created_at=now, status="queued"
                            ),
                            run_record_payload(
                                run_id=RUN_ID_2, created_at=now, status="queued"
                            ),
                        ]
                    }
                ),
            ]
        )
        proposal = prepare(client)
        with self.assertRaises(SaarthiSubmissionOutcomeUnknownError) as raised:
            client.submit_development_task(
                PROJECT_ID, TASK, confirmation=proposal.confirm(True)
            )
        self.assertEqual(raised.exception.reason, "multiple_matches")
        self.assertEqual(raised.exception.matching_runs, 2)
        self.assertIn("Inspect Saarthi Studio", str(raised.exception))
        self.assertEqual(len(post_calls(session)), 1)

    def test_no_match_and_inspection_failure_are_reported_as_unknown(self):
        now = time.time()
        no_match_payloads = [
            {"runs": []},
            {"runs": [run_record_payload(created_at=now, project_id=PROJECT_ID_2)]},
            {"runs": [run_record_payload(created_at=now, goal="Different task")]},
            {
                "runs": [
                    run_record_payload(
                        created_at=now,
                        allow_writes=True,
                    )
                ]
            },
            {
                "runs": [
                    run_record_payload(
                        created_at=now,
                        allow_commands=True,
                    )
                ]
            },
            {"runs": [run_record_payload(created_at=now, auto_approve=True)]},
            {"runs": [run_record_payload(created_at=now, allow_mcp=True)]},
            {"runs": [run_record_payload(created_at=now - 600)]},
        ]
        for payload in no_match_payloads:
            with self.subTest(payload=payload):
                client, session = client_with(
                    [
                        FakeResponse(payload=active_projects()),
                        FakeResponse(payload=active_projects()),
                        requests.exceptions.Timeout("slow"),
                        FakeResponse(payload=payload),
                    ]
                )
                proposal = prepare(client)
                with self.assertRaises(
                    SaarthiSubmissionOutcomeUnknownError
                ) as raised:
                    client.submit_development_task(
                        PROJECT_ID, TASK, confirmation=proposal.confirm(True)
                    )
                self.assertEqual(raised.exception.reason, "no_match")
                self.assertEqual(raised.exception.matching_runs, 0)
                self.assertEqual(len(post_calls(session)), 1)

        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                requests.exceptions.Timeout("slow"),
                FakeResponse(status_code=500, payload={"error": "oops"}),
            ]
        )
        proposal = prepare(client)
        with self.assertRaises(SaarthiSubmissionOutcomeUnknownError) as raised:
            client.submit_development_task(
                PROJECT_ID, TASK, confirmation=proposal.confirm(True)
            )
        self.assertEqual(raised.exception.reason, "inspection_failed")
        self.assertEqual(raised.exception.original_category, "timeout")
        self.assertEqual(len(post_calls(session)), 1)

    def test_malformed_run_list_during_inspection_is_unknown_not_submitted(self):
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                requests.exceptions.Timeout("slow"),
                FakeResponse(payload={"runs": [{"id": "bad"}]}),
            ]
        )
        proposal = prepare(client)
        with self.assertRaises(SaarthiSubmissionOutcomeUnknownError) as raised:
            client.submit_development_task(
                PROJECT_ID, TASK, confirmation=proposal.confirm(True)
            )
        self.assertEqual(raised.exception.reason, "inspection_failed")
        self.assertEqual(len(post_calls(session)), 1)

    def test_connection_close_after_post_is_not_retried(self):
        now = time.time()
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                requests.exceptions.ConnectionError("connection aborted"),
                FakeResponse(
                    payload={
                        "runs": [
                            run_record_payload(
                                run_id=RUN_ID_3, created_at=now, status="queued"
                            )
                        ]
                    }
                ),
            ]
        )
        proposal = prepare(client)
        result = client.submit_development_task(
            PROJECT_ID, TASK, confirmation=proposal.confirm(True)
        )
        self.assertTrue(result.adopted_existing)
        self.assertEqual(result.run_id, RUN_ID_3)
        self.assertEqual(len(post_calls(session)), 1)


class PermissionSecurityTests(unittest.TestCase):
    def test_all_permissions_default_false_and_reject_enabling(self):
        self.assertEqual(
            TASK_PERMISSIONS.to_payload(),
            {
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )
        for field in (
            "allow_writes",
            "allow_commands",
            "auto_approve",
            "allow_mcp",
        ):
            with self.subTest(field=field):
                with self.assertRaises(SaarthiValidationError):
                    TaskPermissions(**{field: True})
                with self.assertRaises(SaarthiValidationError):
                    TaskPermissions(**{field: 1})

    def test_awaiting_approval_status_is_preserved_without_auto_approval(self):
        client, session = client_with(
            [
                FakeResponse(payload=active_projects()),
                FakeResponse(payload=active_projects()),
                FakeResponse(
                    payload=run_start_payload(status="awaiting_approval")
                ),
            ]
        )
        proposal = prepare(client)
        result = client.submit_development_task(
            PROJECT_ID, TASK, confirmation=proposal.confirm(True)
        )
        self.assertEqual(result.status, "awaiting_approval")
        self.assertEqual(len(post_calls(session)), 1)
        self.assertEqual(post_calls(session)[0][1], RUNS_URL)
        self.assertEqual(
            post_calls(session)[0][2]["json"],
            {
                "goal": TASK,
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )
        # Only the project GETs and the single run POST were made. No approval
        # endpoint or command endpoint is called.
        self.assertEqual(
            [(call[0], call[1]) for call in session.calls],
            [
                ("GET", PROJECTS_URL),
                ("GET", PROJECTS_URL),
                ("POST", RUNS_URL),
            ],
        )


def wait_for_event(events, predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    seen = []
    while time.monotonic() < deadline:
        remaining = max(0.01, deadline - time.monotonic())
        try:
            event = events.get(timeout=min(0.1, remaining))
        except queue.Empty:
            continue
        seen.append(event)
        if predicate(event):
            return event
    raise AssertionError(f"expected event not seen; saw {seen!r}")


class FakeSubmissionClient:
    def __init__(self):
        self.prepare_calls = []
        self.submit_calls = []
        self.method_threads = []
        self.delays = {}
        self.errors = {}
        self.blocked_operation = None
        self.started = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.lock = threading.Lock()
        self.closed = False
        self.project = project_info()

    def _enter(self, name):
        with self.lock:
            self.method_threads.append(
                (
                    name,
                    threading.current_thread().ident,
                    threading.current_thread().name,
                )
            )
        if self.blocked_operation == name:
            self.started.set()
            self.release.wait(timeout=3.0)
        delay = self.delays.get(name, 0)
        if delay:
            time.sleep(delay)

    def _maybe_raise(self, name):
        error = self.errors.get(name)
        if error is not None:
            raise error

    def prepare_task_submission(self, project_id, task_description):
        self._enter("prepare_task_submission")
        with self.lock:
            self.prepare_calls.append((project_id, task_description))
        self._maybe_raise("prepare_task_submission")
        if project_id != PROJECT_ID:
            raise SaarthiNotFoundError(
                "No Saarthi project was found with the requested ID."
            )
        prompt = (
            f"Submit task to {self.project.name} ({self.project.id})?\n"
            f"Workspace folder: {self.project.folder}\n"
            f"Task description:\n{task_description}\n"
            "allowWrites: false\nallowCommands: false\n"
            "autoApprove: false\nallowMcp: false\n"
            "This creates a development agent run and preserves Saarthi approval."
        )
        return TaskSubmissionProposal(
            confirmation_id="confirm-task-1",
            project=self.project,
            task_description=task_description,
            permissions=TASK_PERMISSIONS,
            prompt=prompt,
        )

    def submit_development_task(self, project_id, task_description, *, confirmation=None):
        self._enter("submit_development_task")
        with self.lock:
            self.submit_calls.append((project_id, task_description, confirmation))
        self._maybe_raise("submit_development_task")
        return TaskSubmissionResult(
            run_id=RUN_ID,
            status="queued",
            queue_position=1,
            project=ProjectIdentity(
                id=self.project.id,
                name=self.project.name,
                folder=self.project.folder,
                folder_path=self.project.folder_path,
            ),
            task_description=task_description,
            permissions=TASK_PERMISSIONS,
            adopted_existing=False,
            confirmed_by="post_response",
        )

    def close(self):
        self.closed = True


class WorkerSubmissionTests(unittest.TestCase):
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

    def test_confirmation_prompt_then_cancel_sends_no_post(self):
        client = FakeSubmissionClient()
        worker = self.start_worker(client)

        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        self.assertTrue(prompt["requires_confirmation"])
        self.assertEqual(prompt["confirmation_id"], "confirm-task-1")
        self.assertEqual(prompt["project"]["name"], "Alpha")
        self.assertEqual(prompt["project"]["id"], PROJECT_ID)
        self.assertEqual(prompt["task_description"], TASK)
        self.assertEqual(
            prompt["permissions"],
            {
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )
        self.assertIn("Alpha", prompt["prompt"])
        self.assertIn(TASK, prompt["prompt"])
        self.assertEqual(client.submit_calls, [])

        self.assertTrue(worker.confirm_task_submission("confirm-task-1", False))
        cancelled = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CANCELLED,
        )
        self.assertTrue(cancelled["cancelled"])
        self.assertFalse(cancelled["submitted"])
        self.assertEqual(client.submit_calls, [])
        self.assertTrue(worker.stop(timeout=2.0))

    def test_confirmed_submission_event_order_and_result(self):
        client = FakeSubmissionClient()
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        self.assertTrue(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        started = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_STARTED,
        )
        self.assertEqual(started["confirmation_id"], "confirm-task-1")
        self.assertEqual(started["permissions"]["allowWrites"], False)
        succeeded = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_SUCCEEDED,
        )
        self.assertTrue(succeeded["ok"])
        self.assertEqual(succeeded["run_id"], RUN_ID)
        self.assertEqual(succeeded["status"], "queued")
        self.assertEqual(succeeded["project"]["id"], PROJECT_ID)
        self.assertFalse(succeeded["adopted_existing"])
        self.assertEqual(succeeded["confirmed_by"], "post_response")
        self.assertEqual(len(client.submit_calls), 1)
        project_id, task_description, confirmation = client.submit_calls[0]
        self.assertEqual(project_id, PROJECT_ID)
        self.assertEqual(task_description, TASK)
        self.assertIsInstance(confirmation, TaskSubmissionConfirmation)
        self.assertTrue(confirmation.approved)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_unknown_outcome_event_contains_reasons_and_no_success(self):
        client = FakeSubmissionClient()
        client.errors["submit_development_task"] = (
            SaarthiSubmissionOutcomeUnknownError(
                "Task submission status is unknown. 2 possible matching Saarthi "
                "runs were found. Inspect Saarthi Studio before trying again.",
                reason="multiple_matches",
                original_category="timeout",
                original_reason="timeout",
                matching_runs=2,
            )
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        self.assertTrue(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        event = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_UNKNOWN,
        )
        self.assertFalse(event["ok"])
        self.assertTrue(event["ambiguous"])
        self.assertEqual(event["reason"], "multiple_matches")
        self.assertEqual(event["original_category"], "timeout")
        self.assertEqual(event["original_reason"], "timeout")
        self.assertEqual(event["matching_runs"], 2)
        self.assertEqual(event["error"]["category"], "submission_outcome_unknown")
        self.assertEqual(event["project"]["id"], PROJECT_ID)
        self.assertEqual(event["task_description"], TASK)
        self.assertEqual(event["permissions"]["allowMcp"], False)
        self.assertIn("Inspect Saarthi Studio", event["error"]["message"])
        time.sleep(0.1)
        self.assertEqual(len(client.submit_calls), 1)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_failure_and_prepare_errors_emit_submission_failed(self):
        cases = [
            (
                SaarthiSubmissionRejectedError(
                    "Saarthi host returned HTTP 400.", status=400, code="invalid_request"
                ),
                "submission_rejected",
                "submit",
            ),
            (
                SaarthiTLSError("Saarthi TLS certificate verification failed."),
                "tls",
                "submit",
            ),
            (
                SaarthiValidationError("A development task description is required."),
                "validation",
                "submit",
            ),
        ]
        for error, category, stage in cases:
            with self.subTest(category=category):
                client = FakeSubmissionClient()
                client.errors["submit_development_task"] = error
                worker = self.start_worker(client)
                self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
                prompt = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
                )
                self.assertTrue(
                    worker.confirm_task_submission(prompt["confirmation_id"], True)
                )
                failed = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_SUBMISSION_FAILED,
                )
                self.assertFalse(failed["ok"])
                self.assertEqual(failed["stage"], stage)
                self.assertEqual(failed["error"]["category"], category)
                self.assertEqual(failed["confirmation_id"], "confirm-task-1")
                self.assertTrue(worker.stop(timeout=2.0))

        client = FakeSubmissionClient()
        client.errors["prepare_task_submission"] = SaarthiWorkspaceNotOpenError(
            "The selected Saarthi project has no workspace folder open."
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        failed = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_FAILED,
        )
        self.assertEqual(failed["stage"], "prepare")
        self.assertEqual(failed["error"]["category"], "workspace_not_open")
        self.assertEqual(client.submit_calls, [])
        self.assertTrue(worker.stop(timeout=2.0))

    def test_duplicate_concurrent_submissions_are_prevented(self):
        client = FakeSubmissionClient()
        client.delays["prepare_task_submission"] = 0.25
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        self.assertFalse(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        self.assertEqual(len(client.prepare_calls), 1)

        client.delays["submit_development_task"] = 0.3
        self.assertTrue(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        self.assertFalse(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_SUCCEEDED,
        )
        self.assertEqual(len(client.submit_calls), 1)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_duplicate_confirmation_after_completion_is_rejected_without_post(self):
        client = FakeSubmissionClient()
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        self.assertTrue(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_SUCCEEDED,
        )
        self.assertTrue(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        failed = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_FAILED,
        )
        self.assertEqual(failed["error"]["category"], "confirmation_required")
        self.assertEqual(len(client.submit_calls), 1)
        self.assertTrue(worker.stop(timeout=2.0))

    def test_worker_redacts_token_from_submission_events_and_keeps_task_text(self):
        client = FakeSubmissionClient()
        client.errors["prepare_task_submission"] = SaarthiValidationError(
            f"Bad task Bearer {TEST_TOKEN}"
        )
        worker = self.start_worker(client)
        description = f"Line one\nUse {TEST_TOKEN} as a fixture name\nLine three"
        self.assertTrue(worker.request_task_submission(PROJECT_ID, description))
        failed = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_FAILED,
        )
        serialized = json.dumps(failed)
        self.assertNotIn(TEST_TOKEN, serialized)

        client2 = FakeSubmissionClient()
        worker2 = self.start_worker(client2)
        long_description = "Line one\nLine two\n" + ("detail " * 20)
        self.assertTrue(
            worker2.request_task_submission(PROJECT_ID, long_description)
        )
        prompt = wait_for_event(
            worker2.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        self.assertEqual(prompt["task_description"], long_description)
        self.assertIn("Line one\nLine two", prompt["prompt"])
        self.assertTrue(worker2.stop(timeout=2.0))

    def test_worker_safe_shutdown_during_blocked_submit_suppresses_events(self):
        client = FakeSubmissionClient()
        client.blocked_operation = "submit_development_task"
        client.release.clear()
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        self.assertTrue(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        started = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_STARTED,
        )
        self.assertEqual(started["status"], "submitting")
        self.assertTrue(client.started.wait(timeout=1.0))
        stop_result = {}

        def do_stop():
            stop_result["ok"] = worker.stop(timeout=2.0)

        stopper = threading.Thread(target=do_stop)
        stopper.start()
        time.sleep(0.1)
        client.release.set()
        stopper.join(timeout=3.0)
        self.assertTrue(stop_result.get("ok"))
        self.assertFalse(worker.running)
        # The in-flight POST is not claimed as cancelled or succeeded after stop.
        seen = []
        while True:
            try:
                seen.append(worker.events.get_nowait())
            except queue.Empty:
                break
        self.assertFalse(
            any(
                item.get("type")
                in (EVENT_SUBMISSION_SUCCEEDED, EVENT_SUBMISSION_CANCELLED)
                for item in seen
            )
        )

    def test_worker_stop_clears_pending_confirmation_and_blocks_late_submit(self):
        client = FakeSubmissionClient()
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        self.assertTrue(worker.stop(timeout=2.0))
        self.assertFalse(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        time.sleep(0.1)
        self.assertEqual(client.submit_calls, [])

    def test_worker_calls_run_off_ui_thread(self):
        main_ident = threading.current_thread().ident
        client = FakeSubmissionClient()
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        self.assertTrue(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_SUCCEEDED,
        )
        for name, ident, thread_name in client.method_threads:
            with self.subTest(method=name):
                self.assertNotEqual(ident, main_ident)
                self.assertEqual(thread_name, "saarthi-connection")
        self.assertTrue(worker.stop(timeout=2.0))

    def test_qt_ui_thread_stays_responsive_during_slow_submission(self):
        try:
            from PySide6.QtCore import QEventLoop, QTimer
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PySide6 is not installed")

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        client = FakeSubmissionClient()
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_CONFIRMATION,
        )
        client.delays["submit_development_task"] = 0.4
        fired = []
        self.assertTrue(
            worker.confirm_task_submission(prompt["confirmation_id"], True)
        )
        QTimer.singleShot(40, lambda: fired.append("timer"))
        loop = QEventLoop()
        QTimer.singleShot(140, loop.quit)
        loop.exec()
        self.assertEqual(fired, ["timer"])
        self.assertTrue(worker.running)
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_SUCCEEDED,
        )
        self.assertTrue(worker.stop(timeout=2.0))


class RealLoopbackSubmissionHttpsTests(unittest.TestCase):
    """Real TLS loopback mock-host tests for POST and GET /runs."""

    def setUp(self):
        if shutil.which("openssl") is None:
            self.skipTest("openssl is not available to generate a test certificate")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.cert = root / "server-cert.pem"
        self.key = root / "server-key.pem"
        self.wrong_cert = root / "wrong-ca.pem"
        self.wrong_key = root / "wrong-key.pem"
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

    def _start_server(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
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
        return server.server_address[1]

    def _make_handler(self, state):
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
                                "request_id": "88888888-8888-4888-8888-888888888888",
                            }
                        },
                    )
                    return False
                return True

            def do_GET(self):
                if not self._authorized():
                    return
                if self.path == PROJECTS_PATH:
                    self._send_json(200, active_projects())
                elif self.path == RUNS_PATH:
                    self._send_json(200, {"runs": list(state["runs"])})
                else:
                    self._send_json(404, {"error": "No such route."})

            def do_POST(self):
                if not self._authorized():
                    return
                if self.path != RUNS_PATH:
                    self._send_json(404, {"error": "No such route."})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                state["post_bodies"].append(body)
                run = run_record_payload(
                    run_id=RUN_ID,
                    goal=body.get("goal", ""),
                    status="queued",
                    created_at=time.time(),
                    allow_writes=body.get("allowWrites"),
                    allow_commands=body.get("allowCommands"),
                    auto_approve=body.get("autoApprove"),
                    allow_mcp=body.get("allowMcp"),
                )
                state["runs"].insert(0, run)
                if state["mode"] == "drop":
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    self.connection.close()
                    return
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "run": {
                            "id": RUN_ID,
                            "status": "queued",
                            "queuePosition": None,
                        },
                    },
                )

        return Handler

    def test_real_https_submission_success_and_tls_failure(self):
        state = {"mode": "ok", "post_bodies": [], "runs": []}
        port = self._start_server(self._make_handler(state))
        base_url = f"https://127.0.0.1:{port}"
        good_config = SaarthiConfig(
            enabled=True,
            base_url=base_url,
            host_token=TEST_TOKEN,
            ca_cert_path=self.cert,
        )
        with SaarthiClient(good_config) as client:
            proposal = client.prepare_task_submission(PROJECT_ID, TASK)
            self.assertNotIn(TEST_TOKEN, proposal.prompt)
            result = client.submit_development_task(
                PROJECT_ID, TASK, confirmation=proposal.confirm(True)
            )
        self.assertEqual(result.run_id, RUN_ID)
        self.assertEqual(result.status, "queued")
        self.assertEqual(len(state["post_bodies"]), 1)
        self.assertEqual(
            state["post_bodies"][0],
            {
                "goal": TASK,
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )

        wrong_ca_config = SaarthiConfig(
            enabled=True,
            base_url=base_url,
            host_token=TEST_TOKEN,
            ca_cert_path=self.wrong_cert,
        )
        with SaarthiClient(wrong_ca_config) as client:
            with self.assertRaises(SaarthiTLSError) as raised:
                client.submit_development_task(
                    PROJECT_ID, TASK, confirmation=manual_confirmation()
                )
        self.assertEqual(raised.exception.category, "tls")
        self.assertEqual(len(state["post_bodies"]), 1)

    def test_real_https_dropped_post_response_is_reconciled_via_recent_runs(self):
        state = {"mode": "drop", "post_bodies": [], "runs": []}
        port = self._start_server(self._make_handler(state))
        config = SaarthiConfig(
            enabled=True,
            base_url=f"https://127.0.0.1:{port}",
            host_token=TEST_TOKEN,
            ca_cert_path=self.cert,
        )
        with SaarthiClient(config) as client:
            proposal = client.prepare_task_submission(PROJECT_ID, TASK)
            result = client.submit_development_task(
                PROJECT_ID, TASK, confirmation=proposal.confirm(True)
            )
        self.assertTrue(result.adopted_existing)
        self.assertEqual(result.confirmed_by, "recent_runs")
        self.assertEqual(result.run_id, RUN_ID)
        self.assertEqual(result.status, "queued")
        self.assertEqual(result.project.id, PROJECT_ID)
        self.assertEqual(len(state["post_bodies"]), 1)


if __name__ == "__main__":
    unittest.main()

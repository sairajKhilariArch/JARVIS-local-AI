"""Phase 3.4 Saarthi Studio background run monitoring tests.

Most HTTP calls are mocked. One loopback HTTPS test uses an OpenSSL throwaway
certificate and a local mock host; no live Saarthi Studio instance is contacted.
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

from app.saarthi import (
    CAPABILITIES_PATH,
    EVENT_RUN_APPROVAL_REQUIRED,
    EVENT_RUN_CANCELLED,
    EVENT_RUN_FAILED,
    EVENT_RUN_FINAL_OUTPUT,
    EVENT_RUN_INTERRUPTED,
    EVENT_RUN_MONITORING_ERROR,
    EVENT_RUN_MONITORING_STARTED,
    EVENT_RUN_MONITORING_STOPPED,
    EVENT_RUN_PROGRESS,
    EVENT_RUN_STATUS_CHANGED,
    EVENT_RUN_SUCCEEDED,
    EVENT_SUBMISSION_SUCCEEDED,
    HEALTH_PATH,
    MAX_MONITOR_RETRY_WAIT_SECONDS,
    RUNS_PATH,
    TASK_PERMISSIONS,
    ConnectionStatus,
    PendingAction,
    ProjectIdentity,
    ProjectInfo,
    RunDetail,
    RunMonitorStore,
    RunStep,
    SaarthiAuthenticationError,
    SaarthiClient,
    SaarthiConfig,
    SaarthiConnectionError,
    SaarthiConnectionWorker,
    SaarthiForbiddenError,
    SaarthiInvalidResponseError,
    SaarthiNotFoundError,
    SaarthiRateLimitError,
    SaarthiServerError,
    SaarthiTLSError,
    SaarthiTimeoutError,
    SaarthiValidationError,
    TaskSubmissionProposal,
    TaskSubmissionResult,
    validate_run_id,
)

TEST_TOKEN = "unit-test-host-token-not-a-real-secret"
HOST_ID = "11111111-1111-4111-8111-111111111111"
PROJECT_ID = "22222222-2222-4222-8222-222222222222"
PROJECT_ID_2 = "33333333-3333-4333-8333-333333333333"
RUN_ID = "44444444-4444-4444-8444-444444444444"
RUN_ID_2 = "55555555-5555-4555-8555-555555555555"
RUN_ID_3 = "66666666-6666-4666-8666-666666666666"
BASE_URL = "https://127.0.0.1:8766"
RUNS_URL = f"{BASE_URL}{RUNS_PATH}"
RUN_URL = f"{RUNS_URL}/{RUN_ID}"
TASK = "Add a health endpoint with a small test."
TASK_DESCRIPTION_CAP = 5000


def project_identity():
    return ProjectIdentity(
        id=PROJECT_ID,
        name="Alpha",
        folder="/work/alpha",
        folder_path="/work/alpha",
    )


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


def step_payload(
    seq,
    action="think",
    summary="Thinking about the task.",
    output="",
    status="",
    at=None,
    has_checkpoint=False,
):
    return {
        "seq": seq,
        "action": action,
        "summary": summary,
        "output": output,
        "at": 100.0 + seq if at is None else at,
        "hasCheckpoint": has_checkpoint,
        "status": status,
    }


def detail_payload(
    run_id=RUN_ID,
    project_id=PROJECT_ID,
    goal=TASK,
    status="running",
    steps=None,
    pending_action=None,
    error="",
    queue_position=None,
    flags=None,
):
    step_list = list(steps or [])
    flags = flags or {}
    return {
        "id": run_id,
        "projectId": project_id,
        "goal": goal,
        "status": status,
        "allowWrites": flags.get("allowWrites", False),
        "allowCommands": flags.get("allowCommands", False),
        "autoApprove": flags.get("autoApprove", False),
        "allowMcp": flags.get("allowMcp", False),
        "maxSteps": 20,
        "pendingAction": pending_action,
        "error": error,
        "steps": len(step_list),
        "createdAt": 100.0,
        "updatedAt": 200.0,
        "stepList": step_list,
        "queuePosition": queue_position,
        "startedAt": 101.0,
        "worktree": None,
    }


def make_step(seq, action="think", summary="Working", output="", status=""):
    return RunStep(
        seq=seq,
        action=action,
        summary=summary,
        output=output,
        at=100.0 + seq,
        has_checkpoint=False,
        status=status,
    )


def make_detail(
    status="running",
    steps=(),
    *,
    run_id=RUN_ID,
    project_id=PROJECT_ID,
    pending_action=None,
    error=None,
    queue_position=None,
    flags=None,
):
    flags = flags or {}
    return RunDetail(
        id=run_id,
        project_id=project_id,
        goal=TASK,
        status=status,
        created_at=100.0,
        updated_at=200.0,
        allow_writes=flags.get("allowWrites", False),
        allow_commands=flags.get("allowCommands", False),
        auto_approve=flags.get("autoApprove", False),
        allow_mcp=flags.get("allowMcp", False),
        steps_count=len(steps),
        queue_position=queue_position,
        started_at=101.0,
        pending_action=pending_action,
        error=error,
        steps=tuple(steps),
        worktree=None,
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


def wait_for_event(events, predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    seen = []
    while time.monotonic() < deadline:
        try:
            event = events.get(timeout=0.05)
        except queue.Empty:
            continue
        seen.append(event)
        if predicate(event):
            return event
    raise AssertionError(f"expected event not seen; saw {seen!r}")


def wait_for(condition, timeout=3.0, message="condition not met"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    raise AssertionError(message)


def drain_events(events, wait=0.15):
    time.sleep(wait)
    items = []
    while True:
        try:
            items.append(events.get_nowait())
        except queue.Empty:
            return items


def trigger_poll(worker, run_id):
    with worker._lock:
        monitor = worker._monitors.get(run_id)
        if monitor is not None:
            monitor.next_poll = 0.0
    worker._wake.set()


class RunDetailClientTests(unittest.TestCase):
    def test_get_run_uses_exact_path_and_parses_steps_in_order(self):
        steps = [
            step_payload(2, action="write", summary="Wrote file", output="done"),
            step_payload(1, action="read", summary="Read file", output="contents"),
            step_payload(
                3,
                action="thinking",
                summary="Waiting for the model",
                status="running",
            ),
        ]
        client, session = client_with(
            [FakeResponse(payload=detail_payload(steps=steps))]
        )
        detail = client.get_run(RUN_ID)
        self.assertIsInstance(detail, RunDetail)
        self.assertEqual(detail.id, RUN_ID)
        self.assertEqual(detail.project_id, PROJECT_ID)
        self.assertEqual(detail.status, "running")
        self.assertEqual([step.seq for step in detail.steps], [1, 2, 3])
        self.assertEqual([step.action for step in detail.steps], ["read", "write", "thinking"])
        self.assertTrue(detail.steps[-1].running)
        self.assertFalse(detail.steps[0].running)
        self.assertFalse(detail.allow_writes)
        self.assertFalse(detail.allow_commands)
        self.assertFalse(detail.auto_approve)
        self.assertFalse(detail.allow_mcp)
        self.assertEqual(len(session.calls), 1)
        method, url, kwargs = session.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(url, RUN_URL)
        self.assertEqual(kwargs["timeout"], (enabled_config().connection_timeout, enabled_config().read_timeout))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertIn("Authorization", kwargs["headers"])
        self.assertEqual(kwargs["headers"]["Accept"], "application/json")

    def test_get_run_accepts_all_documented_statuses(self):
        for status in (
            "queued",
            "running",
            "awaiting_approval",
            "paused",
            "succeeded",
            "failed",
            "cancelled",
            "interrupted",
        ):
            with self.subTest(status=status):
                client, session = client_with(
                    [FakeResponse(payload=detail_payload(status=status))]
                )
                detail = client.get_run(RUN_ID)
                self.assertEqual(detail.status, status)
                self.assertEqual(session.calls[0][0], "GET")

    def test_invalid_run_ids_are_rejected_before_any_request(self):
        for run_id in (
            None,
            "",
            "   ",
            "not-a-run-id",
            "44444444-4444-1444-8444-444444444444",
            "44444444-4444-4444-c444-444444444444",
            "44444444-4444-4444-8444-44444444444A",
        ):
            with self.subTest(run_id=run_id):
                client, session = client_with()
                with self.assertRaises(SaarthiValidationError):
                    client.get_run(run_id)
                self.assertEqual(session.calls, [])

        self.assertEqual(validate_run_id(RUN_ID), RUN_ID)

    def test_unknown_status_and_mismatched_run_id_are_invalid_responses(self):
        client, _ = client_with(
            [FakeResponse(payload=detail_payload(status="thinking"))]
        )
        with self.assertRaises(SaarthiInvalidResponseError) as raised:
            client.get_run(RUN_ID)
        self.assertEqual(raised.exception.reason, "unknown_run_status")

        client, _ = client_with(
            [FakeResponse(payload=detail_payload(run_id=RUN_ID_2))]
        )
        with self.assertRaises(SaarthiInvalidResponseError):
            client.get_run(RUN_ID)

    def test_detail_schema_validation_handles_malformed_and_missing_fields(self):
        missing_step_list = detail_payload()
        del missing_step_list["stepList"]
        bad_cases = [
            ("missing_step_list", missing_step_list),
            ("missing_pending_action", {k: v for k, v in detail_payload().items() if k != "pendingAction"}),
            ("bad_step_list_type", {**detail_payload(), "stepList": {}}),
            ("bad_step_count", {**detail_payload(), "steps": 4}),
            (
                "duplicate_seq",
                detail_payload(steps=[step_payload(1), step_payload(1)]),
            ),
            (
                "bad_step_output_type",
                detail_payload(steps=[step_payload(1, output={"x": 1})]),
            ),
            (
                "bad_step_status",
                detail_payload(steps=[step_payload(1, status="done")]),
            ),
            (
                "bad_pending_action",
                detail_payload(pending_action={"tag": "", "summary": "x"}),
            ),
            (
                "bad_flags",
                {**detail_payload(), "allowWrites": "false"},
            ),
            (
                "bad_timestamp",
                {**detail_payload(), "createdAt": "yesterday"},
            ),
            (
                "bad_steps_type",
                {**detail_payload(), "steps": True},
            ),
        ]
        for label, payload in bad_cases:
            with self.subTest(case=label):
                client, _ = client_with([FakeResponse(payload=payload)])
                with self.assertRaises(SaarthiInvalidResponseError):
                    client.get_run(RUN_ID)

    def test_missing_done_output_null_is_missing_not_an_invented_value(self):
        payload = detail_payload(
            status="succeeded",
            steps=[step_payload(1, action="done", output=None)],
        )
        client, _ = client_with([FakeResponse(payload=payload)])
        detail = client.get_run(RUN_ID)
        self.assertEqual(detail.steps[0].action, "done")
        self.assertIsNone(detail.steps[0].output)

    def test_pending_action_is_parsed_for_awaiting_approval(self):
        payload = detail_payload(
            status="awaiting_approval",
            pending_action={"tag": "write", "summary": "write app.py (12 bytes)"},
        )
        client, _ = client_with([FakeResponse(payload=payload)])
        detail = client.get_run(RUN_ID)
        self.assertEqual(detail.pending_action, PendingAction("write", "write app.py (12 bytes)"))

    def test_transport_and_http_errors_preserve_safe_categories_and_retry_after(self):
        cases = [
            (requests.exceptions.Timeout("slow"), SaarthiTimeoutError, "timeout", None),
            (requests.exceptions.SSLError("TLS failed"), SaarthiTLSError, "tls", None),
        ]
        for error, exception_type, category, _ in cases:
            with self.subTest(category=category):
                client, _ = client_with(error=error)
                with self.assertRaises(exception_type) as raised:
                    client.get_run(RUN_ID)
                self.assertEqual(raised.exception.category, category)
                self.assertNotIn(TEST_TOKEN, str(raised.exception))

        http_cases = [
            (401, SaarthiAuthenticationError, "authentication", None),
            (403, SaarthiForbiddenError, "forbidden", None),
            (404, SaarthiNotFoundError, "not_found", None),
            (429, SaarthiRateLimitError, "rate_limit", "7"),
            (503, SaarthiServerError, "server", "9"),
        ]
        for status, exception_type, category, retry_after in http_cases:
            with self.subTest(status=status):
                headers = {"Retry-After": retry_after} if retry_after else {}
                error_body = (
                    {"error": "No such run."}
                    if status == 404
                    else {
                        "error": {
                            "code": "auth" if status in (401, 403) else "busy",
                            "message": f"Failed Bearer {TEST_TOKEN}",
                        }
                    }
                )
                client, session = client_with(
                    [FakeResponse(status_code=status, payload=error_body, headers=headers)]
                )
                with self.assertRaises(exception_type) as raised:
                    client.get_run(RUN_ID)
                self.assertEqual(raised.exception.category, category)
                self.assertEqual(raised.exception.status, status)
                self.assertNotIn(TEST_TOKEN, str(raised.exception))
                if retry_after:
                    self.assertEqual(raised.exception.retry_after, int(retry_after))
                self.assertEqual(len(session.calls), 1)
                self.assertEqual(session.calls[0][0], "GET")

    def test_malformed_json_is_invalid_response_and_no_post_is_ever_used(self):
        client, session = client_with(
            [FakeResponse(json_error=ValueError("bad json"))]
        )
        with self.assertRaises(SaarthiInvalidResponseError) as raised:
            client.get_run(RUN_ID)
        self.assertEqual(raised.exception.reason, "malformed_json")
        self.assertEqual([call[0] for call in session.calls], ["GET"])


class FakeMonitorClient:
    def __init__(self, scripts=None):
        self.scripts = {
            run_id: list(items) for run_id, items in (scripts or {}).items()
        }
        self.calls = []
        self.submit_calls = 0
        self.list_calls = 0
        self.closed = False
        self.lock = threading.Lock()
        self.blocked_run_id = None
        self.block_started = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def check_connection(self):
        return ConnectionStatus(
            reachable=True,
            authenticated=True,
            api_version="1",
            host_id=HOST_ID,
            product="Saarthi Studio",
            development_tasks_available=True,
        )

    def get_run(self, run_id):
        with self.lock:
            self.calls.append(
                (
                    run_id,
                    time.monotonic(),
                    threading.current_thread().ident,
                    threading.current_thread().name,
                )
            )
            items = self.scripts.get(run_id)
            if not items:
                raise SaarthiNotFoundError("No such run.", status=404)
            item = items.pop(0) if len(items) > 1 else items[0]
        if run_id == self.blocked_run_id:
            self.block_started.set()
            self.release.wait(timeout=3.0)
        if isinstance(item, Exception):
            raise item
        return item

    def submit_development_task(self, *args, **kwargs):
        with self.lock:
            self.submit_calls += 1
        raise AssertionError("monitoring must never resubmit a task")

    def close(self):
        self.closed = True

    def run_call_count(self, run_id=None):
        with self.lock:
            if run_id is None:
                return len(self.calls)
            return len([call for call in self.calls if call[0] == run_id])


class AutoMonitorClient(FakeMonitorClient):
    def __init__(self, detail):
        super().__init__({RUN_ID: [detail]})
        self.confirmation = None

    def prepare_task_submission(self, project_id, task_description):
        project = project_info()
        return TaskSubmissionProposal(
            confirmation_id="confirm-auto-1",
            project=project,
            task_description=task_description,
            permissions=TASK_PERMISSIONS,
            prompt=(
                f"Submit task to {project.name} ({project.id})?\n"
                f"{task_description}\nallowWrites: false\n"
                "allowCommands: false\nautoApprove: false\nallowMcp: false"
            ),
        )

    def submit_development_task(self, project_id, task_description, *, confirmation=None):
        self.confirmation = confirmation
        return TaskSubmissionResult(
            run_id=RUN_ID,
            status="queued",
            queue_position=1,
            project=project_identity(),
            task_description=task_description,
            permissions=TASK_PERMISSIONS,
        )


class MonitorWorkerTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store_path = Path(self.temp.name) / "saarthi_runs.json"

    def make_store(self):
        return RunMonitorStore(path=self.store_path)

    def _fresh_store(self):
        self._store_serial = getattr(self, "_store_serial", 0) + 1
        path = Path(self.temp.name) / f"saarthi_runs_{self._store_serial}.json"
        return RunMonitorStore(path=path)

    def start_worker(self, client, poll_interval=1.0, store=None):
        worker = SaarthiConnectionWorker(
            enabled_config(poll_interval=poll_interval),
            events=queue.Queue(),
            client=client,
            run_store=store if store is not None else self._fresh_store(),
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        return worker


class PollingWorkerTests(MonitorWorkerTestCase):
    def test_polling_starts_for_valid_run_id_and_requests_exact_id(self):
        client = FakeMonitorClient({RUN_ID: [make_detail("queued", queue_position=2)]})
        worker = self.start_worker(client)
        self.assertTrue(
            worker.start_run_monitoring(
                RUN_ID,
                project=project_identity(),
                task_description=TASK,
            )
        )
        started = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_STARTED,
        )
        self.assertEqual(started["run_id"], RUN_ID)
        self.assertEqual(started["project"]["id"], PROJECT_ID)
        self.assertEqual(started["task_description"], TASK)
        self.assertEqual(started["poll_interval"], 1.0)
        self.assertFalse(started["recovered"])
        status_event = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertEqual(status_event["status"], "queued")
        self.assertEqual(status_event["queue_position"], 2)
        self.assertIn("waiting to start", status_event["message"].lower())
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[0][0], RUN_ID)
        thread_id = client.calls[0][2]
        self.assertNotEqual(thread_id, threading.current_thread().ident)
        self.assertEqual(client.calls[0][3], "saarthi-connection")
        self.assertEqual(client.submit_calls, 0)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_invalid_run_id_is_rejected_without_network_request(self):
        client = FakeMonitorClient()
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring("not-a-run-id"))
        error = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_ERROR,
        )
        self.assertFalse(error["ok"])
        self.assertFalse(error["retrying"])
        self.assertEqual(error["error"]["category"], "validation")
        self.assertEqual(error["monitoring_state"], "stopped")
        time.sleep(0.1)
        self.assertEqual(client.calls, [])
        self.assertEqual(worker.monitored_run_ids, ())
        self.assertTrue(worker.stop(timeout=3.0))

    def test_duplicate_monitoring_loops_are_prevented(self):
        client = FakeMonitorClient({RUN_ID: [make_detail("running")]})
        client.blocked_run_id = RUN_ID
        client.release.clear()
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        self.assertFalse(worker.start_run_monitoring(RUN_ID))
        self.assertTrue(client.block_started.wait(timeout=2.0))
        self.assertFalse(worker.start_run_monitoring(RUN_ID))
        client.release.set()
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertEqual(worker.monitored_run_ids.count(RUN_ID), 1)
        self.assertEqual(client.run_call_count(RUN_ID), 1)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_multiple_runs_are_handled_safely(self):
        client = FakeMonitorClient(
            {
                RUN_ID: [make_detail("queued")],
                RUN_ID_2: [make_detail("running", run_id=RUN_ID_2)],
            }
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        self.assertTrue(worker.start_run_monitoring(RUN_ID_2))
        first = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED
            and item.get("run_id") == RUN_ID,
        )
        second = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED
            and item.get("run_id") == RUN_ID_2,
        )
        self.assertEqual(first["status"], "queued")
        self.assertEqual(second["status"], "running")
        self.assertEqual(set(worker.monitored_run_ids), {RUN_ID, RUN_ID_2})
        self.assertEqual(client.run_call_count(RUN_ID), 1)
        self.assertEqual(client.run_call_count(RUN_ID_2), 1)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_terminal_run_stops_polling(self):
        client = FakeMonitorClient(
            {
                RUN_ID: [
                    make_detail(
                        "succeeded",
                        [make_step(1, "done", "Finished", "All work complete.")],
                    )
                ]
            }
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_SUCCEEDED,
        )
        self.assertEqual(worker.monitored_run_ids, ())
        self.assertEqual(client.run_call_count(RUN_ID), 1)
        trigger_poll(worker, RUN_ID)
        time.sleep(0.15)
        self.assertEqual(client.run_call_count(RUN_ID), 1)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_polling_interval_is_clamped_and_respected(self):
        client = FakeMonitorClient({RUN_ID: [make_detail("running")]})
        worker = self.start_worker(client, poll_interval=0.2)
        self.assertEqual(worker.config.poll_interval, 1.0)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        started = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_STARTED,
        )
        self.assertEqual(started["poll_interval"], 1.0)
        wait_for(lambda: client.run_call_count(RUN_ID) >= 1)
        first = client.calls[0][1]
        wait_for(lambda: client.run_call_count(RUN_ID) >= 2, timeout=2.5)
        second = client.calls[1][1]
        self.assertGreaterEqual(second - first, 0.85)
        self.assertLess(second - first, 2.0)
        self.assertTrue(worker.stop(timeout=3.0))

        client_high = FakeMonitorClient({RUN_ID_2: [make_detail("queued", run_id=RUN_ID_2)]})
        worker_high = self.start_worker(client_high, poll_interval=90.0)
        self.assertEqual(worker_high.config.poll_interval, 10.0)
        self.assertTrue(worker_high.start_run_monitoring(RUN_ID_2))
        started_high = wait_for_event(
            worker_high.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_STARTED,
        )
        self.assertEqual(started_high["poll_interval"], 10.0)
        self.assertTrue(worker_high.stop(timeout=3.0))

    def test_worker_shutdown_during_polling_is_safe_and_silent(self):
        client = FakeMonitorClient({RUN_ID: [make_detail("running")]})
        client.blocked_run_id = RUN_ID
        client.release.clear()
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        self.assertTrue(client.block_started.wait(timeout=2.0))
        result = {}
        stopper = threading.Thread(
            target=lambda: result.setdefault("ok", worker.stop(timeout=3.0))
        )
        stopper.start()
        time.sleep(0.1)
        client.release.set()
        stopper.join(timeout=4.0)
        self.assertTrue(result.get("ok"))
        self.assertFalse(worker.running)
        events = drain_events(worker.events, wait=0.1)
        self.assertFalse(
            any(
                item.get("type")
                in (
                    EVENT_RUN_STATUS_CHANGED,
                    EVENT_RUN_SUCCEEDED,
                    EVENT_RUN_MONITORING_ERROR,
                )
                for item in events
            )
        )

    def test_stop_run_monitoring_requested_emits_stopped_without_changing_run(self):
        client = FakeMonitorClient({RUN_ID: [make_detail("running")]})
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertTrue(worker.stop_run_monitoring(RUN_ID))
        stopped = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_STOPPED,
        )
        self.assertEqual(stopped["reason"], "requested")
        self.assertEqual(stopped["status"], "running")
        self.assertEqual(worker.monitored_run_ids, ())
        self.assertEqual(client.submit_calls, 0)
        self.assertEqual(worker.run_store.get(RUN_ID)["monitoring_state"], "stopped")
        self.assertTrue(worker.stop(timeout=3.0))

    def test_qt_ui_thread_stays_responsive_during_slow_monitor_poll(self):
        try:
            from PySide6.QtCore import QEventLoop, QTimer
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PySide6 is not installed")

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        client = FakeMonitorClient({RUN_ID: [make_detail("running")]})
        client.blocked_run_id = RUN_ID
        client.release.clear()
        self.addCleanup(client.release.set)
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        self.assertTrue(client.block_started.wait(timeout=2.0))
        fired = []
        QTimer.singleShot(40, lambda: fired.append("timer"))
        loop = QEventLoop()
        QTimer.singleShot(140, loop.quit)
        loop.exec()
        self.assertEqual(fired, ["timer"])
        self.assertTrue(worker.running)
        client.release.set()
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertTrue(worker.stop(timeout=3.0))

    def test_submission_success_automatically_starts_monitoring(self):
        detail = make_detail("running")
        client = AutoMonitorClient(detail)
        worker = self.start_worker(client)
        self.assertTrue(worker.request_task_submission(PROJECT_ID, TASK))
        prompt = wait_for_event(
            worker.events,
            lambda item: item.get("type") == "saarthi_submission_confirmation_required",
        )
        self.assertTrue(worker.confirm_task_submission(prompt["confirmation_id"], True))
        succeeded = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_SUBMISSION_SUCCEEDED,
        )
        self.assertEqual(succeeded["run_id"], RUN_ID)
        started = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_STARTED,
        )
        self.assertEqual(started["run_id"], RUN_ID)
        self.assertTrue(started["auto_started"])
        self.assertFalse(started["recovered"])
        status_event = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertEqual(status_event["run_id"], RUN_ID)
        self.assertEqual(status_event["status"], "running")
        self.assertEqual(client.run_call_count(RUN_ID), 1)
        self.assertTrue(worker.stop(timeout=3.0))


class RunStatusHandlingTests(MonitorWorkerTestCase):
    def start_monitoring_detail(self, detail, initial_status=""):
        client = FakeMonitorClient({detail.id: [detail]})
        worker = self.start_worker(client)
        self.assertTrue(
            worker.start_run_monitoring(
                detail.id, initial_status=initial_status
            )
        )
        return client, worker

    def test_queued_and_running_report_useful_status_and_continue(self):
        for status, expected_text in (
            ("queued", "waiting to start"),
            ("running", "working on the task"),
        ):
            with self.subTest(status=status):
                client, worker = self.start_monitoring_detail(make_detail(status))
                event = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
                )
                self.assertEqual(event["status"], status)
                self.assertIn(expected_text, event["message"].lower())
                self.assertFalse(event["terminal"])
                self.assertIn(RUN_ID, worker.monitored_run_ids)
                self.assertEqual(client.submit_calls, 0)
                self.assertTrue(worker.stop(timeout=3.0))

    def test_awaiting_approval_notifies_without_approving_or_rejecting(self):
        pending = PendingAction("write", "write app.py (12 bytes)")
        detail = make_detail("awaiting_approval", pending_action=pending)
        client, worker = self.start_monitoring_detail(detail)
        changed = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertEqual(changed["status"], "awaiting_approval")
        self.assertIn("approval", changed["message"].lower())
        approval = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_APPROVAL_REQUIRED,
        )
        self.assertEqual(approval["run_id"], RUN_ID)
        self.assertEqual(approval["pending_action"], pending.to_dict())
        self.assertFalse(approval["automatic_approval"])
        self.assertEqual(
            approval["permissions"],
            {
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            },
        )
        self.assertIn("did not approve or reject", approval["message"])
        self.assertIn(RUN_ID, worker.monitored_run_ids)
        self.assertEqual(client.submit_calls, 0)
        self.assertEqual([call[0] for call in client.calls], [RUN_ID])
        events = drain_events(worker.events, wait=0.1)
        self.assertFalse(
            any(
                item.get("type")
                in (EVENT_RUN_SUCCEEDED, EVENT_RUN_FAILED, EVENT_RUN_CANCELLED)
                for item in events
            )
        )
        self.assertTrue(worker.stop(timeout=3.0))

    def test_awaiting_approval_repeated_poll_is_not_duplicated_but_new_request_is(self):
        first = PendingAction("write", "write app.py (12 bytes)")
        second = PendingAction("command", "run pytest")
        client = FakeMonitorClient(
            {
                RUN_ID: [
                    make_detail("awaiting_approval", pending_action=first),
                    make_detail("awaiting_approval", pending_action=first),
                    make_detail("awaiting_approval", pending_action=second),
                ]
            }
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_APPROVAL_REQUIRED,
        )
        trigger_poll(worker, RUN_ID)
        wait_for(lambda: client.run_call_count(RUN_ID) >= 2)
        events = drain_events(worker.events, wait=0.1)
        self.assertFalse(
            any(item.get("type") == EVENT_RUN_APPROVAL_REQUIRED for item in events)
        )
        trigger_poll(worker, RUN_ID)
        wait_for(lambda: client.run_call_count(RUN_ID) >= 3)
        second_event = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_APPROVAL_REQUIRED,
        )
        self.assertEqual(second_event["pending_action"], second.to_dict())
        self.assertEqual(client.submit_calls, 0)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_paused_reports_paused_and_keeps_monitoring(self):
        client, worker = self.start_monitoring_detail(make_detail("paused"))
        event = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertEqual(event["status"], "paused")
        self.assertIn("paused", event["message"].lower())
        self.assertFalse(event["terminal"])
        self.assertIn(RUN_ID, worker.monitored_run_ids)
        self.assertEqual(client.submit_calls, 0)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_failed_reports_failure_without_secrets(self):
        detail = make_detail(
            "failed",
            error=f"Command failed for Bearer {TEST_TOKEN}",
        )
        client, worker = self.start_monitoring_detail(detail)
        failed = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_FAILED,
        )
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["status"], "failed")
        self.assertTrue(failed["terminal"])
        self.assertEqual(failed["run_id"], RUN_ID)
        self.assertIn("Command failed", failed["error_message"])
        serialized = json.dumps(failed)
        self.assertNotIn(TEST_TOKEN, serialized)
        self.assertIn("[redacted]", serialized)
        self.assertEqual(worker.monitored_run_ids, ())
        self.assertEqual(client.submit_calls, 0)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_cancelled_and_interrupted_are_terminal_and_not_restarted(self):
        for status, event_type in (
            ("cancelled", EVENT_RUN_CANCELLED),
            ("interrupted", EVENT_RUN_INTERRUPTED),
        ):
            with self.subTest(status=status):
                client, worker = self.start_monitoring_detail(make_detail(status))
                event = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == event_type,
                )
                self.assertEqual(event["status"], status)
                self.assertTrue(event["terminal"])
                self.assertEqual(event["run_id"], RUN_ID)
                self.assertIn(status, event["message"].lower())
                self.assertEqual(worker.monitored_run_ids, ())
                self.assertEqual(client.submit_calls, 0)
                self.assertEqual([call[0] for call in client.calls], [RUN_ID])
                self.assertTrue(worker.stop(timeout=3.0))

    def test_unknown_status_comes_from_validated_client_response_and_is_safe(self):
        client = FakeMonitorClient(
            {
                RUN_ID: [
                    SaarthiInvalidResponseError(
                        "Saarthi host run detail response has an unknown run status.",
                        reason="unknown_run_status",
                    ),
                    make_detail("running"),
                ]
            }
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        error = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_ERROR,
        )
        self.assertTrue(error["retrying"])
        self.assertEqual(error["error"]["category"], "invalid_response")
        self.assertEqual(error["error"]["reason"], "unknown_run_status")
        self.assertIn(RUN_ID, worker.monitored_run_ids)
        events = drain_events(worker.events, wait=0.05)
        self.assertFalse(
            any(
                item.get("type")
                in (EVENT_RUN_SUCCEEDED, EVENT_RUN_FAILED, EVENT_RUN_STATUS_CHANGED)
                for item in events
            )
        )
        trigger_poll(worker, RUN_ID)
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertEqual(client.submit_calls, 0)
        self.assertTrue(worker.stop(timeout=3.0))


class ProgressTests(MonitorWorkerTestCase):
    def test_new_steps_are_reported_in_order_with_running_step(self):
        steps = [
            make_step(2, "write", "Wrote app.py", "done"),
            make_step(1, "read", "Read app.py", "old"),
            make_step(3, "thinking", "Waiting for the model", "", "running"),
        ]
        detail = make_detail("running", steps)
        client = FakeMonitorClient({RUN_ID: [detail]})
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        progress = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_PROGRESS,
        )
        self.assertEqual([step["seq"] for step in progress["new_steps"]], [1, 2])
        self.assertEqual([step["action"] for step in progress["new_steps"]], ["read", "write"])
        self.assertEqual(progress["completed_steps"], 2)
        self.assertEqual(progress["running_step"]["seq"], 3)
        self.assertEqual(progress["running_step"]["action"], "thinking")
        self.assertEqual(progress["last_step_seq"], 2)
        self.assertEqual(progress["last_step_action"], "write")
        self.assertNotIn("%", progress["message"])
        self.assertNotIn("percent", json.dumps(progress).lower())
        self.assertTrue(worker.stop(timeout=3.0))

    def test_duplicate_steps_are_not_reported_again_and_repeat_poll_is_silent(self):
        detail = make_detail(
            "running",
            [
                make_step(1, "read", "Read app.py", "old"),
                make_step(2, "thinking", "Next step", "", "running"),
            ],
        )
        client = FakeMonitorClient({RUN_ID: [detail]})
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        first = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_PROGRESS,
        )
        self.assertEqual([step["seq"] for step in first["new_steps"]], [1])
        trigger_poll(worker, RUN_ID)
        wait_for(lambda: client.run_call_count(RUN_ID) >= 2)
        events = drain_events(worker.events, wait=0.1)
        self.assertFalse(
            any(item.get("type") == EVENT_RUN_PROGRESS for item in events)
        )
        self.assertTrue(worker.stop(timeout=3.0))

    def test_running_step_change_is_reported_when_available(self):
        client = FakeMonitorClient(
            {
                RUN_ID: [
                    make_detail(
                        "running",
                        [make_step(1, "thinking", "Waiting for the model", "", "running")],
                    ),
                    make_detail(
                        "running",
                        [make_step(1, "thinking", "Waiting for the model", "", "running")],
                    ),
                    make_detail(
                        "running",
                        [
                            make_step(1, "write", "Wrote app.py", "done"),
                            make_step(2, "thinking", "Checking tests", "", "running"),
                        ],
                    ),
                ]
            }
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        first = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_PROGRESS,
        )
        self.assertEqual(first["running_step"]["seq"], 1)
        self.assertEqual(first["new_steps"], [])
        trigger_poll(worker, RUN_ID)
        wait_for(lambda: client.run_call_count(RUN_ID) >= 2)
        events = drain_events(worker.events, wait=0.1)
        self.assertFalse(
            any(item.get("type") == EVENT_RUN_PROGRESS for item in events)
        )
        trigger_poll(worker, RUN_ID)
        wait_for(lambda: client.run_call_count(RUN_ID) >= 3)
        second = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_PROGRESS,
        )
        self.assertEqual([step["seq"] for step in second["new_steps"]], [1])
        self.assertEqual(second["running_step"]["seq"], 2)
        self.assertEqual(second["running_step"]["summary"], "Checking tests")
        self.assertTrue(worker.stop(timeout=3.0))

    def test_missing_step_data_is_handled_without_progress_or_invented_percentage(self):
        client = FakeMonitorClient({RUN_ID: [make_detail("queued", [])]})
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        changed = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertEqual(changed["status"], "queued")
        events = drain_events(worker.events, wait=0.1)
        self.assertFalse(
            any(item.get("type") == EVENT_RUN_PROGRESS for item in events)
        )
        self.assertIn(RUN_ID, worker.monitored_run_ids)
        self.assertTrue(worker.stop(timeout=3.0))


class FinalOutputTests(MonitorWorkerTestCase):
    def start_succeeded(self, detail):
        client = FakeMonitorClient({detail.id: [detail]})
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(detail.id))
        return client, worker

    def test_final_done_step_output_is_extracted(self):
        detail = make_detail(
            "succeeded",
            [
                make_step(1, "write", "Wrote file", "done", ""),
                make_step(2, "done", "First summary", "First report text"),
                make_step(3, "verify", "Checked tests", "ok"),
                make_step(4, "done", "Final summary", "Final report: all tests pass."),
            ],
        )
        client, worker = self.start_succeeded(detail)
        succeeded = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_SUCCEEDED,
        )
        self.assertTrue(succeeded["ok"])
        self.assertTrue(succeeded["final_output_available"])
        self.assertEqual(succeeded["status"], "succeeded")
        final = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_FINAL_OUTPUT,
        )
        self.assertTrue(final["received"])
        self.assertTrue(final["available"])
        self.assertEqual(final["run_id"], RUN_ID)
        self.assertEqual(final["output"], "Final report: all tests pass.")
        self.assertEqual(final["step"]["seq"], 4)
        self.assertEqual(final["step"]["action"], "done")
        self.assertEqual(worker.monitored_run_ids, ())
        self.assertEqual(client.submit_calls, 0)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_final_output_redacts_token(self):
        detail = make_detail(
            "succeeded",
            [make_step(1, "done", "Done", f"Used {TEST_TOKEN} in output")],
        )
        client, worker = self.start_succeeded(detail)
        final = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_FINAL_OUTPUT,
        )
        self.assertTrue(final["received"])
        serialized = json.dumps(final)
        self.assertNotIn(TEST_TOKEN, serialized)
        self.assertIn("[redacted]", serialized)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_missing_done_step_reports_success_but_no_final_output(self):
        detail = make_detail(
            "succeeded",
            [make_step(1, "think", "Thought"), make_step(2, "write", "Wrote")],
        )
        client, worker = self.start_succeeded(detail)
        succeeded = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_SUCCEEDED,
        )
        self.assertFalse(succeeded["final_output_available"])
        self.assertEqual(succeeded["final_output_reason"], "missing_done_step")
        self.assertIn("could not be retrieved", succeeded["message"].lower())
        final = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_FINAL_OUTPUT,
        )
        self.assertFalse(final["ok"])
        self.assertFalse(final["received"])
        self.assertFalse(final["available"])
        self.assertIsNone(final["output"])
        self.assertEqual(final["reason"], "missing_done_step")
        self.assertEqual(final["run_id"], RUN_ID)
        self.assertIn(RUN_ID, final["message"])
        self.assertTrue(worker.stop(timeout=3.0))

    def test_missing_or_empty_output_reports_no_final_output(self):
        for output in (None, "", "   "):
            with self.subTest(output=repr(output)):
                detail = make_detail(
                    "succeeded",
                    [make_step(1, "done", "Done", output)],
                )
                client, worker = self.start_succeeded(detail)
                succeeded = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_RUN_SUCCEEDED,
                )
                self.assertFalse(succeeded["final_output_available"])
                self.assertEqual(succeeded["final_output_reason"], "missing_output")
                final = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_RUN_FINAL_OUTPUT,
                )
                self.assertFalse(final["received"])
                self.assertEqual(final["reason"], "missing_output")
                self.assertIsNone(final["output"])
                self.assertEqual(final["run_id"], RUN_ID)
                self.assertTrue(worker.stop(timeout=3.0))

    def test_malformed_done_output_is_reported_as_monitoring_error_not_success(self):
        client = FakeMonitorClient(
            {
                RUN_ID: [
                    SaarthiInvalidResponseError(
                        "Saarthi host run detail contains a step with an invalid output."
                    )
                ]
            }
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        error = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_ERROR,
        )
        self.assertEqual(error["error"]["category"], "invalid_response")
        events = drain_events(worker.events, wait=0.1)
        self.assertFalse(
            any(
                item.get("type") in (EVENT_RUN_SUCCEEDED, EVENT_RUN_FINAL_OUTPUT)
                for item in events
            )
        )
        self.assertTrue(worker.stop(timeout=3.0))


class ReliabilityTests(MonitorWorkerTestCase):
    def test_temporary_errors_retry_safely_and_never_resubmit(self):
        cases = [
            SaarthiTimeoutError("slow"),
            SaarthiConnectionError("connection closed"),
            SaarthiInvalidResponseError("malformed JSON", reason="malformed_json"),
        ]
        for error in cases:
            with self.subTest(category=error.category):
                client = FakeMonitorClient({RUN_ID: [error, make_detail("running")]})
                worker = self.start_worker(client)
                self.assertTrue(worker.start_run_monitoring(RUN_ID))
                monitor_error = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_RUN_MONITORING_ERROR,
                )
                self.assertTrue(monitor_error["retrying"])
                self.assertEqual(monitor_error["monitoring_state"], "watching")
                self.assertEqual(monitor_error["error"]["category"], error.category)
                self.assertIn("not resubmitted", monitor_error["message"].lower())
                self.assertIn(RUN_ID, worker.monitored_run_ids)
                trigger_poll(worker, RUN_ID)
                changed = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
                )
                self.assertEqual(changed["status"], "running")
                self.assertEqual(client.submit_calls, 0)
                self.assertEqual(client.run_call_count(RUN_ID), 2)
                self.assertTrue(worker.stop(timeout=3.0))

    def test_rate_limit_and_503_respect_retry_after_with_bounded_wait(self):
        for status, exception_type, category in (
            (429, SaarthiRateLimitError, "rate_limit"),
            (503, SaarthiServerError, "server"),
        ):
            with self.subTest(status=status):
                error = exception_type(
                    f"HTTP {status}",
                    status=status,
                    retry_after=4,
                )
                client = FakeMonitorClient({RUN_ID: [error, make_detail("running")]})
                worker = self.start_worker(client)
                self.assertTrue(worker.start_run_monitoring(RUN_ID))
                monitor_error = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_RUN_MONITORING_ERROR,
                )
                self.assertTrue(monitor_error["retrying"])
                self.assertEqual(monitor_error["retry_in"], 4.0)
                self.assertEqual(monitor_error["error"]["retry_after"], 4)
                self.assertEqual(monitor_error["error"]["category"], category)
                self.assertTrue(worker.stop(timeout=3.0))

        bounded = SaarthiRateLimitError("busy", status=429, retry_after=999)
        client = FakeMonitorClient({RUN_ID: [bounded]})
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        event = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_ERROR,
        )
        self.assertEqual(event["retry_in"], MAX_MONITOR_RETRY_WAIT_SECONDS)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_repeated_same_temporary_error_does_not_spam_events(self):
        timeout = SaarthiTimeoutError("slow")
        client = FakeMonitorClient(
            {RUN_ID: [timeout, timeout, make_detail("running")]}
        )
        worker = self.start_worker(client)
        self.assertTrue(worker.start_run_monitoring(RUN_ID))
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_ERROR,
        )
        trigger_poll(worker, RUN_ID)
        wait_for(lambda: client.run_call_count(RUN_ID) >= 2)
        events = drain_events(worker.events, wait=0.1)
        self.assertFalse(
            any(item.get("type") == EVENT_RUN_MONITORING_ERROR for item in events)
        )
        trigger_poll(worker, RUN_ID)
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertTrue(worker.stop(timeout=3.0))

    def test_fatal_monitoring_errors_stop_only_monitoring_and_never_fail_run(self):
        cases = [
            (SaarthiAuthenticationError("401", status=401), "authentication"),
            (SaarthiForbiddenError("403", status=403), "forbidden"),
            (SaarthiNotFoundError("No such run.", status=404), "not_found"),
            (SaarthiTLSError("TLS failed"), "tls"),
        ]
        for error, category in cases:
            with self.subTest(category=category):
                client = FakeMonitorClient({RUN_ID: [error]})
                worker = self.start_worker(client)
                self.assertTrue(worker.start_run_monitoring(RUN_ID))
                monitor_error = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_RUN_MONITORING_ERROR,
                )
                self.assertFalse(monitor_error["retrying"])
                self.assertEqual(monitor_error["monitoring_state"], "stopped")
                self.assertEqual(monitor_error["error"]["category"], category)
                stopped = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_RUN_MONITORING_STOPPED,
                )
                self.assertEqual(stopped["reason"], "fatal_error")
                self.assertEqual(stopped["status"], None)
                self.assertFalse(stopped["terminal"])
                self.assertEqual(worker.monitored_run_ids, ())
                record = worker.run_store.get(RUN_ID)
                self.assertEqual(record["monitoring_state"], "stopped")
                self.assertEqual(client.submit_calls, 0)
                events = drain_events(worker.events, wait=0.05)
                self.assertFalse(
                    any(
                        item.get("type") == EVENT_RUN_FAILED for item in events
                    )
                )
                self.assertTrue(worker.stop(timeout=3.0))

    def test_project_mismatch_and_run_id_mismatch_stop_monitoring_safely(self):
        cases = [
            (
                make_detail("running", run_id=RUN_ID_2),
                "run_id_mismatch",
            ),
            (
                make_detail("running", project_id=PROJECT_ID_2),
                "project_mismatch",
            ),
        ]
        for detail, reason in cases:
            with self.subTest(reason=reason):
                client = FakeMonitorClient({RUN_ID: [detail]})
                worker = self.start_worker(client)
                self.assertTrue(
                    worker.start_run_monitoring(
                        RUN_ID, project=project_identity()
                    )
                )
                monitor_error = wait_for_event(
                    worker.events,
                    lambda item: item.get("type") == EVENT_RUN_MONITORING_ERROR,
                )
                self.assertFalse(monitor_error["retrying"])
                self.assertEqual(monitor_error["error"]["reason"], reason)
                self.assertEqual(worker.monitored_run_ids, ())
                self.assertEqual(client.submit_calls, 0)
                self.assertTrue(worker.stop(timeout=3.0))


class PersistenceRecoveryTests(MonitorWorkerTestCase):
    def test_run_state_is_saved_safely_and_no_bearer_token_is_persisted(self):
        store = self.make_store()
        record = {
            "run_id": RUN_ID,
            "project": project_identity().to_dict(),
            "task_description": "Safe task summary",
            "last_status": "running",
            "last_step_seq": 2,
            "last_step_action": "write",
            "monitoring_state": "watching",
            "last_update": 123.0,
            "host_token": TEST_TOKEN,
        }
        self.assertTrue(store.upsert(record))
        saved = store.get(RUN_ID)
        self.assertEqual(saved["run_id"], RUN_ID)
        self.assertEqual(saved["project"]["id"], PROJECT_ID)
        self.assertEqual(saved["last_status"], "running")
        self.assertEqual(saved["last_step_seq"], 2)
        self.assertEqual(saved["last_step_action"], "write")
        self.assertEqual(saved["monitoring_state"], "watching")
        self.assertNotIn("host_token", saved)
        raw_text = self.store_path.read_text(encoding="utf-8")
        self.assertNotIn(TEST_TOKEN, raw_text)
        self.assertEqual(json.loads(raw_text)["version"], 1)

    def test_invalid_store_entries_and_files_are_ignored_safely(self):
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text("not json", encoding="utf-8")
        self.assertEqual(self.make_store().records(), [])
        self.store_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "runs": [
                        {"run_id": "bad-id", "monitoring_state": "watching"},
                        {"run_id": RUN_ID, "monitoring_state": "bogus"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        store = self.make_store()
        records = store.records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["run_id"], RUN_ID)
        self.assertEqual(records[0]["monitoring_state"], "stopped")

    def test_worker_persists_status_and_last_processed_step(self):
        steps = [
            make_step(1, "read", "Read file", "content"),
            make_step(2, "write", "Wrote file", "done"),
        ]
        client = FakeMonitorClient({RUN_ID: [make_detail("running", steps)]})
        worker = self.start_worker(client)
        self.assertTrue(
            worker.start_run_monitoring(
                RUN_ID, task_description=f"Use {TEST_TOKEN} safely"
            )
        )
        wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        wait_for(
            lambda: worker.run_store.get(RUN_ID)["last_step_seq"] == 2,
            message="step state was not persisted",
        )
        record = worker.run_store.get(RUN_ID)
        self.assertEqual(record["last_status"], "running")
        self.assertEqual(record["last_step_seq"], 2)
        self.assertEqual(record["last_step_action"], "write")
        self.assertEqual(record["monitoring_state"], "watching")
        self.assertIsNone(record.get("output"))
        stored_text = worker.run_store.path.read_text(encoding="utf-8")
        self.assertNotIn(TEST_TOKEN, stored_text)
        self.assertNotIn("host_token", stored_text)
        self.assertTrue(worker.stop(timeout=3.0))

    def test_non_terminal_watching_run_recovers_without_duplicate_worker_or_submit(self):
        first_client = FakeMonitorClient({RUN_ID: [make_detail("running")]})
        first_worker = self.start_worker(first_client)
        self.assertTrue(
            first_worker.start_run_monitoring(
                RUN_ID,
                project=project_identity(),
                task_description=TASK,
            )
        )
        wait_for_event(
            first_worker.events,
            lambda item: item.get("type") == EVENT_RUN_STATUS_CHANGED,
        )
        self.assertTrue(first_worker.stop(timeout=3.0))
        saved = first_worker.run_store.get(RUN_ID)
        self.assertEqual(saved["monitoring_state"], "watching")

        second_client = FakeMonitorClient(
            {RUN_ID: [make_detail("running", [make_step(1, "read", "Read")])]}
        )
        second_worker = self.start_worker(
            second_client, store=first_worker.run_store
        )
        recovered = wait_for_event(
            second_worker.events,
            lambda item: item.get("type") == EVENT_RUN_MONITORING_STARTED,
        )
        self.assertTrue(recovered["recovered"])
        self.assertEqual(recovered["run_id"], RUN_ID)
        self.assertEqual(recovered["project"]["id"], PROJECT_ID)
        self.assertEqual(recovered["task_description"], TASK)
        self.assertFalse(second_worker.start())
        self.assertFalse(second_worker.start_run_monitoring(RUN_ID))
        wait_for_event(
            second_worker.events,
            lambda item: item.get("type") == EVENT_RUN_PROGRESS,
        )
        self.assertEqual(second_client.run_call_count(RUN_ID), 1)
        self.assertEqual(second_client.submit_calls, 0)
        self.assertTrue(second_worker.stop(timeout=3.0))

    def test_terminal_and_stopped_records_are_not_resumed(self):
        store = self.make_store()
        store.upsert(
            {
                "run_id": RUN_ID,
                "project": project_identity().to_dict(),
                "task_description": TASK,
                "last_status": "succeeded",
                "last_step_seq": 3,
                "last_step_action": "done",
                "monitoring_state": "terminal",
                "last_update": 10.0,
            }
        )
        store.upsert(
            {
                "run_id": RUN_ID_2,
                "project": project_identity().to_dict(),
                "task_description": TASK,
                "last_status": "running",
                "last_step_seq": 1,
                "last_step_action": "read",
                "monitoring_state": "stopped",
                "last_update": 10.0,
            }
        )
        store.upsert(
            {
                "run_id": RUN_ID_3,
                "project": project_identity().to_dict(),
                "task_description": TASK,
                "last_status": "interrupted",
                "last_step_seq": 1,
                "last_step_action": "read",
                "monitoring_state": "watching",
                "last_update": 10.0,
            }
        )
        client = FakeMonitorClient(
            {
                RUN_ID: [make_detail("succeeded")],
                RUN_ID_2: [make_detail("running", run_id=RUN_ID_2)],
                RUN_ID_3: [make_detail("interrupted", run_id=RUN_ID_3)],
            }
        )
        worker = self.start_worker(client, store=self.make_store())
        time.sleep(0.25)
        self.assertEqual(client.run_call_count(), 0)
        self.assertFalse(
            any(
                item.get("type") == EVENT_RUN_MONITORING_STARTED
                for item in drain_events(worker.events, wait=0.05)
            )
        )
        self.assertEqual(worker.monitored_run_ids, ())
        self.assertTrue(worker.stop(timeout=3.0))

    def test_invalid_run_id_never_resumes_from_store(self):
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "runs": [
                        {
                            "run_id": "not-a-valid-run-id",
                            "project": None,
                            "task_description": "",
                            "last_status": "running",
                            "last_step_seq": 0,
                            "last_step_action": "",
                            "monitoring_state": "watching",
                            "last_update": 1.0,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        client = FakeMonitorClient()
        worker = self.start_worker(client, store=RunMonitorStore(path=self.store_path))
        time.sleep(0.2)
        self.assertEqual(client.run_call_count(), 0)
        self.assertEqual(worker.monitored_run_ids, ())
        self.assertTrue(worker.stop(timeout=3.0))


class RealLoopbackMonitoringHttpsTests(unittest.TestCase):
    """Real TLS loopback mock host test for GET /api/host/v1/runs/{id}."""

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

    def test_real_https_polling_retrieves_final_done_output(self):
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
                    self._send_json(401, {"error": {"code": "unauthorized", "message": "Auth."}})
                    return False
                return True

            def do_GET(self):
                if not self._authorized():
                    return
                if self.path == HEALTH_PATH:
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "product": "Saarthi Studio",
                            "api_version": "1",
                            "host_id": HOST_ID,
                        },
                    )
                elif self.path == CAPABILITIES_PATH:
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "api_version": "1",
                            "features": {"agent_runs": True},
                            "model_policy": "local",
                            "limits": {},
                        },
                    )
                elif self.path == f"{RUNS_PATH}/{RUN_ID}":
                    self._send_json(
                        200,
                        detail_payload(
                            status="succeeded",
                            steps=[
                                step_payload(
                                    1,
                                    action="done",
                                    summary="Finished",
                                    output="Final report from real HTTPS mock host.",
                                )
                            ],
                        ),
                    )
                else:
                    self._send_json(404, {"error": "No such run."})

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
        store_path = Path(self.temp.name) / "saarthi_runs.json"
        config = SaarthiConfig(
            enabled=True,
            base_url=f"https://127.0.0.1:{port}",
            host_token=TEST_TOKEN,
            ca_cert_path=self.cert,
        )
        worker = SaarthiConnectionWorker(
            config,
            events=queue.Queue(),
            run_store=RunMonitorStore(path=store_path),
        )
        self.addCleanup(lambda: worker.stop(timeout=3.0))
        self.assertTrue(worker.start())
        self.assertTrue(
            worker.start_run_monitoring(
                RUN_ID,
                project=project_identity(),
                task_description=TASK,
            )
        )
        final = wait_for_event(
            worker.events,
            lambda item: item.get("type") == EVENT_RUN_FINAL_OUTPUT,
        )
        self.assertTrue(final["received"])
        self.assertEqual(final["output"], "Final report from real HTTPS mock host.")
        self.assertEqual(final["run_id"], RUN_ID)
        self.assertTrue(worker.stop(timeout=3.0))
        self.assertEqual(
            RunMonitorStore(path=store_path).get(RUN_ID)["monitoring_state"],
            "terminal",
        )


if __name__ == "__main__":
    unittest.main()

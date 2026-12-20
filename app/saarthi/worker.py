"""Background worker for Saarthi connection checks and project operations.

Uses JARVIS's existing daemon-thread + queue event pattern. It imports no Qt
modules and never touches widgets. Results are posted as safe dictionaries to
the shared event queue consumed by the UI poll loop.
"""

import queue
import threading
import time
from typing import Optional

from app.saarthi.client import (
    ConnectionStatus,
    SaarthiClient,
    SaarthiConfirmationRequiredError,
    SaarthiError,
    SaarthiInvalidResponseError,
    SaarthiSubmissionOutcomeUnknownError,
    SaarthiTimeoutError,
    SaarthiValidationError,
    redact_long_text,
    redact_token,
)
from app.saarthi.config import SaarthiConfig


EVENT_STATUS = "saarthi_status"
EVENT_PROJECTS = "saarthi_projects"
EVENT_PROJECT_CREATED = "saarthi_project_created"
EVENT_ACTIVATION_CONFIRMATION = "saarthi_activation_confirmation_required"
EVENT_ACTIVATION_CANCELLED = "saarthi_activation_cancelled"
EVENT_ACTIVATION = "saarthi_activation"
EVENT_ERROR = "saarthi_error"
EVENT_SUBMISSION_CONFIRMATION = "saarthi_submission_confirmation_required"
EVENT_SUBMISSION_STARTED = "saarthi_submission_started"
EVENT_SUBMISSION_SUCCEEDED = "saarthi_submission_succeeded"
EVENT_SUBMISSION_FAILED = "saarthi_submission_failed"
EVENT_SUBMISSION_UNKNOWN = "saarthi_submission_outcome_unknown"
EVENT_SUBMISSION_CANCELLED = "saarthi_submission_cancelled"


class SaarthiConnectionWorker:
    """Single background worker. No overlapping checks or duplicate operations.

    Phase 3.1 connection checks continue to poll in the background. Phase 3.2
    project operations run one at a time on the same daemon thread through a
    queue. Activation requires two separate worker operations: a preparation
    request that emits a confirmation prompt, then an explicit confirmation.
    """

    def __init__(
        self,
        config: SaarthiConfig,
        events: Optional[queue.Queue] = None,
        client: Optional[SaarthiClient] = None,
        event_type: str = EVENT_STATUS,
    ):
        if not isinstance(config, SaarthiConfig):
            raise TypeError("A SaarthiConfig instance is required.")
        self.config = config
        self.events = events if events is not None else queue.Queue()
        self.event_type = event_type
        self.client = client if client is not None else SaarthiClient(config)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._check_requested = False
        self._checking = False
        self._running = False
        self._thread = None
        self._last_status = None
        self._closed = False
        self._operations = queue.Queue()
        self._pending_keys = set()
        self._pending_activation = None
        self._pending_submission = None

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def polling(self) -> bool:
        with self._lock:
            return self._checking

    def start(self) -> bool:
        if not self.config.enabled:
            return False
        with self._lock:
            if self._running or self._closed:
                return False
            self._running = True
            self._check_requested = False
            self._stop.clear()
            self._wake.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="saarthi-connection",
                daemon=True,
            )
            thread = self._thread
        thread.start()
        return True

    def request_check(self) -> bool:
        """Wake the worker for a new check if it is not already checking."""

        with self._lock:
            if not self._running or self._checking or self._closed:
                return False
            self._check_requested = True
        self._wake.set()
        return True

    def last_status(self):
        with self._lock:
            return self._last_status

    def list_projects(self) -> bool:
        """Queue a GET project list operation. Returns False if not accepted."""

        return self._submit(
            ("list_projects",),
            ("list_projects",),
        )

    def create_project(self, name, folder="") -> bool:
        """Queue a project creation POST. It never activates the project."""

        return self._submit(
            ("create_project", repr(name), repr(folder)),
            ("create_project", name, folder),
        )

    def request_activation(self, project_id) -> bool:
        """Queue project resolution and a confirmation prompt.

        This operation performs only a GET. It does not send an activation
        request. Call confirm_activation() only after the user answers the
        emitted prompt.
        """

        return self._submit(
            ("prepare_activation", repr(project_id)),
            ("prepare_activation", project_id),
        )

    def confirm_activation(self, confirmation_id, approved) -> bool:
        """Queue the user's explicit answer to one pending prompt."""

        return self._submit(
            ("confirm_activation", repr(confirmation_id)),
            ("confirm_activation", confirmation_id, approved),
        )

    def request_task_submission(self, project_id, task_description) -> bool:
        """Queue project resolution and a task-submission confirmation prompt.

        This operation performs only a GET. It never sends a task POST and
        never changes the active project or workspace.
        """

        return self._submit(
            (
                "prepare_task_submission",
                repr(project_id),
                repr(task_description),
            ),
            ("prepare_task_submission", project_id, task_description),
        )

    def confirm_task_submission(self, confirmation_id, approved) -> bool:
        """Queue the user's explicit answer to one pending submission prompt."""

        return self._submit(
            ("confirm_task_submission", repr(confirmation_id)),
            ("confirm_task_submission", confirmation_id, approved),
        )

    def _submit(self, key, operation) -> bool:
        with self._lock:
            if not self._running or self._closed:
                return False
            if key in self._pending_keys:
                return False
            self._pending_keys.add(key)
        self._operations.put((key, operation))
        self._wake.set()
        return True

    def stop(self, timeout: float = 2.0) -> bool:
        with self._lock:
            self._closed = True
            self._pending_activation = None
            self._pending_submission = None
            self._stop.set()
            self._wake.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout)))
        stopped = thread is None or not thread.is_alive()
        if stopped:
            try:
                self.client.close()
            except Exception:
                pass
        with self._lock:
            if stopped:
                self._running = False
                self._checking = False
                self._thread = None
        return stopped

    def _safe_error_status(self, error) -> ConnectionStatus:
        if isinstance(error, SaarthiError):
            status = ConnectionStatus.from_error(error)
            return ConnectionStatus(
                reachable=status.reachable,
                authenticated=status.authenticated,
                error_category=status.error_category,
                error_message=redact_token(
                    status.error_message or "", self.config.host_token
                ),
                retry_after=status.retry_after,
                status_code=status.status_code,
            )
        return ConnectionStatus(
            error_category="invalid_response",
            error_message="Saarthi connection check could not complete.",
        )

    def _perform_check(self) -> ConnectionStatus:
        try:
            status = self.client.check_connection()
        except Exception as error:
            status = self._safe_error_status(error)
        if not isinstance(status, ConnectionStatus):
            status = ConnectionStatus(
                error_category="invalid_response",
                error_message="Saarthi connection check returned an invalid status.",
            )
        return status

    def _emit(self, event: dict):
        try:
            self.events.put(_redact_value(event, self.config.host_token))
        except Exception:
            pass

    def _error_payload(self, error):
        if isinstance(error, SaarthiError):
            message = redact_token(str(error), self.config.host_token)
            if not message:
                message = "Saarthi request failed."
            return {
                "category": getattr(error, "category", "invalid_response"),
                "message": message,
                "status_code": getattr(error, "status", None),
                "code": getattr(error, "code", None),
                "request_id": getattr(error, "request_id", None),
                "retry_after": getattr(error, "retry_after", None),
            }
        return {
            "category": "invalid_response",
            "message": "Saarthi operation could not complete.",
            "status_code": None,
            "code": None,
            "request_id": None,
            "retry_after": None,
        }

    def _emit_operation_error(self, operation_name, operation, error):
        if operation_name == "confirm_activation":
            public_operation = "activate_project"
        else:
            public_operation = operation_name

        error_payload = self._error_payload(error)

        ambiguous = False
        if public_operation in ("create_project", "activate_project") and isinstance(
            error, (SaarthiTimeoutError, SaarthiInvalidResponseError)
        ):
            ambiguous = True
            if public_operation == "create_project":
                prefix = (
                    "Project creation status is unknown. "
                    "Inspect Saarthi Studio before trying again."
                )
            else:
                prefix = (
                    "Workspace activation status is unknown. "
                    "Inspect Saarthi Studio before trying again."
                )
            detail = error_payload["message"]
            error_payload["message"] = redact_token(
                f"{prefix} {detail}" if detail else prefix,
                self.config.host_token,
            )

        event = {
            "type": EVENT_ERROR,
            "ok": False,
            "operation": public_operation,
            "ambiguous": ambiguous,
            "error": error_payload,
        }
        if operation_name == "confirm_activation" and isinstance(operation, tuple):
            event["confirmation_id"] = operation[1] if len(operation) > 1 else None
        self._emit(event)

    def _handle_confirm_activation(self, confirmation_id, approved):
        if not isinstance(confirmation_id, str) or not confirmation_id.strip():
            self._emit_operation_error(
                "confirm_activation",
                ("confirm_activation", confirmation_id, approved),
                SaarthiValidationError("A confirmation ID is required."),
            )
            return
        if not isinstance(approved, bool):
            self._emit_operation_error(
                "confirm_activation",
                ("confirm_activation", confirmation_id, approved),
                SaarthiValidationError(
                    "Activation confirmation must be true or false."
                ),
            )
            return
        with self._lock:
            proposal = self._pending_activation
            if proposal is None or proposal.confirmation_id != confirmation_id:
                proposal = None
            else:
                self._pending_activation = None
        if proposal is None:
            self._emit_operation_error(
                "confirm_activation",
                ("confirm_activation", confirmation_id, approved),
                SaarthiValidationError(
                    "No matching Saarthi activation confirmation is pending."
                ),
            )
            return
        if approved is False:
            if not self._stop.is_set():
                self._emit(
                    {
                        "type": EVENT_ACTIVATION_CANCELLED,
                        "ok": True,
                        "cancelled": True,
                        "confirmation_id": confirmation_id,
                        "project": proposal.project.to_dict(),
                        "activated": False,
                    }
                )
            return
        if self._stop.is_set():
            return
        confirmation = proposal.confirm(True)
        result = self.client.activate_project(
            proposal.project.id, confirmation=confirmation
        )
        if self._stop.is_set():
            return
        self._emit(
            {
                "type": EVENT_ACTIVATION,
                "ok": True,
                "activated": True,
                "project_id": result.project.id,
                "project": result.project.to_dict(),
                "workspace": {
                    "open": True,
                    "name": result.workspace_name,
                    "path": result.workspace_path,
                },
                "workspace_open": True,
            }
        )

    def _emit_submission_failure(
        self,
        error,
        *,
        stage,
        confirmation_id=None,
        project=None,
        task_description=None,
    ):
        event = {
            "type": EVENT_SUBMISSION_FAILED,
            "ok": False,
            "operation": "submit_task",
            "stage": stage,
            "ambiguous": False,
            "error": self._error_payload(error),
        }
        if confirmation_id is not None:
            event["confirmation_id"] = confirmation_id
        if project is not None:
            event["project"] = project.to_dict()
        if task_description is not None:
            event["task_description"] = task_description
        if isinstance(error, SaarthiError) and hasattr(error, "reason"):
            event["error"]["reason"] = getattr(error, "reason")
        self._emit(event)

    def _emit_submission_unknown(self, error, *, proposal, confirmation_id):
        error_payload = self._error_payload(error)
        error_payload["reason"] = error.reason
        error_payload["original_category"] = error.original_category
        error_payload["original_reason"] = error.original_reason
        error_payload["matching_runs"] = error.matching_runs
        self._emit(
            {
                "type": EVENT_SUBMISSION_UNKNOWN,
                "ok": False,
                "operation": "submit_task",
                "stage": "submit",
                "ambiguous": True,
                "confirmation_id": confirmation_id,
                "project": proposal.project.to_dict(),
                "task_description": proposal.task_description,
                "permissions": proposal.permissions.to_payload(),
                "reason": error.reason,
                "original_category": error.original_category,
                "original_reason": error.original_reason,
                "matching_runs": error.matching_runs,
                "error": error_payload,
            }
        )

    def _handle_confirm_task_submission(self, confirmation_id, approved):
        if not isinstance(confirmation_id, str) or not confirmation_id.strip():
            self._emit_submission_failure(
                SaarthiValidationError("A confirmation ID is required."),
                stage="submit",
                confirmation_id=confirmation_id,
            )
            return
        if not isinstance(approved, bool):
            self._emit_submission_failure(
                SaarthiValidationError(
                    "Submission confirmation must be true or false."
                ),
                stage="submit",
                confirmation_id=confirmation_id,
            )
            return
        with self._lock:
            proposal = self._pending_submission
            if proposal is None or proposal.confirmation_id != confirmation_id:
                proposal = None
            else:
                self._pending_submission = None
        if proposal is None:
            self._emit_submission_failure(
                SaarthiConfirmationRequiredError(
                    "No matching Saarthi task submission confirmation is pending."
                ),
                stage="submit",
                confirmation_id=confirmation_id,
            )
            return
        if approved is False:
            if not self._stop.is_set():
                self._emit(
                    {
                        "type": EVENT_SUBMISSION_CANCELLED,
                        "ok": True,
                        "cancelled": True,
                        "submitted": False,
                        "confirmation_id": confirmation_id,
                        "project": proposal.project.to_dict(),
                        "task_description": proposal.task_description,
                        "permissions": proposal.permissions.to_payload(),
                    }
                )
            return
        if self._stop.is_set():
            return
        self._emit(
            {
                "type": EVENT_SUBMISSION_STARTED,
                "ok": True,
                "confirmation_id": confirmation_id,
                "project": proposal.project.to_dict(),
                "task_description": proposal.task_description,
                "permissions": proposal.permissions.to_payload(),
                "status": "submitting",
            }
        )
        if self._stop.is_set():
            return
        confirmation = proposal.confirm(True)
        try:
            result = self.client.submit_development_task(
                proposal.project.id,
                proposal.task_description,
                confirmation=confirmation,
            )
        except SaarthiSubmissionOutcomeUnknownError as error:
            if not self._stop.is_set():
                self._emit_submission_unknown(
                    error, proposal=proposal, confirmation_id=confirmation_id
                )
            return
        except Exception as error:
            if not self._stop.is_set():
                self._emit_submission_failure(
                    error,
                    stage="submit",
                    confirmation_id=confirmation_id,
                    project=proposal.project,
                    task_description=proposal.task_description,
                )
            return
        if self._stop.is_set():
            return
        self._emit(
            {
                "type": EVENT_SUBMISSION_SUCCEEDED,
                "ok": True,
                "confirmation_id": confirmation_id,
                **result.to_dict(),
            }
        )

    def _execute_operation(self, key, operation):
        name = operation[0]
        try:
            if self._stop.is_set():
                return
            if name == "prepare_task_submission":
                _, project_id, task_description = operation
                proposal = self.client.prepare_task_submission(
                    project_id, task_description
                )
                if self._stop.is_set():
                    return
                with self._lock:
                    self._pending_submission = proposal
                self._emit(
                    {
                        "type": EVENT_SUBMISSION_CONFIRMATION,
                        "ok": True,
                        "confirmation_id": proposal.confirmation_id,
                        "project": proposal.project.to_dict(),
                        "task_description": proposal.task_description,
                        "permissions": proposal.permissions.to_payload(),
                        "prompt": proposal.prompt,
                        "requires_confirmation": True,
                    }
                )
            elif name == "confirm_task_submission":
                _, confirmation_id, approved = operation
                self._handle_confirm_task_submission(confirmation_id, approved)
            elif name == "list_projects":
                result = self.client.list_projects()
                if self._stop.is_set():
                    return
                self._emit(
                    {
                        "type": EVENT_PROJECTS,
                        "ok": True,
                        "active": result.active_project_id,
                        "projects": [project.to_dict() for project in result.projects],
                    }
                )
            elif name == "create_project":
                _, project_name, folder = operation
                created = self.client.create_project(project_name, folder)
                if self._stop.is_set():
                    return
                self._emit(
                    {
                        "type": EVENT_PROJECT_CREATED,
                        "ok": True,
                        "project": created.to_dict(),
                        "activated": False,
                    }
                )
            elif name == "prepare_activation":
                _, project_id = operation
                proposal = self.client.prepare_workspace_activation(project_id)
                if self._stop.is_set():
                    return
                with self._lock:
                    self._pending_activation = proposal
                self._emit(
                    {
                        "type": EVENT_ACTIVATION_CONFIRMATION,
                        "ok": True,
                        "confirmation_id": proposal.confirmation_id,
                        "project": proposal.project.to_dict(),
                        "prompt": proposal.prompt,
                        "requires_confirmation": True,
                    }
                )
            elif name == "confirm_activation":
                _, confirmation_id, approved = operation
                self._handle_confirm_activation(confirmation_id, approved)
        except Exception as error:
            if not self._stop.is_set():
                if name == "prepare_task_submission":
                    self._emit_submission_failure(error, stage="prepare")
                elif name == "confirm_task_submission":
                    confirmation_id = (
                        operation[1] if isinstance(operation, tuple) and len(operation) > 1 else None
                    )
                    self._emit_submission_failure(
                        error,
                        stage="submit",
                        confirmation_id=confirmation_id,
                    )
                else:
                    self._emit_operation_error(name, operation, error)
        finally:
            with self._lock:
                self._pending_keys.discard(key)

    def _pop_operation(self):
        try:
            return self._operations.get_nowait()
        except queue.Empty:
            return None

    def _run(self):
        interval = self.config.poll_interval
        next_check = time.monotonic()
        try:
            while not self._stop.is_set():
                self._wake.clear()
                item = self._pop_operation()
                if item is not None:
                    self._execute_operation(*item)
                    continue

                now = time.monotonic()
                with self._lock:
                    requested = self._check_requested
                if requested or now >= next_check:
                    with self._lock:
                        if self._stop.is_set():
                            break
                        self._check_requested = False
                        self._checking = True
                    try:
                        status = self._perform_check()
                    finally:
                        with self._lock:
                            self._checking = False
                    next_check = time.monotonic() + interval
                    if self._stop.is_set():
                        break
                    status_dict = status.to_dict()
                    safe_dict = _redact_value(status_dict, self.config.host_token)
                    with self._lock:
                        self._last_status = safe_dict
                    try:
                        self.events.put(
                            {"type": self.event_type, "status": safe_dict}
                        )
                    except Exception:
                        pass
                    continue

                timeout = max(0.0, next_check - time.monotonic())
                if timeout > 0:
                    self._wake.wait(timeout)
        finally:
            try:
                self.client.close()
            except Exception:
                pass
            with self._lock:
                self._pending_activation = None
                self._pending_submission = None
                self._running = False
                self._checking = False
                self._thread = None


def _redact_value(value, token: str):
    """Defensively redact token text from event payloads."""

    if isinstance(value, str):
        return redact_long_text(value, token)
    if isinstance(value, dict):
        return {
            key: _redact_value(item, token) for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_value(item, token) for item in value]
    return value


def _redact_status_dict(status: dict, token: str) -> dict:
    """Backward-compatible helper for Phase 3.1 callers."""

    return _redact_value(status, token)

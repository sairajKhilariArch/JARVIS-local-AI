"""Background worker for Saarthi connection checks and project operations.

Uses JARVIS's existing daemon-thread + queue event pattern. It imports no Qt
modules and never touches widgets. Results are posted as safe dictionaries to
the shared event queue consumed by the UI poll loop.
"""

import logging
import logging.handlers
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.bounded_queue import DropOldQueue
from app.saarthi.client import (
    ConnectionStatus,
    ProjectIdentity,
    RUN_STATUSES,
    RunDetail,
    SaarthiClient,
    SaarthiConfigurationError,
    SaarthiConfirmationRequiredError,
    SaarthiError,
    SaarthiHttpError,
    SaarthiInvalidResponseError,
    SaarthiSubmissionOutcomeUnknownError,
    SaarthiTimeoutError,
    SaarthiValidationError,
    redact_long_text,
    redact_token,
    validate_run_id,
)
from app.saarthi.config import SaarthiConfig
from app.saarthi.event_log import CriticalEventLog
from app.saarthi.store import RunMonitorStore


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
EVENT_RUN_MONITORING_STARTED = "saarthi_run_monitoring_started"
EVENT_RUN_STATUS_CHANGED = "saarthi_run_status_changed"
EVENT_RUN_PROGRESS = "saarthi_run_progress"
EVENT_RUN_APPROVAL_REQUIRED = "saarthi_run_approval_required"
EVENT_RUN_SUCCEEDED = "saarthi_run_succeeded"
EVENT_RUN_FAILED = "saarthi_run_failed"
EVENT_RUN_CANCELLED = "saarthi_run_cancelled"
EVENT_RUN_INTERRUPTED = "saarthi_run_interrupted"
EVENT_RUN_FINAL_OUTPUT = "saarthi_run_final_output"
EVENT_RUN_MONITORING_ERROR = "saarthi_run_monitoring_error"
EVENT_RUN_MONITORING_STOPPED = "saarthi_run_monitoring_stopped"
EVENT_RUN_HISTORY = "saarthi_run_history"
EVENT_EVENT_GAP = "saarthi_event_gap"
EVENT_APPROVAL_CONFIRMATION = "saarthi_approval_confirmation_required"
EVENT_APPROVAL_RESULT = "saarthi_approval_result"
EVENT_CANCELLATION_CONFIRMATION = "saarthi_cancellation_confirmation_required"
EVENT_CANCELLATION_RESULT = "saarthi_cancellation_result"
EVENT_CANCELLATION_RACE = "saarthi_cancellation_race"

# Critical events are journalled and delivered on their own bounded channel.
# They cover user decisions, task results and failures: the events a user
# must not miss. Progress and status updates are not in this set.
CRITICAL_EVENT_TYPES = frozenset(
    {
        EVENT_ACTIVATION_CONFIRMATION,
        EVENT_ACTIVATION_CANCELLED,
        EVENT_ACTIVATION,
        EVENT_SUBMISSION_CONFIRMATION,
        EVENT_SUBMISSION_STARTED,
        EVENT_SUBMISSION_SUCCEEDED,
        EVENT_SUBMISSION_FAILED,
        EVENT_SUBMISSION_UNKNOWN,
        EVENT_SUBMISSION_CANCELLED,
        EVENT_ERROR,
        EVENT_RUN_APPROVAL_REQUIRED,
        EVENT_RUN_SUCCEEDED,
        EVENT_RUN_FAILED,
        EVENT_RUN_CANCELLED,
        EVENT_RUN_INTERRUPTED,
        EVENT_RUN_FINAL_OUTPUT,
        EVENT_RUN_MONITORING_ERROR,
        EVENT_RUN_MONITORING_STOPPED,
        EVENT_APPROVAL_CONFIRMATION,
        EVENT_APPROVAL_RESULT,
        EVENT_CANCELLATION_CONFIRMATION,
        EVENT_CANCELLATION_RESULT,
        EVENT_CANCELLATION_RACE,
    }
)

TERMINAL_RUN_STATUSES = frozenset(
    {"succeeded", "failed", "cancelled", "interrupted"}
)
NON_TERMINAL_RUN_STATUSES = frozenset(
    {"queued", "running", "awaiting_approval", "paused"}
)
MAX_MONITOR_RETRY_WAIT_SECONDS = 60.0


@dataclass
class _RunMonitor:
    run_id: str
    project: Optional[dict]
    task_description: str
    status: str
    last_step_seq: int
    last_step_action: str
    next_poll: float
    running_step_key: Optional[tuple] = None
    last_error_key: Optional[tuple] = None
    last_approval_key: Optional[tuple] = None
    consecutive_errors: int = 0
    recovered: bool = False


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
        critical_events: Optional[queue.Queue] = None,
        client: Optional[SaarthiClient] = None,
        event_type: str = EVENT_STATUS,
        run_store=None,
        critical_log=None,
        diag_log_path=None,
    ):
        if not isinstance(config, SaarthiConfig):
            raise TypeError("A SaarthiConfig instance is required.")
        self.config = config
        self.events = events if events is not None else queue.Queue(maxsize=256)
        self.critical_events = (
            critical_events
            if critical_events is not None
            else queue.Queue(maxsize=64)
        )
        self.event_type = event_type
        self.client = client if client is not None else SaarthiClient(config)
        self.run_store = run_store if run_store is not None else RunMonitorStore()
        # Durable journal for critical events. It lives next to the run store,
        # so an isolated store path in a test gives an isolated journal too.
        if critical_log is not None:
            self.critical_log = critical_log
        else:
            try:
                self.critical_log = CriticalEventLog(
                    Path(self.run_store.path).with_name(
                        "saarthi_critical_events.jsonl"
                    )
                )
            except Exception:
                self.critical_log = None
        self._critical_gap = 0
        self._critical_gap_reported = 0
        self._recovered_events = 0
        self._monitors = {}
        self._recovery_loaded = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._check_requested = False
        self._checking = False
        self._running = False
        self._thread = None
        self._last_status = None
        self._closed = False
        self._operations = DropOldQueue(maxsize=256)
        self._pending_keys = set()
        self._pending_activation = None
        self._pending_submission = None
        self._pending_approvals = {}
        self._pending_cancellations = {}
        self._diag_log = None
        self._diag_handler = None
        self._diag_tag = uuid.uuid4().hex[:8]
        self.diag_log_path = diag_log_path
        self._init_diag_logger()

    def _init_diag_logger(self):
        """Attach this worker's own rotating file handler.

        The handler is private to the worker, so stopping one worker never
        closes another worker's log, and the file keeps working when the UI
        has closed. Rotation: 1 MiB maximum, three backups.
        """
        try:
            if self.diag_log_path is not None:
                log_path = Path(self.diag_log_path)
            else:
                from config.settings import PROJECT_ROOT
                log_path = Path(PROJECT_ROOT) / "memory" / "saarthi_diagnostics.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(
                str(log_path),
                maxBytes=1_048_576,
                backupCount=3,
                encoding="utf-8",
            )
            handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s %(message)s")
            )
            logger = logging.getLogger(
                f"jarvis.saarthi.diag.{uuid.uuid4().hex}"
            )
            logger.setLevel(logging.INFO)
            logger.propagate = False
            logger.addHandler(handler)
            self._diag_log = logger
            self._diag_handler = handler
            self._diag_path = log_path
        except Exception:
            self._diag_log = None
            self._diag_handler = None

    def _log_diagnostic(self, message: str):
        """Write one short, redacted line. Never raises."""
        try:
            logger = self._diag_log
            if logger is None:
                return
            redacted = redact_token(str(message or ""), self.config.host_token)
            if self.config.host_token:
                redacted = redacted.replace(self.config.host_token, "[REDACTED]")
            logger.info("[%s] %s", self._diag_tag, redacted[:500])
        except Exception:
            pass

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def polling(self) -> bool:
        with self._lock:
            return self._checking

    @property
    def monitored_run_ids(self):
        with self._lock:
            return tuple(self._monitors.keys())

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

    def request_run_approval(self, run_id) -> bool:
        """Queue a read-only check and an approval confirmation prompt."""

        return self._submit(
            ("prepare_run_approval", repr(run_id)),
            ("prepare_run_approval", run_id),
        )

    def confirm_run_approval(self, confirmation_id, approved) -> bool:
        """Queue the user's explicit approve or reject decision."""

        return self._submit(
            ("confirm_run_approval", repr(confirmation_id)),
            ("confirm_run_approval", confirmation_id, approved),
        )

    def request_run_cancellation(self, run_id) -> bool:
        """Queue a read-only check and a cancellation confirmation prompt."""

        return self._submit(
            ("prepare_run_cancellation", repr(run_id)),
            ("prepare_run_cancellation", run_id),
        )

    def confirm_run_cancellation(self, confirmation_id) -> bool:
        """Queue one explicitly confirmed run cancellation."""

        return self._submit(
            ("confirm_run_cancellation", repr(confirmation_id)),
            ("confirm_run_cancellation", confirmation_id),
        )

    def start_run_monitoring(
        self,
        run_id,
        *,
        project=None,
        task_description="",
        initial_status="",
        last_step_seq=0,
        last_step_action="",
    ) -> bool:
        """Queue read-only background monitoring for one valid run ID."""

        key = ("monitor_run", repr(run_id))
        with self._lock:
            if not self._running or self._closed:
                return False
            if isinstance(run_id, str) and run_id in self._monitors:
                return False
            if key in self._pending_keys:
                return False
        return self._submit(
            key,
            (
                "monitor_run",
                run_id,
                project,
                task_description,
                initial_status,
                last_step_seq,
                last_step_action,
            ),
        )

    monitor_run = start_run_monitoring
    start_monitoring = start_run_monitoring

    def stop_run_monitoring(self, run_id) -> bool:
        """Queue a safe stop of one monitoring loop without changing the run."""

        return self._submit(
            ("stop_monitor", repr(run_id)),
            ("stop_monitor", run_id),
        )

    stop_monitoring = stop_run_monitoring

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
            self._pending_approvals = {}
            self._pending_cancellations = {}
            self._stop.set()
            self._wake.set()
            thread = self._thread
        # Close the HTTP client session before joining the thread to
        # interrupt any in-flight requests.
        try:
            self.client.close()
        except Exception:
            pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout)))
        stopped = thread is None or not thread.is_alive()
        self._log_diagnostic(f"stop finished={stopped}")
        with self._lock:
            if stopped:
                self._running = False
                self._checking = False
                self._thread = None
        # Flush the critical-event journal, then clean up.
        try:
            if self.critical_log is not None:
                self.critical_log.flush(timeout=max(0.0, float(timeout)))
                self.critical_log.close()
        except Exception:
            pass
        # Clean up this worker's own diagnostic handler only. Other workers
        # keep their handlers, and the log file stays usable without a UI.
        try:
            if self._diag_log is not None and self._diag_handler is not None:
                self._diag_log.removeHandler(self._diag_handler)
                self._diag_handler.close()
            self._diag_handler = None
            self._diag_log = None
        except Exception:
            pass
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
            self._log_diagnostic(
                f"connection check raised {type(error).__name__}"
            )
            status = self._safe_error_status(error)
        if not isinstance(status, ConnectionStatus):
            status = ConnectionStatus(
                error_category="invalid_response",
                error_message="Saarthi connection check returned an invalid status.",
            )
        return status

    @staticmethod
    def _put_event(target, payload) -> bool:
        try:
            target.put(payload, block=False)
            return True
        except queue.Full:
            return False
        except Exception:
            return False

    def _emit(self, event: dict):
        """Deliver one event to exactly one queue.

        A critical event is written to the durable journal first, then put on
        the critical channel only. A non-critical event goes to the normal
        channel only. Both UI poll loops drain both channels, so an event is
        never delivered twice.
        """
        # Do not emit after shutdown.
        if self._stop.is_set():
            return
        payload = _redact_value(event, self.config.host_token)
        if not self._is_critical_event(payload):
            if not self._put_event(self.events, payload):
                # Non-critical events may be dropped when the queue is full.
                try:
                    self.events.get_nowait()
                except queue.Empty:
                    pass
                self._put_event(self.events, payload)
            return

        payload = dict(payload)
        payload.setdefault("event_id", uuid.uuid4().hex)
        self._journal_event(payload)
        self._log_diagnostic(
            f"critical event {payload.get('type')} id={payload['event_id']}"
        )

        # Channel 1: the bounded critical queue, drained first by the UI.
        if not self._put_event(self.critical_events, payload):
            # Full: drop its oldest item, keep the event in the journal, and
            # tell the UI that it must reconcile its state with the run store.
            try:
                self.critical_events.get_nowait()
                self._critical_gap += 1
            except queue.Empty:
                pass
            if not self._put_event(self.critical_events, payload):
                self._critical_gap += 1
            self._report_gap()

        # Channel 2: the normal queue, so a consumer that reads only that
        # queue still sees the event. Both copies carry the same event_id,
        # and the UI drops the second copy on that id, so a user sees one
        # notification.
        if not self._put_event(self.events, payload):
            improved = False
            while not improved:
                try:
                    stale = self.events.get_nowait()
                except queue.Empty:
                    break
                if self._is_critical_event(stale):
                    # Put the critical event back and stop looking.
                    self._put_event(self.events, stale)
                    break
                improved = self._put_event(self.events, payload)
            if not improved:
                self._critical_gap += 1
                self._report_gap()

    def _journal_event(self, payload):
        if self.critical_log is None:
            return
        try:
            before = self.critical_log.dropped_records()
            self.critical_log.append(payload)
            after = self.critical_log.dropped_records()
            if after > before:
                self._critical_gap += after - before
                self._report_gap()
        except Exception:
            pass

    def _report_gap(self):
        """Tell the UI that delivery was incomplete, so it must reconcile."""
        if self._critical_gap <= self._critical_gap_reported:
            return
        gap = self._critical_gap - self._critical_gap_reported
        self._critical_gap_reported = self._critical_gap
        self._put_event(
            self.events,
            {
                "type": EVENT_EVENT_GAP,
                "ok": True,
                "dropped_events": gap,
                "reconcile": True,
                "message": (
                    "Some Saarthi notifications could not be delivered. "
                    "Refreshing run state from Saarthi."
                ),
            },
        )

    def acknowledge_event(self, event_id) -> bool:
        """Mark one critical event as shown by the UI. Stops re-delivery."""
        if self.critical_log is None or not isinstance(event_id, str):
            return False
        try:
            return bool(self.critical_log.mark_delivered(event_id))
        except Exception:
            return False

    def event_gap(self) -> int:
        with self._lock:
            return self._critical_gap

    def pending_critical_events(self):
        if self.critical_log is None:
            return []
        try:
            return self.critical_log.pending()
        except Exception:
            return []

    def _redeliver_critical_events(self):
        """Re-deliver journal records the UI never acknowledged.

        The same ``event_id`` is reused, so the UI can drop an event it has
        already shown. Delivery stops at the queue cap; the rest stay in the
        journal for the next start.
        """
        for record in self.pending_critical_events():
            if self._stop.is_set():
                return
            if record.get("type") not in CRITICAL_EVENT_TYPES:
                continue
            record = dict(record)
            record["recovered"] = True
            if not self._put_event(self.critical_events, record):
                return
            self._recovered_events += 1

    def _is_critical_event(self, event) -> bool:
        return (
            isinstance(event, dict)
            and event.get("type") in CRITICAL_EVENT_TYPES
        )

    def _error_payload(self, error):
        if isinstance(error, SaarthiConfigurationError):
            message = redact_token(str(error), self.config.host_token)
            if not message:
                message = "Saarthi configuration is not usable."
            return {
                "category": "configuration",
                "message": message,
                "status_code": None,
                "code": None,
                "request_id": None,
                "retry_after": None,
            }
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
        self._schedule_submission_monitoring(result)

    def _schedule_submission_monitoring(self, result):
        get_run = getattr(self.client, "get_run", None)
        if not callable(get_run):
            return
        run_id = getattr(result, "run_id", None)
        try:
            clean_id = validate_run_id(run_id)
        except SaarthiValidationError:
            return
        project = _normalize_monitor_project(getattr(result, "project", None))
        description = redact_long_text(
            getattr(result, "task_description", "") or "",
            self.config.host_token,
            5000,
        )
        status = getattr(result, "status", "")
        if status not in RUN_STATUSES:
            status = ""
        self._add_monitor(
            clean_id,
            project,
            description,
            status,
            0,
            "",
            recovered=False,
            auto_started=True,
        )

    def _add_monitor(
        self,
        run_id,
        project,
        task_description,
        status,
        last_step_seq,
        last_step_action,
        *,
        recovered=False,
        auto_started=False,
    ):
        with self._lock:
            if self._stop.is_set() or run_id in self._monitors:
                return False
            monitor = _RunMonitor(
                run_id=run_id,
                project=project,
                task_description=task_description,
                status=status,
                last_step_seq=last_step_seq,
                last_step_action=last_step_action,
                next_poll=time.monotonic(),
                recovered=recovered,
            )
            self._monitors[run_id] = monitor
        self._persist_monitor(monitor, "watching")
        if self._stop.is_set():
            return True
        self._emit(
            {
                "type": EVENT_RUN_MONITORING_STARTED,
                "ok": True,
                "run_id": monitor.run_id,
                "project": monitor.project,
                "task_description": monitor.task_description,
                "status": monitor.status or None,
                "poll_interval": self.config.poll_interval,
                "last_step_seq": monitor.last_step_seq,
                "last_step_action": monitor.last_step_action or None,
                "recovered": recovered,
                "auto_started": auto_started,
                "message": f"Monitoring started for Saarthi run {monitor.run_id}.",
            }
        )
        return True

    def _emit_run_history(self):
        """Emit safe saved run records so history survives a restart.

        Only fields already stored by ``RunMonitorStore`` are sent. No run
        output, token or step text is added. The list is capped so the event
        stays small.
        """
        try:
            records = self.run_store.records()
        except Exception:
            records = []
        rows = []
        for record in records:
            if not isinstance(record, dict):
                continue
            try:
                run_id = validate_run_id(record.get("run_id"))
            except SaarthiValidationError:
                continue
            status = record.get("last_status")
            if status not in RUN_STATUSES:
                status = ""
            step_seq = record.get("last_step_seq", 0)
            if (
                isinstance(step_seq, bool)
                or not isinstance(step_seq, int)
                or step_seq < 0
            ):
                step_seq = 0
            step_action = record.get("last_step_action") or ""
            if not isinstance(step_action, str):
                step_action = ""
            updated = record.get("last_update")
            if isinstance(updated, bool) or not isinstance(updated, (int, float)):
                updated = 0.0
            rows.append(
                {
                    "run_id": run_id,
                    "project": _normalize_monitor_project(
                        record.get("project")
                    ),
                    "task_description": redact_long_text(
                        record.get("task_description") or "",
                        self.config.host_token,
                        5000,
                    ),
                    "status": status,
                    "last_step_seq": step_seq,
                    "last_step_action": step_action,
                    "monitoring_state": record.get("monitoring_state") or "",
                    "last_update": float(updated),
                }
            )
        if not rows:
            return
        rows.sort(key=lambda item: item["last_update"])
        self._emit(
            {
                "type": EVENT_RUN_HISTORY,
                "ok": True,
                "runs": rows[-100:],
            }
        )

    def _recover_monitors(self):
        with self._lock:
            if self._recovery_loaded:
                return
            self._recovery_loaded = True
        try:
            records = self.run_store.records()
        except Exception:
            records = []
        for record in records:
            if self._stop.is_set():
                return
            if not isinstance(record, dict):
                continue
            if record.get("monitoring_state") != "watching":
                continue
            status = record.get("last_status")
            if status not in RUN_STATUSES:
                status = ""
            if status in TERMINAL_RUN_STATUSES:
                continue
            try:
                run_id = validate_run_id(record.get("run_id"))
            except SaarthiValidationError:
                continue
            project = _normalize_monitor_project(record.get("project"))
            description = redact_long_text(
                record.get("task_description") or "",
                self.config.host_token,
                5000,
            )
            step_seq = record.get("last_step_seq", 0)
            if (
                isinstance(step_seq, bool)
                or not isinstance(step_seq, int)
                or step_seq < 0
            ):
                step_seq = 0
            step_action = record.get("last_step_action") or ""
            if not isinstance(step_action, str):
                step_action = ""
            self._add_monitor(
                run_id,
                project,
                description,
                status,
                step_seq,
                step_action,
                recovered=True,
            )

    def _persist_monitor(self, monitor, state):
        record = {
            "run_id": monitor.run_id,
            "project": monitor.project,
            "task_description": redact_long_text(
                monitor.task_description, self.config.host_token, 5000
            ),
            "last_status": monitor.status if monitor.status in RUN_STATUSES else "",
            "last_step_seq": monitor.last_step_seq,
            "last_step_action": monitor.last_step_action,
            "monitoring_state": state,
            "last_update": time.time(),
        }
        try:
            self.run_store.upsert(record)
        except Exception:
            pass

    def _next_due_monitor(self):
        now = time.monotonic()
        with self._lock:
            monitors = list(self._monitors.values())
        due = [monitor for monitor in monitors if monitor.next_poll <= now]
        if not due:
            return None
        return min(due, key=lambda monitor: (monitor.next_poll, monitor.run_id))

    def _next_monitor_due_time(self):
        with self._lock:
            if not self._monitors:
                return None
            return min(
                monitor.next_poll for monitor in self._monitors.values()
            )

    def _poll_run(self, monitor):
        if self._stop.is_set():
            return
        try:
            detail = self.client.get_run(monitor.run_id)
        except SaarthiConfigurationError as error:
            if not self._stop.is_set():
                self._handle_monitor_error(monitor, error)
            return
        except SaarthiError as error:
            if not self._stop.is_set():
                self._handle_monitor_error(monitor, error)
            return
        except Exception:
            if not self._stop.is_set():
                self._handle_monitor_error(
                    monitor,
                    SaarthiInvalidResponseError(
                        "Saarthi run monitoring could not complete."
                    ),
                )
            return
        if self._stop.is_set():
            return
        if not isinstance(detail, RunDetail):
            self._handle_monitor_error(
                monitor,
                SaarthiInvalidResponseError(
                    "Saarthi run detail response is invalid."
                ),
            )
            return
        if detail.id != monitor.run_id:
            self._handle_monitor_error(
                monitor,
                SaarthiInvalidResponseError(
                    "Saarthi run detail response returned a different run ID.",
                    reason="run_id_mismatch",
                ),
            )
            return
        if (
            monitor.project
            and monitor.project.get("id")
            and detail.project_id != monitor.project.get("id")
        ):
            self._handle_monitor_error(
                monitor,
                SaarthiInvalidResponseError(
                    "Saarthi run belongs to a different project than the "
                    "monitored submission.",
                    reason="project_mismatch",
                ),
            )
            return
        self._apply_run_detail(monitor, detail)

    def _monitor_error_event(
        self,
        monitor,
        error,
        *,
        retrying,
        monitoring_state,
        retry_in=None,
    ):
        error_payload = self._error_payload(error)
        if isinstance(error, SaarthiError) and hasattr(error, "reason"):
            error_payload["reason"] = getattr(error, "reason")
        if retrying:
            message = (
                "Saarthi run monitoring had a temporary error. Monitoring "
                "will retry. The task was not resubmitted."
            )
        else:
            message = (
                "Saarthi run monitoring stopped after an error. Inspect "
                "Saarthi Studio before trying again."
            )
        event = {
            "type": EVENT_RUN_MONITORING_ERROR,
            "ok": False,
            "run_id": monitor.run_id,
            "project": monitor.project,
            "task_description": monitor.task_description,
            "last_status": monitor.status or None,
            "retrying": bool(retrying),
            "monitoring_state": monitoring_state,
            "ambiguous": False,
            "error": error_payload,
            "message": message,
        }
        if retry_in is not None:
            event["retry_in"] = retry_in
        self._emit(event)

    def _emit_monitoring_stopped(self, monitor, reason, message):
        self._emit(
            {
                "type": EVENT_RUN_MONITORING_STOPPED,
                "ok": True,
                "run_id": monitor.run_id,
                "project": monitor.project,
                "task_description": monitor.task_description,
                "status": monitor.status or None,
                "terminal": monitor.status in TERMINAL_RUN_STATUSES,
                "reason": reason,
                "message": message,
            }
        )

    def _handle_monitor_error(self, monitor, error):
        category = getattr(error, "category", "invalid_response")
        if isinstance(error, SaarthiConfigurationError):
            category = "configuration"
        reason = getattr(error, "reason", None)
        fatal = category in {
            "authentication",
            "forbidden",
            "not_found",
            "tls",
            "configuration",
            "validation",
        } or reason in {"run_id_mismatch", "project_mismatch"}
        if fatal:
            self._monitor_error_event(
                monitor,
                error,
                retrying=False,
                monitoring_state="stopped",
            )
            with self._lock:
                self._monitors.pop(monitor.run_id, None)
            self._persist_monitor(monitor, "stopped")
            if not self._stop.is_set():
                self._emit_monitoring_stopped(
                    monitor,
                    "fatal_error",
                    f"Monitoring stopped for Saarthi run {monitor.run_id}.",
                )
            return
        interval = self.config.poll_interval
        retry_after = getattr(error, "retry_after", None)
        if (
            category in {"rate_limit", "server"}
            and isinstance(retry_after, int)
            and retry_after > 0
        ):
            delay = max(
                interval,
                min(float(retry_after), MAX_MONITOR_RETRY_WAIT_SECONDS),
            )
        else:
            delay = interval
        monitor.consecutive_errors += 1
        monitor.next_poll = time.monotonic() + delay
        signature = (
            category,
            getattr(error, "status", None),
            getattr(error, "code", None),
            reason,
            retry_after,
        )
        if signature != monitor.last_error_key:
            monitor.last_error_key = signature
            self._monitor_error_event(
                monitor,
                error,
                retrying=True,
                monitoring_state="watching",
                retry_in=delay,
            )
        self._persist_monitor(monitor, "watching")

    def _step_summary_payload(self, step):
        return {
            "seq": step.seq,
            "action": step.action,
            "summary": step.summary,
            "status": step.status,
            "at": step.at,
            "hasCheckpoint": step.has_checkpoint,
        }

    def _emit_progress_if_changed(self, monitor, detail):
        ordered_steps = sorted(detail.steps, key=lambda step: step.seq)
        completed_steps = [
            step for step in ordered_steps if step.completed
        ]
        new_steps = [
            step for step in completed_steps if step.seq > monitor.last_step_seq
        ]
        if new_steps:
            last_step = max(new_steps, key=lambda step: step.seq)
            monitor.last_step_seq = last_step.seq
            monitor.last_step_action = last_step.action
        running_steps = [step for step in ordered_steps if step.running]
        running_step = running_steps[-1] if running_steps else None
        running_key = (
            (running_step.seq, running_step.action, running_step.summary)
            if running_step is not None
            else None
        )
        running_changed = running_key != monitor.running_step_key
        monitor.running_step_key = running_key
        if not new_steps and not running_changed:
            return False
        parts = []
        if new_steps:
            latest = new_steps[-1]
            parts.append(
                f"Saarthi completed {len(new_steps)} new step(s). "
                f"Latest completed step {latest.seq}: {latest.action} - "
                f"{latest.summary}"
            )
        if running_step is not None:
            parts.append(
                f"Current step {running_step.seq}: {running_step.action} - "
                f"{running_step.summary}"
            )
        if not parts:
            parts.append("The running step ended.")
        event = {
            "type": EVENT_RUN_PROGRESS,
            "ok": True,
            "run_id": monitor.run_id,
            "project": monitor.project,
            "task_description": monitor.task_description,
            "status": detail.status,
            "new_steps": [
                self._step_summary_payload(step) for step in new_steps
            ],
            "running_step": (
                self._step_summary_payload(running_step)
                if running_step is not None
                else None
            ),
            "completed_steps": len(completed_steps),
            "last_step_seq": monitor.last_step_seq,
            "last_step_action": monitor.last_step_action or None,
            "message": " ".join(parts),
        }
        self._emit(event)
        return True

    def _run_status_message(self, detail):
        if detail.status == "queued":
            if detail.queue_position:
                return (
                    "The task is waiting to start in Saarthi Studio. "
                    f"Queue position: {detail.queue_position}."
                )
            return "The task is waiting to start in Saarthi Studio."
        if detail.status == "running":
            return "Saarthi Studio is working on the task."
        if detail.status == "awaiting_approval":
            return (
                "Saarthi Studio needs permission to continue this run. "
                "Approval is required. JARVIS will not approve automatically."
            )
        if detail.status == "paused":
            return "The run is paused in Saarthi Studio. Monitoring continues."
        if detail.status == "succeeded":
            return "The run succeeded in Saarthi Studio."
        if detail.status == "failed":
            return "The run failed in Saarthi Studio."
        if detail.status == "cancelled":
            return "The run was cancelled in Saarthi Studio."
        if detail.status == "interrupted":
            return "The run was interrupted in Saarthi Studio."
        return "Saarthi run status changed."

    def _emit_status_changed(self, monitor, detail, previous_status):
        event = {
            "type": EVENT_RUN_STATUS_CHANGED,
            "ok": True,
            "run_id": monitor.run_id,
            "project": monitor.project,
            "task_description": monitor.task_description,
            "previous_status": previous_status or None,
            "status": detail.status,
            "terminal": detail.status in TERMINAL_RUN_STATUSES,
            "queue_position": detail.queue_position,
            "pending_action": (
                detail.pending_action.to_dict()
                if detail.pending_action is not None
                else None
            ),
            "error": detail.error,
            "message": self._run_status_message(detail),
        }
        self._emit(event)

    def _emit_approval_required(self, monitor, detail):
        pending = (
            detail.pending_action.to_dict()
            if detail.pending_action is not None
            else None
        )
        if pending and pending.get("summary"):
            detail_text = f" Request: {pending['summary']}."
        elif pending and pending.get("tag"):
            detail_text = f" Request type: {pending['tag']}."
        else:
            detail_text = " Saarthi Studio did not report request details."
        self._emit(
            {
                "type": EVENT_RUN_APPROVAL_REQUIRED,
                "ok": True,
                "run_id": monitor.run_id,
                "project": monitor.project,
                "task_description": monitor.task_description,
                "status": "awaiting_approval",
                "pending_action": pending,
                "automatic_approval": False,
                "permissions": {
                    "allowWrites": detail.allow_writes,
                    "allowCommands": detail.allow_commands,
                    "autoApprove": detail.auto_approve,
                    "allowMcp": detail.allow_mcp,
                },
                "message": (
                    "Saarthi Studio needs permission for this run. Approval "
                    "is required in Saarthi's own approval workflow. JARVIS "
                    "did not approve or reject the request."
                    + detail_text
                ),
            }
        )

    def _apply_run_detail(self, monitor, detail):
        monitor.last_error_key = None
        monitor.consecutive_errors = 0
        monitor.next_poll = time.monotonic() + self.config.poll_interval
        previous_status = monitor.status
        self._emit_progress_if_changed(monitor, detail)
        status_changed = detail.status != previous_status
        if status_changed:
            monitor.status = detail.status
            self._emit_status_changed(monitor, detail, previous_status)
        if detail.status == "awaiting_approval":
            approval_key = (
                detail.pending_action.identity()
                if detail.pending_action is not None
                else ()
            )
            if monitor.last_approval_key != approval_key:
                monitor.last_approval_key = approval_key
                self._emit_approval_required(monitor, detail)
        else:
            monitor.last_approval_key = None
        if detail.status in TERMINAL_RUN_STATUSES:
            self._handle_terminal_run(monitor, detail)
            return
        self._persist_monitor(monitor, "watching")

    def _handle_terminal_run(self, monitor, detail):
        with self._lock:
            self._monitors.pop(monitor.run_id, None)
        monitor.status = detail.status
        self._persist_monitor(monitor, "terminal")
        ordered_steps = sorted(detail.steps, key=lambda step: step.seq)
        completed_steps = [
            step for step in ordered_steps if step.completed
        ]
        base = {
            "run_id": monitor.run_id,
            "project": monitor.project,
            "task_description": monitor.task_description,
            "status": detail.status,
            "terminal": True,
            "completed_steps": len(completed_steps),
        }
        if detail.status == "succeeded":
            done_steps = [
                step
                for step in ordered_steps
                if step.action == "done" and step.completed
            ]
            done_step = done_steps[-1] if done_steps else None
            output = done_step.output if done_step is not None else None
            available = isinstance(output, str) and bool(output.strip())
            reason = None
            if done_step is None:
                reason = "missing_done_step"
            elif not available:
                reason = "missing_output"
            self._emit(
                {
                    "type": EVENT_RUN_SUCCEEDED,
                    "ok": True,
                    **base,
                    "final_output_available": available,
                    "final_output_reason": reason,
                    "message": (
                        "Saarthi run succeeded and returned final output."
                        if available
                        else "Saarthi run succeeded, but its final output "
                        "could not be retrieved."
                    ),
                }
            )
            if available:
                self._emit(
                    {
                        "type": EVENT_RUN_FINAL_OUTPUT,
                        "ok": True,
                        "run_id": monitor.run_id,
                        "project": monitor.project,
                        "task_description": monitor.task_description,
                        "received": True,
                        "available": True,
                        "output": output,
                        "step": done_step.to_dict(),
                        "message": (
                            f"Final output received from Saarthi run "
                            f"{monitor.run_id}."
                        ),
                    }
                )
            else:
                self._emit(
                    {
                        "type": EVENT_RUN_FINAL_OUTPUT,
                        "ok": False,
                        "run_id": monitor.run_id,
                        "project": monitor.project,
                        "task_description": monitor.task_description,
                        "received": False,
                        "available": False,
                        "output": None,
                        "reason": reason,
                        "message": (
                            "The run succeeded, but its final output could "
                            "not be retrieved. Inspect run "
                            f"{monitor.run_id} in Saarthi Studio."
                        ),
                    }
                )
        elif detail.status == "failed":
            error_message = redact_token(
                detail.error or "", self.config.host_token
            )
            self._emit(
                {
                    "type": EVENT_RUN_FAILED,
                    "ok": False,
                    **base,
                    "error": detail.error,
                    "error_message": error_message or None,
                    "message": (
                        "Saarthi run failed."
                        + (f" {error_message}" if error_message else "")
                    ),
                }
            )
        elif detail.status == "cancelled":
            self._emit(
                {
                    "type": EVENT_RUN_CANCELLED,
                    "ok": True,
                    "cancelled": True,
                    **base,
                    "message": "Saarthi run was cancelled.",
                }
            )
        elif detail.status == "interrupted":
            self._emit(
                {
                    "type": EVENT_RUN_INTERRUPTED,
                    "ok": False,
                    "interrupted": True,
                    **base,
                    "error": detail.error,
                    "message": (
                        "Saarthi run was interrupted. JARVIS did not restart it."
                    ),
                }
            )
        self._emit_monitoring_stopped(
            monitor,
            "terminal_status",
            f"Monitoring stopped for Saarthi run {monitor.run_id}: "
            f"{detail.status}.",
        )

    def _emit_run_control_error(self, name, operation, error):
        error_payload = self._error_payload(error)
        confirmation_id = (
            operation[1]
            if isinstance(operation, tuple) and len(operation) > 1
            else None
        )
        if name == "confirm_run_approval":
            event = {
                "type": EVENT_APPROVAL_RESULT,
                "ok": False,
                "operation": "approve_run",
                "confirmation_id": confirmation_id,
                "error": error_payload,
                "message": error_payload["message"],
            }
        elif name == "confirm_run_cancellation":
            event = {
                "type": EVENT_CANCELLATION_RESULT,
                "ok": False,
                "race": False,
                "cancelled": False,
                "operation": "cancel_run",
                "confirmation_id": confirmation_id,
                "error": error_payload,
                "message": error_payload["message"],
            }
        else:
            event = {
                "type": EVENT_ERROR,
                "ok": False,
                "operation": name,
                "ambiguous": False,
                "error": error_payload,
                "message": error_payload["message"],
            }
        self._emit(event)

    def _monitor_after_run_control(
        self, run_id, project_id, goal, status, *, replace=False
    ):
        project = None
        if isinstance(project_id, str) and project_id.strip():
            project = {
                "id": project_id,
                "name": "",
                "folder": "",
                "folder_path": "",
            }
        clean_status = status if status in RUN_STATUSES else ""
        if replace:
            with self._lock:
                self._monitors.pop(run_id, None)
        self._add_monitor(
            run_id,
            project,
            redact_long_text(
                goal if isinstance(goal, str) else "",
                self.config.host_token,
                5000,
            ),
            clean_status,
            0,
            "",
            auto_started=True,
        )

    def _handle_confirm_run_approval(self, confirmation_id, approved):
        if not isinstance(confirmation_id, str) or not confirmation_id.strip():
            self._emit_run_control_error(
                "confirm_run_approval",
                ("confirm_run_approval", confirmation_id, approved),
                SaarthiValidationError("A confirmation ID is required."),
            )
            return
        if not isinstance(approved, bool):
            self._emit_run_control_error(
                "confirm_run_approval",
                ("confirm_run_approval", confirmation_id, approved),
                SaarthiValidationError(
                    "Approval decision must be true or false."
                ),
            )
            return
        with self._lock:
            proposal = self._pending_approvals.pop(confirmation_id, None)
        if proposal is None:
            self._emit_run_control_error(
                "confirm_run_approval",
                ("confirm_run_approval", confirmation_id, approved),
                SaarthiValidationError(
                    "No matching Saarthi approval confirmation is pending."
                ),
            )
            return
        if self._stop.is_set():
            return
        confirmation = proposal.confirm(approved)
        result = self.client.decide_run_approval(
            proposal.run_id, confirmation=confirmation
        )
        if self._stop.is_set():
            return
        message = (
            "Saarthi confirmed that the requested action was approved."
            if approved
            else "Saarthi confirmed that the requested action was rejected."
        )
        self._emit(
            {
                "type": EVENT_APPROVAL_RESULT,
                "ok": True,
                "operation": "approve_run",
                "confirmation_id": confirmation_id,
                "run_id": proposal.run_id,
                "project_id": proposal.project_id,
                "task_description": proposal.goal,
                "pending_action": proposal.pending_action.to_dict(),
                "approved": approved,
                "action": result.action,
                "status": result.status,
                "result": result.to_dict(),
                "message": message,
            }
        )
        self._monitor_after_run_control(
            proposal.run_id,
            proposal.project_id,
            proposal.goal,
            result.status,
            replace=True,
        )

    def _handle_confirm_run_cancellation(self, confirmation_id):
        if not isinstance(confirmation_id, str) or not confirmation_id.strip():
            self._emit_run_control_error(
                "confirm_run_cancellation",
                ("confirm_run_cancellation", confirmation_id),
                SaarthiValidationError("A confirmation ID is required."),
            )
            return
        with self._lock:
            proposal = self._pending_cancellations.pop(confirmation_id, None)
        if proposal is None:
            self._emit_run_control_error(
                "confirm_run_cancellation",
                ("confirm_run_cancellation", confirmation_id),
                SaarthiValidationError(
                    "No matching Saarthi cancellation confirmation is pending."
                ),
            )
            return
        if self._stop.is_set():
            return
        confirmation = proposal.confirm(True)
        try:
            result = self.client.cancel_run(
                proposal.run_id, confirmation=confirmation
            )
        except SaarthiHttpError as error:
            if getattr(error, "status", None) != 400:
                raise
            current_status = ""
            goal = proposal.goal
            try:
                detail = self.client.get_run(proposal.run_id)
            except Exception:
                detail = None
            if detail is not None:
                current_status = detail.status
                goal = detail.goal
            if self._stop.is_set():
                return
            self._emit(
                {
                    "type": EVENT_CANCELLATION_RACE,
                    "ok": False,
                    "race": True,
                    "cancelled": False,
                    "operation": "cancel_run",
                    "confirmation_id": confirmation_id,
                    "run_id": proposal.run_id,
                    "status": current_status,
                    "terminal": current_status in TERMINAL_RUN_STATUSES,
                    "message": (
                        "The run was no longer active when cancellation "
                        "arrived. Saarthi did not cancel it. Its current "
                        "status is being refreshed."
                    ),
                }
            )
            self._monitor_after_run_control(
                proposal.run_id,
                proposal.project_id,
                goal,
                current_status,
                replace=True,
            )
            return
        if self._stop.is_set():
            return
        self._emit(
            {
                "type": EVENT_CANCELLATION_RESULT,
                "ok": True,
                "race": False,
                "cancelled": True,
                "operation": "cancel_run",
                "confirmation_id": confirmation_id,
                "run_id": proposal.run_id,
                "project_id": proposal.project_id,
                "task_description": proposal.goal,
                "status": result.status,
                "result": result.to_dict(),
                "message": "Saarthi confirmed that the run was cancelled.",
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
            elif name == "monitor_run":
                (
                    _,
                    run_id,
                    project,
                    task_description,
                    initial_status,
                    last_step_seq,
                    last_step_action,
                ) = operation
                try:
                    clean_id = validate_run_id(run_id)
                except SaarthiValidationError as error:
                    temp = _RunMonitor(
                        run_id=run_id[:128] if isinstance(run_id, str) else "",
                        project=None,
                        task_description="",
                        status="",
                        last_step_seq=0,
                        last_step_action="",
                        next_poll=0.0,
                    )
                    self._monitor_error_event(
                        temp,
                        error,
                        retrying=False,
                        monitoring_state="stopped",
                    )
                else:
                    description = (
                        redact_long_text(
                            task_description,
                            self.config.host_token,
                            5000,
                        )
                        if isinstance(task_description, str)
                        else ""
                    )
                    status = (
                        initial_status
                        if initial_status in RUN_STATUSES
                        else ""
                    )
                    step_seq = last_step_seq
                    if (
                        isinstance(step_seq, bool)
                        or not isinstance(step_seq, int)
                        or step_seq < 0
                    ):
                        step_seq = 0
                    step_action = (
                        last_step_action
                        if isinstance(last_step_action, str)
                        else ""
                    )
                    self._add_monitor(
                        clean_id,
                        _normalize_monitor_project(project),
                        description,
                        status,
                        step_seq,
                        step_action,
                    )
            elif name == "stop_monitor":
                _, run_id = operation
                with self._lock:
                    monitor = (
                        self._monitors.pop(run_id, None)
                        if isinstance(run_id, str)
                        else None
                    )
                if monitor is not None:
                    self._persist_monitor(monitor, "stopped")
                    if not self._stop.is_set():
                        self._emit_monitoring_stopped(
                            monitor,
                            "requested",
                            f"Monitoring stopped for Saarthi run "
                            f"{monitor.run_id}.",
                        )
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
            elif name == "prepare_run_approval":
                _, run_id = operation
                proposal = self.client.prepare_run_approval(run_id)
                if self._stop.is_set():
                    return
                with self._lock:
                    self._pending_approvals[proposal.confirmation_id] = proposal
                self._emit(
                    {
                        "type": EVENT_APPROVAL_CONFIRMATION,
                        "ok": True,
                        "confirmation_id": proposal.confirmation_id,
                        "requires_confirmation": True,
                        "prompt": proposal.prompt,
                        **proposal.to_dict(),
                    }
                )
            elif name == "confirm_run_approval":
                _, confirmation_id, approved = operation
                self._handle_confirm_run_approval(confirmation_id, approved)
            elif name == "prepare_run_cancellation":
                _, run_id = operation
                proposal = self.client.prepare_run_cancellation(run_id)
                if self._stop.is_set():
                    return
                with self._lock:
                    self._pending_cancellations[proposal.confirmation_id] = proposal
                self._emit(
                    {
                        "type": EVENT_CANCELLATION_CONFIRMATION,
                        "ok": True,
                        "confirmation_id": proposal.confirmation_id,
                        "requires_confirmation": True,
                        "prompt": proposal.prompt,
                        **proposal.to_dict(),
                    }
                )
            elif name == "confirm_run_cancellation":
                _, confirmation_id = operation
                self._handle_confirm_run_cancellation(confirmation_id)
        except Exception as error:
            if not self._stop.is_set():
                if name in ("prepare_run_approval", "confirm_run_approval"):
                    self._emit_run_control_error(name, operation, error)
                elif name in (
                    "prepare_run_cancellation",
                    "confirm_run_cancellation",
                ):
                    self._emit_run_control_error(name, operation, error)
                elif name == "prepare_task_submission":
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
                elif name == "monitor_run":
                    run_id = (
                        operation[1]
                        if isinstance(operation, tuple) and len(operation) > 1
                        else ""
                    )
                    temp = _RunMonitor(
                        run_id=run_id[:128] if isinstance(run_id, str) else "",
                        project=None,
                        task_description="",
                        status="",
                        last_step_seq=0,
                        last_step_action="",
                        next_poll=0.0,
                    )
                    self._monitor_error_event(
                        temp,
                        error,
                        retrying=False,
                        monitoring_state="stopped",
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
            self._recover_monitors()
            self._redeliver_critical_events()
            self._emit_run_history()
            while not self._stop.is_set():
                self._wake.clear()
                item = self._pop_operation()
                if item is not None:
                    self._execute_operation(*item)
                    continue

                due_monitor = self._next_due_monitor()
                if due_monitor is not None:
                    self._poll_run(due_monitor)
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
                    self._log_diagnostic(
                        "connection check reachable=%s authenticated=%s error=%s"
                        % (
                            bool(status.reachable),
                            bool(status.authenticated),
                            status.error_category or "none",
                        )
                    )
                    status_dict = status.to_dict()
                    safe_dict = _redact_value(status_dict, self.config.host_token)
                    with self._lock:
                        self._last_status = safe_dict
                    try:
                        self.events.put(
                            {"type": self.event_type, "status": safe_dict}
                        )
                    except queue.Full:
                        # Drop oldest event to make room.
                        try:
                            self.events.get_nowait()
                        except queue.Empty:
                            pass
                        self.events.put(
                            {"type": self.event_type, "status": safe_dict}
                        )
                    except Exception:
                        pass
                    continue

                timeout = max(0.0, next_check - time.monotonic())
                next_monitor_due = self._next_monitor_due_time()
                if next_monitor_due is not None:
                    timeout = max(
                        0.0,
                        min(timeout, next_monitor_due - time.monotonic()),
                    )
                if timeout > 0:
                    self._wake.wait(timeout)
        except Exception as error:
            if not self._stop.is_set():
                try:
                    self._emit(
                        {
                            "type": EVENT_ERROR,
                            "ok": False,
                            "operation": "worker",
                            "ambiguous": False,
                            "error": {
                                "category": "invalid_response",
                                "message": "Saarthi background worker stopped unexpectedly.",
                                "status_code": None,
                                "code": None,
                                "request_id": None,
                                "retry_after": None,
                            },
                            "message": (
                                "Saarthi background worker stopped unexpectedly. "
                                "Restart JARVIS if the problem persists."
                            ),
                        }
                    )
                except Exception:
                    pass
        finally:
            try:
                self.client.close()
            except Exception:
                pass
            with self._lock:
                self._pending_activation = None
                self._pending_submission = None
                self._pending_approvals = {}
                self._pending_cancellations = {}
                self._running = False
                self._checking = False
                self._thread = None


def _normalize_monitor_project(value):
    if isinstance(value, ProjectIdentity):
        value = value.to_dict()
    if not isinstance(value, dict):
        return None
    project = {
        "id": value.get("id") if isinstance(value.get("id"), str) else "",
        "name": value.get("name") if isinstance(value.get("name"), str) else "",
        "folder": (
            value.get("folder") if isinstance(value.get("folder"), str) else ""
        ),
        "folder_path": (
            value.get("folder_path")
            if isinstance(value.get("folder_path"), str)
            else ""
        ),
    }
    if not project["id"].strip():
        return None
    return project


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

"""Pure UI state and chat guidance for the Saarthi Studio integration.

This module imports no Qt modules and never performs network or worker calls.
The Qt panel and the main JARVIS window feed background events into
``SaarthiUiModel`` and render the result. Keeping the decisions here makes the
UI rules testable without a display and keeps widgets away from the API.
"""

import re
import time


RUN_STATUS_LABELS = {
    "queued": "Queued",
    "running": "Running",
    "awaiting_approval": "Awaiting approval",
    "paused": "Paused",
    "succeeded": "Succeeded",
    "failed": "Failed",
    "cancelled": "Cancelled",
    "interrupted": "Interrupted",
}

RUN_STATUS_KINDS = {
    "queued": "info",
    "running": "info",
    "awaiting_approval": "warning",
    "paused": "muted",
    "succeeded": "ok",
    "failed": "error",
    "cancelled": "muted",
    "interrupted": "warning",
}

RUN_STATUSES = frozenset(RUN_STATUS_LABELS)

RUN_STATUS_SYMBOLS = {
    "queued": "◷",
    "running": "▶",
    "awaiting_approval": "!",
    "paused": "Ⅱ",
    "succeeded": "✓",
    "failed": "✕",
    "cancelled": "⊘",
    "interrupted": "!",
}

CONNECTION_LABELS = {
    "disabled": ("Disabled", "muted"),
    "disconnected": ("Disconnected", "muted"),
    "connecting": ("Connecting…", "info"),
    "connected": ("Connected", "ok"),
    "auth_failed": ("Authentication failed", "error"),
    "tls_failed": ("TLS verification failed", "error"),
    "server_unavailable": ("Server unavailable", "warning"),
}

ACTIVE_CANCELLABLE_STATUSES = frozenset(
    {"queued", "running", "awaiting_approval", "paused"}
)
TERMINAL_RUN_STATUSES = frozenset(
    {"succeeded", "failed", "cancelled", "interrupted"}
)

_DEV_ACTION = re.compile(
    r"(?i)(?:^|[.!?]\s+|please\s+|jarvis[,:]?\s+|"
    r"(?:can|could|would|will)\s+you\s+|i\s+(?:want|need)\s+you\s+to\s+|"
    r"help\s+me\s+)"
    r"(build|create|develop|implement|make|write|code|generate|scaffold|"
    r"add|refactor|fix|debug)\b"
)
_DEV_OBJECT = re.compile(
    r"(?i)\b(app|application|website|web\s+app|web\s+site|api|cli|script|"
    r"program|system|project|feature|database|backend|frontend|component|"
    r"tool|bot|game|service|dashboard|interface|library|module|python|"
    r"javascript|typescript|react|node|sqlite|sql|html|css|java|rust|go)\b"
)
_QUESTION_ONLY = re.compile(
    r"(?i)^\s*(what|why|how|who|when|where|which|explain|teach|tell|"
    r"describe|define|compare|summari[sz]e)\b"
)
_HOW_TO = re.compile(r"(?i)\bhow\s+(do|can|should|would)\s+(i|you|we)\b")


def detect_development_request(text) -> bool:
    """Return True only for a clear request to build or change software."""

    value = " ".join(str(text or "").split())
    if not value:
        return False
    if _QUESTION_ONLY.match(value) or _HOW_TO.search(value):
        return False
    if not _DEV_ACTION.search(value):
        return False
    return bool(_DEV_OBJECT.search(value))


def connection_view(enabled, status, checking=False):
    """Map worker connection state to a clear label, kind and key."""

    if not enabled:
        key = "disabled"
    elif checking:
        key = "connecting"
    elif not isinstance(status, dict):
        key = "disconnected"
    elif status.get("ready") is True and status.get("error_category") is None:
        key = "connected"
    elif status.get("error_category") == "tls":
        key = "tls_failed"
    elif status.get("error_category") in ("authentication", "forbidden"):
        key = "auth_failed"
    elif status.get("error_category"):
        key = "server_unavailable"
    else:
        key = "disconnected"
    label, kind = CONNECTION_LABELS[key]
    return {"key": key, "label": label, "kind": kind}


def run_status_label(status):
    return RUN_STATUS_LABELS.get(status, "Unknown")


def run_status_kind(status):
    return RUN_STATUS_KINDS.get(status, "muted")


def run_status_symbol(status):
    return RUN_STATUS_SYMBOLS.get(status, "•")


def _project_brief(project):
    if not isinstance(project, dict):
        return None
    project_id = str(project.get("id") or "").strip()
    if not project_id:
        return None
    return {
        "id": project_id,
        "name": str(project.get("name") or "").strip(),
        "folder": str(project.get("folder") or "").strip(),
        "folder_path": str(project.get("folder_path") or "").strip(),
    }


def _safe_text(value):
    return str(value or "").strip()


def _permission_text(permissions):
    data = permissions if isinstance(permissions, dict) else {}
    return (
        f"File writes: {'allowed' if data.get('allowWrites') else 'not allowed'}\n"
        f"Commands: {'allowed' if data.get('allowCommands') else 'not allowed'}\n"
        f"Automatic approval: {'on' if data.get('autoApprove') else 'off'}\n"
        f"MCP: {'allowed' if data.get('allowMcp') else 'not allowed'}"
    )


class SaarthiUiModel:
    """Holds UI-safe Saarthi state built only from background events."""

    def __init__(self, *, enabled=False, host_url="", tls_status=""):
        self.enabled = bool(enabled)
        self.host_url = str(host_url or "")
        self.tls_status = str(tls_status or "TLS verification on")
        self.checking = False
        self.status = {}
        self.connection = connection_view(self.enabled, None)
        self.last_connected_at = None
        self.connection_error = ""
        self.projects = []
        self.active_project_id = ""
        self.selected_project_id = ""
        self.project_message = ""
        self.project_error = ""
        self.activation_confirmation = None
        self.submission_confirmation = None
        self.approval_confirmation = None
        self.cancellation_confirmation = None
        self.submission_state = "idle"
        self.last_error = ""
        self.runs = {}
        self.draft_task = ""
        self._notified = set()
        self._chatted = set()
        self._last_ready = False
        self._ever_connected = False
        self._disconnect_count = 0

    # -- connection ----------------------------------------------------
    @property
    def connected(self):
        return self.connection["key"] == "connected"

    def begin_check(self):
        if self.enabled:
            self.checking = True
            self.connection = connection_view(True, self.status, checking=True)

    def connection_label(self):
        return self.connection["label"]

    # -- project selection --------------------------------------------
    def select_project(self, project_id):
        project_id = str(project_id or "")
        if any(item.get("id") == project_id for item in self.projects):
            self.selected_project_id = project_id
            return True
        return False

    def project_name(self, project_id=None):
        wanted = str(project_id or self.selected_project_id or "")
        for item in self.projects:
            if item.get("id") == wanted:
                return item.get("name") or item.get("folder") or wanted
        return ""

    def active_project(self):
        for item in self.projects:
            if item.get("id") == self.active_project_id:
                return item
        return None

    def selected_project(self):
        for item in self.projects:
            if item.get("id") == self.selected_project_id:
                return item
        return None

    def run(self, run_id):
        return self.runs.get(str(run_id or ""))

    def sorted_runs(self):
        return sorted(
            self.runs.values(),
            key=lambda item: (item.get("updated_ts", 0.0), item.get("run_id", "")),
            reverse=True,
        )

    # -- events --------------------------------------------------------
    def apply_event(self, event):
        """Apply one event. Returns notifications, chat lines, voice flag."""

        out = {"notify": [], "chat": [], "voice": False, "changed": False}
        if not isinstance(event, dict):
            return out
        kind = event.get("type")

        if kind == "saarthi_event_gap":
            # Event delivery was incomplete. State recovery is separate from
            # delivery: the page refreshes run state from the run store, which
            # the worker keeps up to date. Nothing is guessed from the gap.
            self.gap_detected = getattr(self, "gap_detected", 0) + 1
            self.task_message = (
                "Some Saarthi notifications were not delivered. "
                "Run state was refreshed from Saarthi."
            )
            out["changed"] = True
            return out

        if kind == "saarthi_status":
            self._handle_status(event, out)
        elif kind == "saarthi_projects":
            self._handle_projects(event, out)
        elif kind == "saarthi_project_created":
            self._handle_project_created(event, out)
        elif kind == "saarthi_activation_confirmation_required":
            self.activation_confirmation = {
                "confirmation_id": _safe_text(event.get("confirmation_id")),
                "project": _project_brief(event.get("project")),
                "prompt": _safe_text(event.get("prompt")),
            }
            out["changed"] = True
        elif kind == "saarthi_activation_cancelled":
            self.activation_confirmation = None
            self.project_message = "Workspace activation was cancelled."
            out["changed"] = True
        elif kind == "saarthi_activation":
            self.activation_confirmation = None
            project = _project_brief(event.get("project"))
            workspace_open = event.get("workspace_open") is True and (
                event.get("workspace") is None
                or event.get("workspace", {}).get("open") is True
            )
            if event.get("ok") is True and workspace_open and project:
                self.active_project_id = project["id"]
                if not any(
                    item.get("id") == project["id"] for item in self.projects
                ):
                    self.projects.append(project)
                self.selected_project_id = project["id"]
                self.project_message = (
                    f"Active Saarthi workspace: {project['name'] or project['id']} "
                    f"({project['folder_path'] or project['folder'] or project['id']})."
                )
                self.project_error = ""
                self.last_error = ""
            else:
                self.project_error = (
                    "Saarthi did not confirm that the workspace opened. "
                    "The active workspace was not changed in JARVIS."
                )
            out["changed"] = True
        elif kind == "saarthi_error":
            self._handle_error(event, out)
        elif kind == "saarthi_submission_confirmation_required":
            self.submission_confirmation = {
                "confirmation_id": _safe_text(event.get("confirmation_id")),
                "project": _project_brief(event.get("project")),
                "task_description": _safe_text(event.get("task_description")),
                "permissions": dict(event.get("permissions") or {}),
                "prompt": _safe_text(event.get("prompt")),
            }
            out["changed"] = True
        elif kind == "saarthi_submission_started":
            self.submission_confirmation = None
            self.submission_state = "submitting"
            out["changed"] = True
        elif kind == "saarthi_submission_succeeded":
            self._handle_submission_succeeded(event, out)
        elif kind == "saarthi_submission_failed":
            self._handle_submission_failed(event, out)
        elif kind == "saarthi_submission_outcome_unknown":
            self._handle_submission_unknown(event, out)
        elif kind == "saarthi_submission_cancelled":
            self.submission_confirmation = None
            self.submission_state = "cancelled"
            out["changed"] = True
        elif kind == "saarthi_run_monitoring_started":
            self._ensure_run(event)
            out["changed"] = True
        elif kind == "saarthi_run_status_changed":
            self._handle_run_status(event, out)
        elif kind == "saarthi_run_progress":
            self._handle_run_progress(event, out)
        elif kind == "saarthi_run_approval_required":
            self._handle_run_approval(event, out)
        elif kind == "saarthi_run_succeeded":
            self._handle_run_terminal(event, out, "succeeded")
        elif kind == "saarthi_run_failed":
            self._handle_run_terminal(event, out, "failed")
        elif kind == "saarthi_run_cancelled":
            self._handle_run_terminal(event, out, "cancelled")
        elif kind == "saarthi_run_interrupted":
            self._handle_run_terminal(event, out, "interrupted")
        elif kind == "saarthi_run_final_output":
            self._handle_final_output(event, out)
        elif kind == "saarthi_run_monitoring_error":
            self._handle_monitoring_error(event, out)
        elif kind == "saarthi_run_monitoring_stopped":
            record = self._ensure_run(event)
            record["monitoring_state"] = "stopped"
            record["monitoring_reason"] = _safe_text(event.get("reason"))
            out["changed"] = True
        elif kind == "saarthi_approval_confirmation_required":
            self.approval_confirmation = self._confirmation(event)
            out["changed"] = True
        elif kind == "saarthi_approval_result":
            self._handle_approval_result(event, out)
        elif kind == "saarthi_cancellation_confirmation_required":
            self.cancellation_confirmation = self._confirmation(event)
            out["changed"] = True
        elif kind == "saarthi_cancellation_result":
            self._handle_cancellation_result(event, out)
        elif kind == "saarthi_cancellation_race":
            self._handle_cancellation_race(event, out)

        return out

    # -- individual event handlers ------------------------------------
    def _handle_status(self, event, out):
        status = event.get("status")
        if not isinstance(status, dict):
            status = {}
        self.status = status
        self.checking = False
        previous = self.connection["key"]
        self.connection = connection_view(self.enabled, status)
        now = self.connection["key"]
        self.connection_error = (
            _safe_text(status.get("error_message"))
            if now in ("auth_failed", "tls_failed", "server_unavailable")
            else ""
        )
        if now == "connected":
            self.last_connected_at = time.time()
            if not self._last_ready and self._ever_connected:
                self._notify_once(
                    out,
                    "connection:restored:" + str(self._disconnect_count),
                    "Saarthi Studio connection restored.",
                    "ok",
                )
            self._last_ready = True
            self._ever_connected = True
        else:
            if self._last_ready:
                self._disconnect_count += 1
                self._last_ready = False
                self._notify_once(
                    out,
                    "connection:lost:" + str(self._disconnect_count),
                    "Saarthi Studio connection lost. "
                    + (self.connection_error or self.connection["label"]),
                    "warning",
                    voice=True,
                )
        out["changed"] = True

    def _handle_projects(self, event, out):
        projects = []
        for raw in event.get("projects") or []:
            brief = _project_brief(raw)
            if brief is not None:
                projects.append(brief)
        self.projects = projects
        self.active_project_id = _safe_text(event.get("active"))
        ids = {item["id"] for item in projects}
        if self.selected_project_id not in ids:
            if self.active_project_id in ids:
                self.selected_project_id = self.active_project_id
            elif projects:
                self.selected_project_id = projects[0]["id"]
            else:
                self.selected_project_id = ""
        self.project_error = ""
        out["changed"] = True

    def _handle_project_created(self, event, out):
        project = _project_brief(event.get("project"))
        if project is not None:
            self.projects = [
                item for item in self.projects if item["id"] != project["id"]
            ]
            self.projects.append(project)
            self.selected_project_id = project["id"]
            self.project_message = (
                f"Created Saarthi project {project['name'] or project['id']}. "
                "It is not active until you confirm activation."
            )
            self.project_error = ""
        out["changed"] = True

    def _handle_error(self, event, out):
        error = event.get("error")
        if isinstance(error, dict):
            message = _safe_text(error.get("message"))
        else:
            message = _safe_text(event.get("message"))
        operation = _safe_text(event.get("operation"))
        if not message:
            message = "Saarthi operation could not complete."
        self.last_error = message
        if operation:
            self.last_error = f"{operation.replace('_', ' ')}: {message}"
        self.checking = False
        out["changed"] = True
        out["chat"].append(
            ("saarthi:error:" + operation + ":" + message,
             f"Saarthi Studio could not complete that request. {message}"),
        )

    def _handle_submission_succeeded(self, event, out):
        self.submission_confirmation = None
        self.submission_state = "submitted"
        self.last_error = ""
        run_id = _safe_text(event.get("run_id"))
        record = self._ensure_run(event)
        record["status"] = _safe_text(event.get("status")) or record.get("status") or "queued"
        if event.get("adopted_existing"):
            record["adopted_existing"] = True
        project = record.get("project") or {}
        name = project.get("name") or project.get("id") or "the Saarthi project"
        text = (
            f"Task submitted to Saarthi Studio for project {name}. "
            f"Run ID: {run_id}. Status: {run_status_label(record['status'])}."
        )
        self._notify_once(out, f"submitted:{run_id}", text, "ok")
        self._chat_once(out, f"submitted:{run_id}", text)
        out["changed"] = True

    def _handle_submission_failed(self, event, out):
        stage = _safe_text(event.get("stage"))
        if stage == "submit":
            self.submission_confirmation = None
        self.submission_state = "failed"
        error = event.get("error") if isinstance(event.get("error"), dict) else {}
        message = _safe_text(error.get("message")) or "Task was not submitted."
        self.last_error = message
        scope = "prepare" if stage == "prepare" else "submit"
        self._chat_once(
            out,
            f"submission-failed:{scope}:{message}",
            f"Saarthi task was not submitted. {message}",
        )
        out["changed"] = True

    def _handle_submission_unknown(self, event, out):
        self.submission_confirmation = None
        self.submission_state = "unknown"
        message = _safe_text(event.get("message")) or (
            "Task submission status is unknown. Inspect Saarthi Studio before "
            "trying again."
        )
        if not message.startswith("Task submission"):
            message = (
                "Task submission status is unknown. Inspect Saarthi Studio "
                "before trying again. " + message
            )
        self.last_error = message
        self._notify_once(
            out, "submission:unknown:" + _safe_text(event.get("confirmation_id")),
            message, "warning",
        )
        self._chat_once(
            out,
            "submission-unknown:" + _safe_text(event.get("confirmation_id")),
            message + " JARVIS will not resubmit the task automatically.",
        )
        out["changed"] = True

    def _ensure_run(self, event):
        run_id = _safe_text(event.get("run_id"))
        record = self.runs.get(run_id)
        if record is None:
            record = {
                "run_id": run_id,
                "project": _project_brief(event.get("project")),
                "task_description": _safe_text(event.get("task_description")),
                "status": _safe_text(event.get("status")),
                "queue_position": None,
                "running_step": None,
                "completed_steps": [],
                "last_update": "",
                "updated_ts": 0.0,
                "terminal": False,
                "monitoring_state": "watching",
                "final_output": None,
                "error": "",
                "pending_action": None,
                "permissions": {},
                "events": [],
            }
            self.runs[run_id] = record
        else:
            project = _project_brief(event.get("project"))
            if project:
                if not record.get("project"):
                    record["project"] = project
                else:
                    for key in ("id", "name", "folder", "folder_path"):
                        if project.get(key):
                            record["project"][key] = project[key]
            description = _safe_text(event.get("task_description"))
            if description and not record.get("task_description"):
                record["task_description"] = description
            status = _safe_text(event.get("status"))
            if status:
                record["status"] = status
        return record

    def _touch_run(self, record, event, summary):
        now = time.time()
        record["updated_ts"] = max(now, record.get("updated_ts", 0.0))
        record["last_update"] = time.strftime("%H:%M:%S", time.localtime(now))
        record["events"] = (record.get("events") or [])[-49:] + [
            {"time": record["last_update"], "summary": summary}
        ]

    def _handle_run_status(self, event, out):
        record = self._ensure_run(event)
        previous = record.get("status") or ""
        status = _safe_text(event.get("status"))
        if status:
            record["status"] = status
        record["queue_position"] = event.get("queue_position")
        permissions = record.get("permissions") or {}
        record["pending_action"] = event.get("pending_action")
        record["terminal"] = bool(event.get("terminal")) or status in TERMINAL_RUN_STATUSES
        error = _safe_text(event.get("error"))
        if error:
            record["error"] = error
        self._touch_run(
            record,
            event,
            f"Status: {run_status_label(status)}"
            + (" (queue position " + str(record["queue_position"]) + ")"
               if record.get("queue_position") else ""),
        )
        if status in ("queued", "running") and status != previous:
            title = record.get("task_description") or "Saarthi task"
            text = (
                f"Saarthi Studio started {title}."
                if status == "running"
                else f"Saarthi Studio queued {title}."
            )
            self._notify_once(out, f"run:{record['run_id']}:{status}", text, "info")
            self._chat_once(out, f"run:{record['run_id']}:started", text)
        if status in TERMINAL_RUN_STATUSES and status != "cancelled":
            pass
        if status == "awaiting_approval":
            self._handle_run_approval(event, out)
        if status in ("failed", "interrupted", "cancelled", "succeeded"):
            pass
        out["changed"] = True

    def _handle_run_progress(self, event, out):
        record = self._ensure_run(event)
        status = _safe_text(event.get("status"))
        if status:
            record["status"] = status
        running = event.get("running_step")
        record["running_step"] = running if isinstance(running, dict) else None
        new_steps = event.get("new_steps")
        added = []
        existing = list(record.get("completed_steps") or [])
        seen_seq = {step.get("seq") for step in existing if isinstance(step, dict)}
        if isinstance(new_steps, list):
            for step in new_steps:
                if not isinstance(step, dict) or step.get("seq") in seen_seq:
                    continue
                seen_seq.add(step.get("seq"))
                existing.append(step)
                added.append(step)
        record["completed_steps"] = existing
        completed = event.get("completed_steps")
        if isinstance(completed, int) and completed >= 0:
            record["completed_count"] = completed
        message = _safe_text(event.get("message"))
        self._touch_run(
            record,
            event,
            message or "Progress updated.",
        )
        if added:
            parts = []
            for step in added:
                summary = _safe_text(step.get("summary"))
                action = _safe_text(step.get("action"))
                parts.append(summary or action or f"Step {step.get('seq')}")
            seq_key = ",".join(str(step.get("seq")) for step in added)
            self._chat_once(
                out,
                f"progress:{record['run_id']}:{seq_key}",
                "Saarthi progress"
                + (
                    f" for {record['task_description']}"
                    if record.get("task_description") else ""
                )
                + ": " + "; ".join(parts),
            )
        out["changed"] = True

    def _handle_run_approval(self, event, out):
        record = self._ensure_run(event)
        record["status"] = "awaiting_approval"
        pending = event.get("pending_action")
        record["pending_action"] = pending if isinstance(pending, dict) else None
        permissions = event.get("permissions")
        if isinstance(permissions, dict):
            record["permissions"] = dict(permissions)
        self._touch_run(
            record,
            event,
            "Awaiting approval"
            + (
                f": {_safe_text(pending.get('summary')) or _safe_text(pending.get('tag'))}"
                if isinstance(pending, dict) else ""
            ),
        )
        action_text = ""
        if isinstance(pending, dict):
            action_text = _safe_text(pending.get("summary")) or _safe_text(pending.get("tag"))
        key = f"approval:{record['run_id']}:{action_text}"
        title = record.get("task_description") or "Saarthi task"
        notify_text = (
            f"Approval needed for {title}"
            + (f": {action_text}" if action_text else ".")
        )
        self._notify_once(out, key, notify_text, "warning", voice=True)
        self._chat_once(
            out,
            key,
            f"Saarthi Studio needs approval before it can continue {title}."
            + (f"\n\nRequested operation: {action_text}" if action_text else "")
            + "\n\nOpen the Saarthi page to review the request. JARVIS did not "
              "approve or reject it automatically.",
        )
        out["changed"] = True

    def _handle_run_terminal(self, event, out, status):
        record = self._ensure_run(event)
        record["status"] = status
        record["terminal"] = True
        record["pending_action"] = None
        if isinstance(event.get("completed_steps"), int):
            record["completed_count"] = event["completed_steps"]
        if status == "failed":
            error = _safe_text(event.get("error_message") or event.get("error"))
            record["error"] = error
        self._touch_run(record, event, f"Finished: {run_status_label(status)}")
        title = record.get("task_description") or "Saarthi task"
        key = f"run:{record['run_id']}:{status}"
        labels = {
            "succeeded": f"Saarthi task completed: {title}",
            "failed": f"Saarthi task failed: {title}",
            "cancelled": f"Saarthi task cancelled: {title}",
            "interrupted": f"Saarthi task was interrupted: {title}",
        }
        text = labels[status]
        if status == "failed" and record.get("error"):
            text += f". {record['error']}"
        self._notify_once(
            out, key, text,
            "ok" if status == "succeeded" else
            ("error" if status == "failed" else "warning"),
            voice=status in ("succeeded", "failed"),
        )
        if status == "cancelled":
            self._chat_once(out, key, text + " Saarthi Studio confirmed the cancellation.")
        elif status == "failed":
            self._chat_once(
                out, key,
                f"Saarthi task failed for {title}."
                + (f"\n\nError: {record['error']}" if record.get("error") else ""),
            )
        elif status == "interrupted":
            self._chat_once(
                out, key,
                f"Saarthi task was interrupted for {title}. JARVIS did not restart it."
                + (f"\n\nReason: {record['error']}" if record.get("error") else ""),
            )
        elif status == "succeeded":
            self._chat_once(out, key + ":chat", text)
        out["changed"] = True

    def _handle_final_output(self, event, out):
        record = self._ensure_run(event)
        record["status"] = "succeeded"
        record["terminal"] = True
        available = event.get("available") is True and event.get("received") is True
        output = event.get("output") if isinstance(event.get("output"), str) else None
        record["final_output"] = {
            "received": bool(event.get("received")),
            "available": bool(available and output is not None and output.strip()),
            "output": output,
            "reason": _safe_text(event.get("reason")),
        }
        self._touch_run(record, event, "Final output received" if available else "Final output unavailable")
        project = record.get("project") or {}
        title = record.get("task_description") or project.get("name") or "Saarthi task"
        key = f"run:{record['run_id']}:succeeded"
        self._notify_once(
            out, key, f"Saarthi task completed: {title}. Final result is ready.",
            "ok", voice=True,
        )
        if available and output is not None:
            project_name = project.get("name") or project.get("id") or "Unknown project"
            text = (
                f"Saarthi Studio finished the task for project {project_name}.\n\n"
                f"Task: {record.get('task_description') or title}\n"
                f"Run: {record['run_id']}\n"
                f"Status: Succeeded\n\n"
                f"{output}"
            )
        else:
            text = (
                f"Saarthi finished {title}, but its final output could not be "
                "retrieved. Nothing was invented to fill the gap."
                + (f" Reason: {record['final_output']['reason']}"
                   if record["final_output"]["reason"] else "")
            )
        self._chat_once(out, key + ":final", text)
        out["changed"] = True

    def _handle_monitoring_error(self, event, out):
        record = self._ensure_run(event)
        error = event.get("error") if isinstance(event.get("error"), dict) else {}
        message = _safe_text(error.get("message")) or "Run monitoring error."
        record["monitoring_error"] = message
        record["monitoring_state"] = "watching" if event.get("retrying") else "stopped"
        if not event.get("retrying"):
            self._notify_once(
                out, f"monitor-error:{record['run_id']}:{message}", message, "warning"
            )
        out["changed"] = True

    def _confirmation(self, event):
        return {
            "confirmation_id": _safe_text(event.get("confirmation_id")),
            "run_id": _safe_text(event.get("run_id")),
            "project_id": _safe_text(event.get("project_id")),
            "task_description": _safe_text(event.get("task_description")),
            "status": _safe_text(event.get("status")),
            "pending_action": event.get("pending_action"),
            "permissions": dict(event.get("permissions") or {}),
            "prompt": _safe_text(event.get("prompt")),
        }

    def _handle_approval_result(self, event, out):
        self.approval_confirmation = None
        run_id = _safe_text(event.get("run_id"))
        record = self.runs.get(run_id)
        if event.get("ok") is True:
            self.last_error = ""
            if record is not None:
                approved = event.get("approved") is True
                status = _safe_text(event.get("status"))
                if status:
                    record["status"] = status
                record["pending_action"] = None
                record["permissions"] = dict(event.get("permissions") or {})
                self._touch_run(
                    record,
                    event,
                    "Requested action approved" if approved else "Requested action rejected",
                )
            approved = event.get("approved") is True
            key = f"approval-result:{run_id}:{approved}:{event.get('confirmation_id')}"
            text = (
                "Saarthi Studio confirmed that the requested action was approved."
                if approved
                else "Saarthi Studio confirmed that the requested action was rejected."
            )
            self._notify_once(out, key, text, "ok" if approved else "warning")
            self._chat_once(out, key, text)
        else:
            message = _safe_text(event.get("message")) or "Approval decision failed."
            self.last_error = message
            out["chat"].append((f"approval-error:{run_id}:{message}", message))
        out["changed"] = True

    def _handle_cancellation_result(self, event, out):
        self.cancellation_confirmation = None
        run_id = _safe_text(event.get("run_id")) or _safe_text(event.get("confirmation_id"))
        record = self.runs.get(run_id)
        if event.get("ok") is True and event.get("cancelled") is True:
            self.last_error = ""
            if record is not None:
                record["status"] = "cancelled"
                record["terminal"] = True
                record["pending_action"] = None
                self._touch_run(record, event, "Cancelled by user")
            text = "Saarthi Studio confirmed that the run was cancelled."
            key = f"run:{run_id}:cancelled"
            self._notify_once(out, key, text, "warning")
            self._chat_once(out, key, text)
        elif event.get("ok") is False and not event.get("race"):
            message = _safe_text(event.get("message")) or "Cancellation failed."
            self.last_error = message
            self._chat_once(out, f"cancel-error:{run_id}:{message}", message)
        out["changed"] = True

    def _handle_cancellation_race(self, event, out):
        self.cancellation_confirmation = None
        record = self._ensure_run(event)
        status = _safe_text(event.get("status"))
        if status:
            record["status"] = status
            record["terminal"] = status in TERMINAL_RUN_STATUSES
        message = _safe_text(event.get("message")) or (
            "The run was no longer active when cancellation arrived."
        )
        record["error"] = message
        self._touch_run(record, event, "Cancellation race: " + message)
        self._notify_once(
            out, f"cancel-race:{record['run_id']}:{status}", message, "warning"
        )
        self._chat_once(
            out, f"cancel-race:{record['run_id']}:{status}",
            message + " JARVIS did not report the run as cancelled.",
        )
        out["changed"] = True

    # -- collections ---------------------------------------------------
    def _notify_once(self, out, key, text, kind="info", *, voice=False):
        if not key or key in self._notified:
            return
        self._notified.add(key)
        out["notify"].append({"key": key, "text": text, "kind": kind})
        if voice:
            out["voice"] = True

    def _chat_once(self, out, key, text):
        if not key or key in self._chatted:
            return
        self._chatted.add(key)
        out["chat"].append((key, text))


def development_chat_guidance(text, model, *, worker_available=True):
    """Return a chat reply for a natural development request, or None.

    This never submits a task. It either explains what is missing or writes a
    draft into the Saarthi panel and asks the user to review and confirm there.
    """

    if not detect_development_request(text):
        return None
    if not worker_available or not isinstance(model, SaarthiUiModel):
        return None
    if not model.enabled:
        return (
            "Saarthi Studio integration is disabled. Enable it in JARVIS "
            "Settings > Saarthi and restart JARVIS before sending development tasks."
        )
    if not model.connected:
        return (
            "Saarthi Studio is not connected right now, so I did not send that "
            "development task. Open the Saarthi page and check the connection first."
        )
    if not model.projects:
        return (
            "I can send that development task to Saarthi Studio, but I need a "
            "project first. Open the Saarthi page, load or create a project, "
            "then ask me again."
        )
    project = model.selected_project() or model.active_project()
    if project is None:
        names = ", ".join(
            item.get("name") or item.get("id") for item in model.projects
        )
        return (
            "Which Saarthi project should use this task? Available projects: "
            f"{names}. Select one on the Saarthi page, then ask me again."
        )
    model.draft_task = str(text or "").strip()
    project_name = project.get("name") or project.get("id")
    permissions = {
        "allowWrites": False,
        "allowCommands": False,
        "autoApprove": False,
        "allowMcp": False,
    }
    return (
        "I prepared this Saarthi Studio task draft for you:\n\n"
        f"Project: {project_name}\n"
        f"Task: {model.draft_task}\n\n"
        f"{_permission_text(permissions)}\n\n"
        "I have not submitted it. Open the Saarthi page, review the draft, "
        "and confirm submission explicitly."
    )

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

# Phase 4 delegation helpers.
_POLITE_LEAD = re.compile(
    r"(?i)^\s*(?:(?:hey|hi|ok|okay)\s+)?(?:jarvis)\s*[,:;]?\s+"
    r"|^\s*(?:please|kindly)\s+"
)
_VAGUE_GOAL = re.compile(
    r"(?i)^(?:build|create|make|fix|add|implement|write|code|develop|"
    r"refactor|debug|generate)\s+(?:it|that|this|something|stuff|things?)"
    r"\s*[.!?]*$"
)
_NO_GOAL = re.compile(
    r"(?i)^(?:build|create|make|fix|add|implement|write|code|develop|"
    r"refactor|debug|generate)\s*[.!?]*$"
)
MAX_TASK_CHARS = 5000
# Fixed permission defaults for every delegated task. Never changed by chat
# or voice input, and never enabled automatically.
DELEGATION_PERMISSIONS = {
    "allowWrites": False,
    "allowCommands": False,
    "autoApprove": False,
    "allowMcp": False,
}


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


def prepare_task_description(text):
    """Return ``(task, needs_clarification)`` for one development request.

    The user's own words are kept. Nothing is added. Only a polite lead-in and
    the assistant name are removed; the text is capped at Saarthi's limit.
    """

    value = " ".join(str(text or "").split())
    # Remove a stack of lead-ins such as "JARVIS, please ...".
    for _ in range(4):
        cleaned = _POLITE_LEAD.sub("", value, count=1).strip()
        if cleaned == value:
            break
        value = cleaned
    if not value:
        return "", True
    if _NO_GOAL.match(value) or _VAGUE_GOAL.match(value):
        return value, True
    if len(value) > MAX_TASK_CHARS:
        value = value[:MAX_TASK_CHARS].rstrip()
    return value, False


def find_projects_mentioned(text, projects):
    """Projects whose name appears as a whole word in the request."""

    value = str(text or "")
    found = []
    for item in projects or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if len(name) < 3:
            continue
        pattern = r"(?i)(?<![\w-])" + re.escape(name) + r"(?![\w-])"
        if re.search(pattern, value):
            found.append(item)
    return found


def prepare_development_delegation(text, model, *, worker_available=True):
    """Turn one user request into a prepared delegation, or a clear refusal.

    Returns a dict:

    ``status``   one of not_development, disabled, unavailable, no_projects,
                 needs_project, ambiguous_project, needs_clarification, ready
    ``message``  text to show the user (empty for not_development)
    ``task``     prepared task description, or ""
    ``project``  the chosen project brief, or None
    ``needs_activation``  True when the project is not the active workspace
    ``permissions``  always DELEGATION_PERMISSIONS

    This never submits a task and never activates a workspace. It only
    prepares a draft and picks a project by explicit name or current selection.
    """

    result = {
        "status": "not_development",
        "message": "",
        "task": "",
        "project": None,
        "needs_activation": False,
        "permissions": dict(DELEGATION_PERMISSIONS),
    }
    is_development = detect_development_request(text)
    task, needs_clarification = prepare_task_description(text)
    # A clear action word with no goal ("build it") is development intent.
    vague_intent = bool(_DEV_ACTION.search(str(text or ""))) and (
        needs_clarification or _NO_GOAL.match(task)
    )
    if not is_development and not vague_intent:
        return result
    if vague_intent:
        result["status"] = "needs_clarification"
        result["task"] = task
        result["message"] = (
            "I can delegate that to Saarthi Studio, but I need one more detail: "
            "what exactly should be built or changed?"
        )
        return result
    if not worker_available or not isinstance(model, SaarthiUiModel):
        result["status"] = "unavailable"
        return result
    if not model.enabled:
        result["status"] = "disabled"
        result["message"] = (
            "Saarthi Studio integration is disabled. Enable it in JARVIS "
            "Settings > Saarthi and restart JARVIS before sending development tasks."
        )
        return result
    if not model.connected:
        result["status"] = "unavailable"
        result["message"] = (
            "Saarthi Studio is not connected right now, so I did not send that "
            "development task. Open the Saarthi page and check the connection first."
        )
        return result
    if not model.projects:
        result["status"] = "no_projects"
        result["message"] = (
            "I can send that development task to Saarthi Studio, but I need a "
            "project first. Open the Saarthi page, load or create a project, "
            "then ask me again."
        )
        return result

    mentioned = find_projects_mentioned(text, model.projects)
    if len(mentioned) > 1:
        names = ", ".join(
            item.get("name") or item.get("id") for item in mentioned
        )
        result["status"] = "ambiguous_project"
        result["task"] = task
        result["message"] = (
            "That request names more than one Saarthi project: "
            f"{names}. Tell me which one to use, then ask me again."
        )
        return result
    project = None
    if mentioned:
        project = mentioned[0]
        model.select_project(project.get("id"))
    else:
        project = model.selected_project() or model.active_project()
    if project is None:
        names = ", ".join(
            item.get("name") or item.get("id") for item in model.projects
        )
        result["status"] = "needs_project"
        result["task"] = task
        result["message"] = (
            "Which Saarthi project should use this task? Available projects: "
            f"{names}. Select one on the Saarthi page, then ask me again."
        )
        return result

    brief = _project_brief(project)
    needs_activation = str(model.active_project_id or "") != (
        brief["id"] if brief else ""
    )
    model.draft_task = task
    result.update(
        {
            "status": "ready",
            "task": task,
            "project": brief,
            "needs_activation": needs_activation,
        }
    )
    workspace = (
        (brief.get("folder_path") or brief.get("folder"))
        if brief
        else ""
    )
    lines = [
        "I prepared this Saarthi Studio task draft for you:",
        "",
        f"Project: {brief.get('name') or brief.get('id') if brief else 'Unknown'}",
        f"Workspace folder: {workspace or 'not reported by Saarthi yet'}",
        f"Task: {task}",
        "",
        _permission_text(DELEGATION_PERMISSIONS),
        "",
    ]
    if needs_activation:
        lines.append(
            "This project is not the active Saarthi workspace yet. Activate it "
            "on the Saarthi page and confirm the prompt there. JARVIS will not "
            "change the workspace for you."
        )
    lines.append(
        "I have not submitted it. Open the Saarthi page, review the draft, "
        "and confirm submission explicitly."
    )
    result["message"] = "\n".join(lines)
    return result


def prepare_external_handoff(task, model, *, worker_available=True):
    """Prepare a Saarthi draft for one task sent by the WTJSE browser bridge.

    The task text is already validated by the bridge. JARVIS keeps the task
    text, chooses a project by explicit name or current selection, and writes
    a draft into the Saarthi page model. It never submits a task and never
    activates a workspace.

    Returns a dict with ``accepted``, ``reply``, ``task``, ``project``,
    ``needs_activation`` and the fixed false ``permissions``.
    """

    result = {
        "accepted": False,
        "reply": "",
        "task": "",
        "project": None,
        "needs_activation": False,
        "permissions": dict(DELEGATION_PERMISSIONS),
    }
    text = str(task or "").strip()
    if not text or len(text) > MAX_TASK_CHARS:
        result["reply"] = (
            "I did not prepare the handoff because the task text is not valid. "
            "Send a development task between 1 and 5000 characters. "
            "No Saarthi task was submitted."
        )
        return result
    result["task"] = text
    if not isinstance(model, SaarthiUiModel):
        result["reply"] = (
            "Saarthi Studio is not available in JARVIS right now. "
            "No Saarthi task was submitted."
        )
        return result
    if not model.enabled:
        result["reply"] = (
            "Saarthi Studio integration is disabled in JARVIS. Enable it in "
            "JARVIS Settings > Saarthi and restart JARVIS. No Saarthi task was submitted."
        )
        return result
    if not worker_available or not model.connected:
        result["reply"] = (
            "Saarthi Studio is not connected right now. Open the Saarthi page "
            "in JARVIS and check the connection first. No Saarthi task was submitted."
        )
        return result
    if not model.projects:
        result["reply"] = (
            "No Saarthi projects are loaded in JARVIS. Open the Saarthi page, "
            "load or create a project, then send the handoff again. "
            "No Saarthi task was submitted."
        )
        return result

    mentioned = find_projects_mentioned(text, model.projects)
    if len(mentioned) > 1:
        names = ", ".join(
            item.get("name") or item.get("id") for item in mentioned
        )
        result["reply"] = (
            "I did not prepare the handoff because the task names more than one "
            f"Saarthi project: {names}. Name one project, then send it again. "
            "No Saarthi task was submitted."
        )
        return result
    project = None
    if mentioned:
        project = mentioned[0]
        model.select_project(project.get("id"))
    else:
        project = model.selected_project() or model.active_project()
    if project is None:
        names = ", ".join(
            item.get("name") or item.get("id") for item in model.projects
        )
        result["reply"] = (
            "I did not prepare the handoff because no Saarthi project is selected "
            f"in JARVIS. Available projects: {names}. Select one on the Saarthi "
            "page, then send it again. No Saarthi task was submitted."
        )
        return result

    brief = _project_brief(project)
    if brief is None:
        result["reply"] = (
            "I did not prepare the handoff because the selected Saarthi project "
            "is not valid. Refresh projects on the Saarthi page and try again. "
            "No Saarthi task was submitted."
        )
        return result
    needs_activation = str(model.active_project_id or "") != brief["id"]
    model.draft_task = text
    result.update(
        {
            "accepted": True,
            "project": brief,
            "needs_activation": needs_activation,
        }
    )
    workspace = brief.get("folder_path") or brief.get("folder")
    lines = [
        "I prepared this Saarthi Studio task draft in JARVIS from the WTJSE handoff:",
        "",
        f"Project: {brief.get('name') or brief.get('id')}",
        f"Workspace folder: {workspace or 'not reported by Saarthi yet'}",
        f"Task: {text}",
        "",
        _permission_text(DELEGATION_PERMISSIONS),
        "",
    ]
    if needs_activation:
        lines.append(
            "This project is not the active Saarthi workspace yet. Activate it "
            "on the Saarthi page in JARVIS and confirm the prompt there. "
            "JARVIS will not change the workspace automatically."
        )
    lines.append(
        "I have not submitted it. Open the Saarthi page in JARVIS, review the "
        "draft, and confirm submission explicitly. No Saarthi task was submitted."
    )
    result["reply"] = "\n".join(lines)
    return result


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
        # Bounded list of the notifications this session already showed, so
        # the user can ask what they missed.
        self.recent_notifications = []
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
        elif kind == "saarthi_run_history":
            self._handle_run_history(event, out)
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

    def _handle_run_history(self, event, out):
        """Restore saved run records after a restart.

        Only missing runs are added, so a live record is never overwritten by
        stale saved data.
        """

        rows = event.get("runs")
        if not isinstance(rows, list):
            return
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            run_id = _safe_text(raw.get("run_id"))
            if not run_id or run_id in self.runs:
                continue
            status = _safe_text(raw.get("status"))
            if status not in RUN_STATUSES:
                status = ""
            updated = raw.get("last_update")
            if isinstance(updated, bool) or not isinstance(updated, (int, float)):
                updated = 0.0
            label = (
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(updated))
                if updated
                else ""
            )
            self.runs[run_id] = {
                "run_id": run_id,
                "project": _project_brief(raw.get("project")),
                "task_description": _safe_text(raw.get("task_description")),
                "status": status,
                "queue_position": None,
                "running_step": None,
                "completed_steps": [],
                "last_update": label,
                "updated_ts": float(updated),
                "terminal": status in TERMINAL_RUN_STATUSES,
                "monitoring_state": _safe_text(raw.get("monitoring_state")),
                "final_output": None,
                "error": "",
                "pending_action": None,
                "permissions": {},
                "last_step_seq": raw.get("last_step_seq") or 0,
                "last_step_action": _safe_text(raw.get("last_step_action")),
                "restored": True,
                "events": [],
            }
        out["changed"] = True

    def _handle_run_status(self, event, out):
        # Read the previous status before _ensure_run applies the new one, so
        # a real status change is still noticed for notifications.
        existing = self.runs.get(_safe_text(event.get("run_id"))) or {}
        previous = _safe_text(existing.get("status"))
        record = self._ensure_run(event)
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
        self.recent_notifications = (
            self.recent_notifications[-49:]
            + [
                {
                    "key": key,
                    "text": text,
                    "kind": kind,
                    "time": time.strftime("%H:%M:%S", time.localtime()),
                }
            ]
        )
        if voice:
            out["voice"] = True

    def _chat_once(self, out, key, text):
        if not key or key in self._chatted:
            return
        self._chatted.add(key)
        out["chat"].append((key, text))


STATUS_INTENTS = (
    ("missed", re.compile(r"(?i)\bwhat did i miss\b|\bmissed notifications?\b")),
    (
        "approval",
        re.compile(
            r"(?i)\bwaiting for (?:my )?approval\b|\bneeds? (?:my )?approval\b"
            r"|\bpending approval\b|\bapproval (?:request|needed)\b"
        ),
    ),
    ("project", re.compile(r"(?i)\bwhich project\b|\bwhat project\b")),
    ("failed", re.compile(r"(?i)\bwhy did\b[^.?!]*\bfail\b|\bdid (?:it|saarthi|the task) fail\b|\bwhat failed\b")),
    (
        "completed",
        re.compile(r"(?i)\bwhat did (?:it|saarthi|the task) (?:complete|finish|do)\b"),
    ),
    (
        "result",
        re.compile(
            r"(?i)\b(?:latest|last|recent)\b[^.?!]*\b(?:result|output)\b"
            r"|\bshow me the (?:result|output)\b"
        ),
    ),
    (
        "history",
        re.compile(r"(?i)\b(?:history|previous|past|older)\b[^.?!]*\b(?:runs?|tasks?)\b"),
    ),
    (
        "finish",
        re.compile(r"(?i)\btell me when\b[^.?!]*\b(?:finish|finishes|done|complete|completes)\b"),
    ),
    (
        "progress",
        re.compile(
            r"(?i)\b(?:what(?:'s| is)|how(?:'s| is))\b[^.?!]*"
            r"\b(?:progress|status|going|working on)\b"
            r"|\bcurrent status\b"
            r"|\bsaarthi\b[^.?!]*\b(?:status|progress|working)\b"
            r"|\b(?:is|has)\s+saarthi\b[^.?!]*\b(?:waiting|done|finished|started)\b"
            r"|\bprogress\?",
        ),
    ),
)

ACTIVE_STATUSES = frozenset(
    {"queued", "running", "awaiting_approval", "paused"}
)


def _run_title(record):
    return _safe_text(record.get("task_description")) or "a Saarthi task"


def _run_project(record, model):
    project = record.get("project") or {}
    if project.get("name"):
        return project["name"]
    if project.get("id"):
        return model.project_name(project["id"]) or project["id"]
    return "an unknown project"


def _activity_text(record):
    status = record.get("status") or ""
    if status == "queued":
        position = record.get("queue_position")
        return "queued and not started yet" + (
            f" (queue position {position})" if position else ""
        )
    if status == "awaiting_approval":
        return "waiting for your approval"
    if status == "paused":
        return "paused"
    if status == "running":
        step = record.get("running_step")
        if isinstance(step, dict):
            summary = _safe_text(step.get("summary")) or _safe_text(step.get("action"))
            if summary:
                return f"running, current step: {summary}"
        return "running"
    if status:
        return run_status_label(status).lower()
    return "in an unknown state"


def _latest_active(model):
    active = [
        record
        for record in model.runs.values()
        if (record.get("status") in ACTIVE_STATUSES)
    ]
    if not active:
        return None
    return max(active, key=lambda item: item.get("updated_ts", 0.0))


def _latest_terminal(model):
    done = [
        record
        for record in model.runs.values()
        if record.get("terminal") is True or record.get("status") in TERMINAL_RUN_STATUSES
    ]
    if not done:
        return None
    return max(done, key=lambda item: item.get("updated_ts", 0.0))


def _connection_prefix(model):
    if not model.enabled:
        return "Saarthi Studio integration is disabled."
    if not model.connected:
        return "Saarthi Studio is not connected right now."
    return ""


def _status_answer_for(intent, model):
    prefix = _connection_prefix(model)
    if intent == "missed":
        recent = model.recent_notifications[-10:]
        if not recent:
            body = "There are no new Saarthi notifications in this session."
        else:
            lines = [item["text"] for item in reversed(recent)]
            body = "Recent Saarthi notifications: " + " | ".join(lines)
        return f"{prefix} {body}".strip()

    if not model.runs:
        return (
            f"{prefix} I have no Saarthi run information yet.".strip()
        )

    if intent == "finish":
        active = _latest_active(model)
        if active is None:
            return (
                f"{prefix} No Saarthi task is running right now, so there is "
                "nothing to wait for."
            ).strip()
        return (
            f"{prefix} I will tell you when {_run_title(active)} finishes. "
            "You get a notification when it starts, needs approval, or ends."
        ).strip()

    if intent == "approval":
        waiting = [
            record
            for record in model.runs.values()
            if record.get("status") == "awaiting_approval"
        ]
        if not waiting:
            return (
                f"{prefix} Saarthi Studio is not waiting for your approval right now."
            ).strip()
        record = max(waiting, key=lambda item: item.get("updated_ts", 0.0))
        pending = record.get("pending_action") or {}
        action = _safe_text(pending.get("summary")) or _safe_text(pending.get("tag"))
        text = (
            f"{prefix} Yes. Saarthi Studio is waiting for your approval for "
            f"{_run_title(record)} in {_run_project(record, model)}."
        )
        if action:
            text += f" Requested operation: {action}."
        text += (
            " Open the Saarthi page to approve or reject it. "
            "JARVIS did not approve anything."
        )
        return text.strip()

    if intent == "project":
        active = _latest_active(model) or _latest_terminal(model)
        if active is None:
            names = ", ".join(
                item.get("name") or item.get("id") for item in model.projects
            )
            body = (
                f"No project has a Saarthi task. Known projects: {names}."
                if names else "No Saarthi project is selected."
            )
            return f"{prefix} {body}".strip()
        return (
            f"{prefix} The current Saarthi task runs in "
            f"{_run_project(active, model)}."
        ).strip()

    if intent == "failed":
        failed = [
            record
            for record in model.runs.values()
            if record.get("status") == "failed" or record.get("error")
        ]
        if not failed:
            return f"{prefix} No Saarthi task has failed.".strip()
        record = max(failed, key=lambda item: item.get("updated_ts", 0.0))
        reason = _safe_text(record.get("error"))
        text = f"{prefix} The last failed Saarthi task was {_run_title(record)}."
        text += f" Reason: {reason}." if reason else (
            " Saarthi did not report a reason, so I will not guess one."
        )
        return text.strip()

    if intent == "completed":
        record = _latest_terminal(model)
        if record is None:
            return f"{prefix} No Saarthi task has finished yet.".strip()
        steps = [
            _safe_text(step.get("summary")) or _safe_text(step.get("action"))
            for step in (record.get("completed_steps") or [])[-3:]
            if isinstance(step, dict)
        ]
        steps = [item for item in steps if item]
        text = (
            f"{prefix} {_run_title(record)} is "
            f"{run_status_label(record.get('status')).lower()}."
        )
        if steps:
            text += " Last reported steps: " + "; ".join(steps) + "."
        elif record.get("last_step_action"):
            text += f" Last reported step: {record['last_step_action']}."
        else:
            text += " Saarthi reported no step details here."
        return text.strip()

    if intent == "result":
        record = _latest_terminal(model)
        if record is None:
            return f"{prefix} There is no finished Saarthi task yet.".strip()
        final = record.get("final_output") or {}
        if final.get("available") and final.get("output"):
            return (
                f"{prefix} Latest Saarthi result for {_run_title(record)}: "
                f"{final['output']}"
            ).strip()
        if record.get("status") == "succeeded":
            return (
                f"{prefix} {_run_title(record)} succeeded, but its final output "
                "was not available. Open the run details for what Saarthi did "
                "report."
            ).strip()
        return (
            f"{prefix} The latest Saarthi task is "
            f"{run_status_label(record.get('status')).lower()}. No final result "
            "exists for it."
        ).strip()

    if intent == "history":
        counts = {}
        for record in model.runs.values():
            status = record.get("status") or "unknown"
            counts[status] = counts.get(status, 0) + 1
        parts = [
            f"{counts.get(status, 0)} {run_status_label(status).lower()}"
            for status in (
                "queued", "running", "awaiting_approval", "paused",
                "succeeded", "failed", "cancelled", "interrupted",
            )
            if counts.get(status)
        ]
        body = (
            "Saarthi run history: " + ", ".join(parts) + "."
            if parts
            else "No Saarthi runs are stored."
        )
        return f"{prefix} {body}".strip()

    # progress
    active = _latest_active(model)
    if active is not None:
        text = (
            f"{prefix} Saarthi Studio has a task for {_run_project(active, model)}: "
            f"{_run_title(active)}. It is {_activity_text(active)}."
        )
        if active.get("last_update"):
            text += f" Last update: {active['last_update']}."
        return text.strip()
    last = _latest_terminal(model)
    if last is None:
        return f"{prefix} No Saarthi task is running right now.".strip()
    return (
        f"{prefix} No Saarthi task is running right now. The last task was "
        f"{_run_title(last)} in {_run_project(last, model)}: "
        f"{run_status_label(last.get('status')).lower()}."
    ).strip()


def run_status_answer(text, model, *, worker_available=True):
    """Answer a question about Saarthi runs from stored run data.

    Returns None when the text is not a run question, so normal chat and the
    Phase 4 delegation flow are untouched. It never invents a run, a step, a
    percentage or a result.
    """

    if not isinstance(model, SaarthiUiModel):
        return None
    if not worker_available:
        return None
    value = " ".join(str(text or "").split())
    if not value:
        return None
    for intent, pattern in STATUS_INTENTS:
        if pattern.search(value):
            return _status_answer_for(intent, model)
    return None


def development_chat_guidance(text, model, *, worker_available=True):
    """Return a chat reply for a natural development request, or None.

    This never submits a task and never activates a workspace. It explains
    what is missing, or writes a prepared draft into the Saarthi page and asks
    the user to review and confirm submission there.

    Text chat and voice input share this function, and both share it with
    ``prepare_development_delegation``, so there is one delegation flow.
    """

    prepared = prepare_development_delegation(
        text, model, worker_available=worker_available
    )
    if prepared["status"] in ("not_development", "unavailable") and not prepared["message"]:
        return None
    return prepared["message"] or None

"""HTTPS client for the verified Phase 2 Saarthi Studio Host API endpoints.

Phase 3.1 exposes health and capabilities. Phase 3.2 adds project listing,
project creation, and explicit-confirmation workspace activation. Phase 3.3
adds confirmed development task submission and recent-run reconciliation.
Phase 3.4 adds read-only run detail retrieval for background monitoring. No
conversation, chat, file-write, command, approval or run-mutation endpoints
are exposed.
"""

import json
import math
import re
import secrets
import ssl
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any, Optional
from urllib.parse import quote

import requests

from app.saarthi.config import (
    SaarthiConfig,
    SaarthiConfigError,
)


HEALTH_PATH = "/api/host/v1/health"
CAPABILITIES_PATH = "/api/host/v1/capabilities"
PROJECTS_PATH = "/api/host/v1/projects"
RUNS_PATH = "/api/host/v1/runs"
SUPPORTED_API_VERSION = "1"
MAX_PROJECT_NAME_LENGTH = 64
MAX_PROJECT_FOLDER_LENGTH = 4000
MAX_TASK_DESCRIPTION_LENGTH = 5000
RUN_STATUSES = frozenset(
    {
        "queued",
        "running",
        "awaiting_approval",
        "paused",
        "succeeded",
        "failed",
        "cancelled",
        "interrupted",
    }
)
RUN_MATCH_CLOCK_SKEW_SECONDS = 5.0

_CODE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_PROJECT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_RUN_ID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_BEARER_PATTERN = re.compile(
    r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"
)


class SaarthiConfigurationError(SaarthiConfigError):
    """Client configuration is disabled or unsafe."""


class SaarthiError(Exception):
    category = "error"

    def __init__(
        self,
        message,
        *,
        status: Optional[int] = None,
        code: Optional[str] = None,
        request_id: Optional[str] = None,
        retry_after: Optional[int] = None,
        shape: Optional[str] = None,
    ):
        super().__init__(str(message))
        self.status = status
        self.code = code
        self.request_id = request_id
        self.retry_after = retry_after
        self.shape = shape


class SaarthiConnectionError(SaarthiError):
    category = "connection_refused"


class SaarthiTimeoutError(SaarthiError):
    category = "timeout"


class SaarthiTLSError(SaarthiError):
    category = "tls"


class SaarthiHttpError(SaarthiError):
    category = "http"


class SaarthiAuthenticationError(SaarthiHttpError):
    category = "authentication"


class SaarthiForbiddenError(SaarthiAuthenticationError):
    category = "forbidden"


class SaarthiRateLimitError(SaarthiHttpError):
    category = "rate_limit"


class SaarthiServerError(SaarthiHttpError):
    category = "server"


class SaarthiNotFoundError(SaarthiHttpError):
    category = "not_found"


class SaarthiValidationError(SaarthiError, ValueError):
    category = "validation"


class SaarthiOperationInProgressError(SaarthiError):
    category = "operation_in_progress"


class SaarthiConfirmationRequiredError(SaarthiError):
    category = "confirmation_required"


class SaarthiProjectContextError(SaarthiError):
    category = "invalid_project_context"


class SaarthiWorkspaceNotOpenError(SaarthiError):
    category = "workspace_not_open"


class SaarthiWorkspaceActivationError(SaarthiWorkspaceNotOpenError):
    category = "workspace_not_open"

    def __init__(self, message, *, reason="workspace_not_open", **kwargs):
        super().__init__(message, **kwargs)
        self.reason = reason


class SaarthiSubmissionRejectedError(SaarthiHttpError):
    category = "submission_rejected"


class SaarthiSubmissionOutcomeUnknownError(SaarthiError):
    category = "submission_outcome_unknown"

    def __init__(
        self,
        message,
        *,
        reason="unknown",
        original_category=None,
        original_reason=None,
        matching_runs=0,
    ):
        super().__init__(message)
        self.reason = reason
        self.original_category = original_category
        self.original_reason = original_reason
        self.matching_runs = matching_runs


class SaarthiInvalidResponseError(SaarthiError):
    category = "invalid_response"

    def __init__(self, message, *, reason="invalid_payload"):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class HealthInfo:
    ok: bool
    product: str
    api_version: str
    host_id: str


@dataclass(frozen=True)
class CapabilitiesInfo:
    api_version: str
    model_policy: str
    features: dict
    limits: dict

    @property
    def development_tasks_available(self) -> bool:
        return self.features.get("agent_runs") is True

    def to_dict(self) -> dict:
        return {
            "api_version": self.api_version,
            "model_policy": self.model_policy,
            "features": dict(self.features),
            "limits": dict(self.limits),
        }


@dataclass(frozen=True)
class ProjectInfo:
    """Project record returned by GET /api/host/v1/projects.

    Every field comes from the verified host response. No workspace state or
    activation state is added by JARVIS.
    """

    id: str
    name: str
    folder: str
    folder_path: str
    created_at: float
    updated_at: float
    archived: bool
    archived_at: Optional[float]
    thinking: str
    model: str
    token_budget: int

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "folder": self.folder,
            "folder_path": self.folder_path,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "archived": self.archived,
            "archived_at": self.archived_at,
            "thinking": self.thinking,
            "model": self.model,
            "token_budget": self.token_budget,
        }


@dataclass(frozen=True)
class ProjectList:
    projects: tuple
    active_project_id: str

    def to_dict(self) -> dict:
        return {
            "active": self.active_project_id,
            "projects": [project.to_dict() for project in self.projects],
        }


@dataclass(frozen=True)
class ProjectIdentity:
    id: str
    name: str
    folder: str
    folder_path: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "folder": self.folder,
            "folder_path": self.folder_path,
        }


@dataclass(frozen=True)
class WorkspaceActivationResult:
    project: ProjectIdentity
    workspace_name: str
    workspace_path: str

    @property
    def workspace_open(self) -> bool:
        return True

    @property
    def activated(self) -> bool:
        return True

    def to_dict(self) -> dict:
        return {
            "project": self.project.to_dict(),
            "workspace": {
                "open": True,
                "name": self.workspace_name,
                "path": self.workspace_path,
            },
            "workspace_open": True,
            "activated": True,
        }


@dataclass(frozen=True)
class WorkspaceActivationProposal:
    confirmation_id: str
    project: ProjectInfo
    prompt: str

    def confirm(self, approved):
        if not isinstance(approved, bool):
            raise SaarthiValidationError(
                "Activation confirmation must be true or false."
            )
        return WorkspaceActivationConfirmation(
            confirmation_id=self.confirmation_id,
            project=self.project,
            approved=approved,
        )


@dataclass(frozen=True)
class WorkspaceActivationConfirmation:
    confirmation_id: str
    project: ProjectInfo
    approved: bool

    def __post_init__(self):
        if not isinstance(self.confirmation_id, str) or not self.confirmation_id.strip():
            raise SaarthiValidationError("Activation confirmation is invalid.")
        if not isinstance(self.project, ProjectInfo):
            raise SaarthiValidationError("Activation confirmation is invalid.")
        if not isinstance(self.approved, bool):
            raise SaarthiValidationError(
                "Activation confirmation must be true or false."
            )


@dataclass(frozen=True)
class TaskPermissions:
    """Fixed Phase 3.3 permission defaults for task submission."""

    allow_writes: bool = False
    allow_commands: bool = False
    auto_approve: bool = False
    allow_mcp: bool = False

    def __post_init__(self):
        for name in (
            "allow_writes",
            "allow_commands",
            "auto_approve",
            "allow_mcp",
        ):
            value = getattr(self, name)
            if not isinstance(value, bool):
                raise SaarthiValidationError(
                    "Task permission settings must be true or false."
                )
            if value is not False:
                raise SaarthiValidationError(
                    "Task submission cannot enable file writes, commands, "
                    "automatic approval, or MCP tools in Phase 3.3."
                )

    def to_payload(self) -> dict:
        return {
            "allowWrites": self.allow_writes,
            "allowCommands": self.allow_commands,
            "autoApprove": self.auto_approve,
            "allowMcp": self.allow_mcp,
        }


TASK_PERMISSIONS = TaskPermissions()


@dataclass(frozen=True)
class TaskSubmissionProposal:
    confirmation_id: str
    project: ProjectInfo
    task_description: str
    permissions: TaskPermissions
    prompt: str

    def confirm(self, approved):
        if not isinstance(approved, bool):
            raise SaarthiValidationError(
                "Submission confirmation must be true or false."
            )
        return TaskSubmissionConfirmation(
            confirmation_id=self.confirmation_id,
            project=self.project,
            task_description=self.task_description,
            permissions=self.permissions,
            approved=approved,
        )


@dataclass(frozen=True)
class TaskSubmissionConfirmation:
    confirmation_id: str
    project: ProjectInfo
    task_description: str
    permissions: TaskPermissions
    approved: bool

    def __post_init__(self):
        if not isinstance(self.confirmation_id, str) or not self.confirmation_id.strip():
            raise SaarthiValidationError("Task submission confirmation is invalid.")
        if not isinstance(self.project, ProjectInfo):
            raise SaarthiValidationError("Task submission confirmation is invalid.")
        if not isinstance(self.task_description, str) or not self.task_description.strip():
            raise SaarthiValidationError("Task submission confirmation is invalid.")
        if not isinstance(self.permissions, TaskPermissions):
            raise SaarthiValidationError("Task submission confirmation is invalid.")
        if not isinstance(self.approved, bool):
            raise SaarthiValidationError(
                "Submission confirmation must be true or false."
            )


@dataclass(frozen=True)
class RunRecord:
    id: str
    project_id: str
    goal: str
    status: str
    created_at: float
    allow_writes: bool
    allow_commands: bool
    auto_approve: bool
    allow_mcp: bool
    queue_position: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "projectId": self.project_id,
            "goal": self.goal,
            "status": self.status,
            "createdAt": self.created_at,
            "allowWrites": self.allow_writes,
            "allowCommands": self.allow_commands,
            "autoApprove": self.auto_approve,
            "allowMcp": self.allow_mcp,
            "queuePosition": self.queue_position,
        }


@dataclass(frozen=True)
class RunList:
    runs: tuple

    def to_dict(self) -> dict:
        return {"runs": [run.to_dict() for run in self.runs]}


@dataclass(frozen=True)
class PendingAction:
    tag: str
    summary: str

    def to_dict(self) -> dict:
        return {"tag": self.tag, "summary": self.summary}

    def identity(self):
        return (self.tag, self.summary)


@dataclass(frozen=True)
class RunStep:
    seq: int
    action: str
    summary: str
    output: Optional[str]
    at: float
    has_checkpoint: bool
    status: str

    @property
    def running(self) -> bool:
        return self.status == "running"

    @property
    def completed(self) -> bool:
        return not self.running

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "action": self.action,
            "summary": self.summary,
            "output": self.output,
            "at": self.at,
            "hasCheckpoint": self.has_checkpoint,
            "status": self.status,
        }


@dataclass(frozen=True)
class RunDetail:
    id: str
    project_id: str
    goal: str
    status: str
    created_at: float
    updated_at: float
    allow_writes: bool
    allow_commands: bool
    auto_approve: bool
    allow_mcp: bool
    steps_count: int
    queue_position: Optional[int]
    started_at: Optional[float]
    pending_action: Optional[PendingAction]
    error: Optional[str]
    steps: tuple
    worktree: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "projectId": self.project_id,
            "goal": self.goal,
            "status": self.status,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "allowWrites": self.allow_writes,
            "allowCommands": self.allow_commands,
            "autoApprove": self.auto_approve,
            "allowMcp": self.allow_mcp,
            "steps": self.steps_count,
            "queuePosition": self.queue_position,
            "startedAt": self.started_at,
            "pendingAction": (
                self.pending_action.to_dict()
                if self.pending_action is not None
                else None
            ),
            "error": self.error,
            "stepList": [step.to_dict() for step in self.steps],
            "worktree": self.worktree,
        }


@dataclass(frozen=True)
class TaskSubmissionResult:
    run_id: str
    status: str
    queue_position: Optional[int]
    project: ProjectIdentity
    task_description: str
    permissions: TaskPermissions
    adopted_existing: bool = False
    confirmed_by: str = "post_response"

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "queue_position": self.queue_position,
            "project": self.project.to_dict(),
            "task_description": self.task_description,
            "permissions": self.permissions.to_payload(),
            "adopted_existing": self.adopted_existing,
            "possible_existing_submission": self.adopted_existing,
            "confirmed_by": self.confirmed_by,
        }


@dataclass(frozen=True)
class RunApprovalProposal:
    """Verified details of one awaiting-approval request (Phase 3.5)."""

    confirmation_id: str
    run_id: str
    project_id: str
    goal: str
    status: str
    pending_action: PendingAction
    allow_writes: bool
    allow_commands: bool
    auto_approve: bool
    allow_mcp: bool
    prompt: str

    def confirm(self, approved):
        if not isinstance(approved, bool):
            raise SaarthiValidationError(
                "Approval decision must be true or false."
            )
        return RunControlConfirmation(
            confirmation_id=self.confirmation_id,
            run_id=self.run_id,
            kind="approve",
            approved=approved,
        )

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "project_id": self.project_id,
            "task_description": self.goal,
            "status": self.status,
            "pending_action": self.pending_action.to_dict(),
            "permissions": {
                "allowWrites": self.allow_writes,
                "allowCommands": self.allow_commands,
                "autoApprove": self.auto_approve,
                "allowMcp": self.allow_mcp,
            },
        }


@dataclass(frozen=True)
class RunCancellationProposal:
    """Verified details of one cancellable run (Phase 3.5)."""

    confirmation_id: str
    run_id: str
    project_id: str
    goal: str
    status: str
    prompt: str

    def confirm(self, approved):
        if approved is not True:
            raise SaarthiValidationError(
                "Cancellation must be explicitly confirmed."
            )
        return RunControlConfirmation(
            confirmation_id=self.confirmation_id,
            run_id=self.run_id,
            kind="cancel",
            approved=True,
        )

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "project_id": self.project_id,
            "task_description": self.goal,
            "status": self.status,
        }


@dataclass(frozen=True)
class RunControlConfirmation:
    """Single-use user confirmation for approve/reject or cancel."""

    confirmation_id: str
    run_id: str
    kind: str
    approved: bool

    def __post_init__(self):
        if not isinstance(self.confirmation_id, str) or not self.confirmation_id.strip():
            raise SaarthiValidationError("Run control confirmation is invalid.")
        if not isinstance(self.run_id, str) or not self.run_id.strip():
            raise SaarthiValidationError("Run control confirmation is invalid.")
        if self.kind not in ("approve", "cancel"):
            raise SaarthiValidationError("Run control confirmation is invalid.")
        if not isinstance(self.approved, bool):
            raise SaarthiValidationError("Run control confirmation is invalid.")
        if self.kind == "cancel" and self.approved is not True:
            raise SaarthiValidationError(
                "Cancellation must be explicitly confirmed."
            )


@dataclass(frozen=True)
class RunControlResult:
    run_id: str
    action: str
    status: str
    approved: Optional[bool] = None

    def to_dict(self) -> dict:
        payload = {
            "run_id": self.run_id,
            "action": self.action,
            "status": self.status,
        }
        if self.approved is not None:
            payload["approved"] = self.approved
        return payload


@dataclass(frozen=True)
class ConnectionStatus:
    reachable: bool = False
    authenticated: bool = False
    api_version: Optional[str] = None
    host_id: Optional[str] = None
    product: Optional[str] = None
    capabilities: Optional[CapabilitiesInfo] = None
    development_tasks_available: bool = False
    error_category: Optional[str] = None
    error_message: Optional[str] = None
    retry_after: Optional[int] = None
    status_code: Optional[int] = None

    @property
    def ready(self) -> bool:
        return (
            self.reachable
            and self.authenticated
            and self.development_tasks_available
            and self.error_category is None
        )

    def to_dict(self) -> dict:
        return {
            "reachable": self.reachable,
            "authenticated": self.authenticated,
            "api_version": self.api_version,
            "host_id": self.host_id,
            "product": self.product,
            "capabilities": (
                self.capabilities.to_dict() if self.capabilities is not None else None
            ),
            "development_tasks_available": self.development_tasks_available,
            "ready": self.ready,
            "error_category": self.error_category,
            "error_message": self.error_message,
            "retry_after": self.retry_after,
            "status_code": self.status_code,
        }

    @classmethod
    def from_error(cls, error: SaarthiError):
        reached_categories = {
            "authentication",
            "forbidden",
            "rate_limit",
            "server",
            "http",
            "invalid_response",
        }
        return cls(
            reachable=error.category in reached_categories,
            authenticated=False,
            error_category=error.category,
            error_message=redact_token(str(error), ""),
            retry_after=error.retry_after,
            status_code=error.status,
        )


def redact_token(text, token="") -> str:
    """Return bounded printable text with configured bearer tokens removed."""

    value = str(text or "")
    if token:
        value = value.replace(token, "[redacted]")
    value = _BEARER_PATTERN.sub("Bearer [redacted]", value)
    value = "".join(char if char.isprintable() else " " for char in value)
    value = " ".join(value.split())
    if len(value) > 300:
        value = value[:297] + "..."
    return value


def redact_long_text(text, token="", max_length=12000) -> str:
    """Redact tokens from longer event text while keeping readable newlines."""

    value = str(text or "")
    if token:
        value = value.replace(token, "[redacted]")
    value = _BEARER_PATTERN.sub("Bearer [redacted]", value)
    value = "".join(
        char if (char.isprintable() or char in "\r\n\t") else " "
        for char in value
    )
    if len(value) > max_length:
        value = value[: max_length - 3] + "..."
    return value


@dataclass
class _ParsedError:
    shape: str
    code: Optional[str] = None
    request_id: Optional[str] = None
    message: str = ""


def _safe_code(value) -> Optional[str]:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    return candidate if _CODE_PATTERN.fullmatch(candidate) else None


def _safe_identifier(value) -> Optional[str]:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    return candidate if _IDENTIFIER_PATTERN.fullmatch(candidate) else None


def _response_json(response):
    method = getattr(response, "json", None)
    if not callable(method):
        return None
    try:
        return method()
    except Exception:
        return None


def _parse_error_response(response, token) -> _ParsedError:
    """Parse the three documented error body shapes without exposing raw data.

    Shapes:
      1. Standard host envelope: {"error": {"code", "message", "request_id"}}
      2. Compact guard envelope: {"error": {"code", "message"}}
      3. Non-JSON or empty body (for example gateway/plain text error)
    """

    payload = _response_json(response)
    if payload is None:
        raw_text = getattr(response, "text", "")
        if isinstance(raw_text, str) and raw_text.strip():
            # Some proxies send a JSON string or text; try one safe parse for a
            # top-level message shape, otherwise treat the raw body as opaque.
            try:
                payload = json.loads(raw_text)
            except Exception:
                payload = None
        if payload is None:
            shape = "non_json" if isinstance(raw_text, str) and raw_text.strip() else "empty"
            return _ParsedError(shape=shape)

    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            shape = (
                "standard"
                if isinstance(error.get("request_id"), str)
                and error.get("request_id", "").strip()
                else "compact"
            )
            message = error.get("message")
            return _ParsedError(
                shape=shape,
                code=_safe_code(error.get("code")),
                request_id=(
                    _safe_identifier(error.get("request_id"))
                    if shape == "standard"
                    else None
                ),
                message=message if isinstance(message, str) else "",
            )
        if isinstance(error, str):
            # Merged desktop handlers (for example project routes) use a
            # simple {"error": "..."} body. Treat it as opaque server text.
            return _ParsedError(shape="string_error", message=error)
        if isinstance(payload.get("message"), str):
            return _ParsedError(
                shape="message",
                code=_safe_code(payload.get("code")),
                message=payload["message"],
            )
        return _ParsedError(shape="unknown_json")

    return _ParsedError(shape="non_json")


def _header_value(response, name):
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    try:
        value = headers.get(name)
    except Exception:
        value = None
    if value is None:
        try:
            items = headers.items()
        except Exception:
            items = []
        for key, candidate in items:
            if str(key).lower() == name.lower():
                value = candidate
                break
    if value is None:
        return None
    return str(value).strip()


def _parse_retry_after(response) -> Optional[int]:
    value = _header_value(response, "Retry-After")
    if not value:
        return None
    if not value.isdigit():
        return None
    try:
        seconds = int(value)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _is_json_number(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _clean_project_name(value) -> str:
    if not isinstance(value, str):
        raise SaarthiValidationError("Project name must be text.")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise SaarthiValidationError(
            "Project name contains invalid control characters."
        )
    name = " ".join(value.split())
    if not name:
        raise SaarthiValidationError("A project name is required.")
    if len(name) > MAX_PROJECT_NAME_LENGTH:
        raise SaarthiValidationError(
            f"Project name must be at most {MAX_PROJECT_NAME_LENGTH} characters."
        )
    return name


def _clean_project_folder(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise SaarthiValidationError("Project folder must be text.")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise SaarthiValidationError(
            "Project folder contains invalid control characters."
        )
    folder = value.strip()
    if len(folder) > MAX_PROJECT_FOLDER_LENGTH:
        raise SaarthiValidationError(
            f"Project folder must be at most {MAX_PROJECT_FOLDER_LENGTH} characters."
        )
    return folder


def _validate_project_id(value) -> str:
    if not isinstance(value, str):
        raise SaarthiValidationError("Project ID must be text.")
    candidate = value.strip()
    if not candidate or candidate != value:
        raise SaarthiValidationError("A valid Saarthi project ID is required.")
    if not _PROJECT_ID_PATTERN.fullmatch(candidate):
        raise SaarthiValidationError("A valid Saarthi project ID is required.")
    return candidate


def _invalid_project_response(message):
    return SaarthiInvalidResponseError(message, reason="invalid_payload")


def _parse_project_info(raw) -> ProjectInfo:
    if not isinstance(raw, dict):
        raise _invalid_project_response(
            "Saarthi host returned an invalid project entry."
        )
    project_id = raw.get("id")
    name = raw.get("name")
    folder = raw.get("folder")
    folder_path = raw.get("folder_path")
    if not all(isinstance(value, str) for value in (project_id, name, folder, folder_path)):
        raise _invalid_project_response(
            "Saarthi host project entry is missing required text fields."
        )
    if not project_id.strip() or project_id != project_id.strip():
        raise _invalid_project_response(
            "Saarthi host project entry has an invalid ID."
        )
    if not name.strip():
        raise _invalid_project_response(
            "Saarthi host project entry has an invalid name."
        )
    created_at = raw.get("created_at")
    updated_at = raw.get("updated_at")
    if not _is_json_number(created_at) or not _is_json_number(updated_at):
        raise _invalid_project_response(
            "Saarthi host project entry has invalid timestamps."
        )
    archived = raw.get("archived")
    if not isinstance(archived, bool):
        raise _invalid_project_response(
            "Saarthi host project entry has an invalid archived flag."
        )
    archived_at = raw.get("archived_at")
    if archived_at is not None and not _is_json_number(archived_at):
        raise _invalid_project_response(
            "Saarthi host project entry has an invalid archived timestamp."
        )
    thinking = raw.get("thinking")
    model = raw.get("model")
    if not isinstance(thinking, str) or not isinstance(model, str):
        raise _invalid_project_response(
            "Saarthi host project entry has invalid preference fields."
        )
    token_budget = raw.get("token_budget")
    if isinstance(token_budget, bool) or not isinstance(token_budget, int):
        raise _invalid_project_response(
            "Saarthi host project entry has an invalid token budget."
        )
    return ProjectInfo(
        id=project_id,
        name=name,
        folder=folder,
        folder_path=folder_path,
        created_at=float(created_at),
        updated_at=float(updated_at),
        archived=archived,
        archived_at=float(archived_at) if archived_at is not None else None,
        thinking=thinking,
        model=model,
        token_budget=token_budget,
    )


def _parse_project_list(payload) -> ProjectList:
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise _invalid_project_response(
            "Saarthi host project list response is not ok."
        )
    active = payload.get("active")
    if not isinstance(active, str):
        raise _invalid_project_response(
            "Saarthi host project list response is missing active."
        )
    raw_projects = payload.get("projects")
    if not isinstance(raw_projects, list):
        raise _invalid_project_response(
            "Saarthi host project list response is missing projects."
        )
    projects = tuple(_parse_project_info(item) for item in raw_projects)
    ids = [project.id for project in projects]
    if len(set(ids)) != len(ids):
        raise _invalid_project_response(
            "Saarthi host project list response contains duplicate project IDs."
        )
    return ProjectList(projects=projects, active_project_id=active)


def _parse_project_identity(raw, label):
    if not isinstance(raw, dict):
        raise _invalid_project_response(
            f"Saarthi host {label} response has invalid project information."
        )
    project_id = raw.get("id")
    name = raw.get("name")
    folder = raw.get("folder")
    folder_path = raw.get("folder_path")
    if not all(isinstance(value, str) for value in (project_id, name, folder, folder_path)):
        raise _invalid_project_response(
            f"Saarthi host {label} response is missing project identity fields."
        )
    if not project_id.strip() or not name.strip():
        raise _invalid_project_response(
            f"Saarthi host {label} response has an invalid project identity."
        )
    return ProjectIdentity(
        id=project_id,
        name=name,
        folder=folder,
        folder_path=folder_path,
    )


def _parse_created_project(payload, requested_name, requested_folder):
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise _invalid_project_response(
            "Saarthi host project creation response is not ok."
        )
    created = _parse_project_identity(payload, "project creation")
    nested = _parse_project_identity(payload.get("project"), "project creation")
    if nested != created:
        raise _invalid_project_response(
            "Saarthi host project creation response contains inconsistent project data."
        )
    if created.name != requested_name or created.folder != requested_folder:
        raise _invalid_project_response(
            "Saarthi host project creation response did not match the request."
        )
    return created


def _activation_prompt(project, token):
    folder = project.folder_path or project.folder or "No workspace folder"
    name = redact_token(project.name, token)
    safe_folder = redact_token(folder, token)
    archived = " (archived)" if project.archived else ""
    return (
        f'Activate Saarthi Studio project "{name}"{archived} (ID: {project.id})?\n'
        f"Workspace folder: {safe_folder}\n"
        "This changes Saarthi Studio's active workspace. "
        "It does not grant permission to write files or run commands. "
        "Confirm only if you want to activate this exact project."
    )


def _parse_activation_response(payload, *, project_id, expected_project, token):
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise _invalid_project_response(
            "Saarthi host activation response is not ok."
        )
    identity = _parse_project_identity(payload, "activation")
    if identity.id != project_id:
        raise _invalid_project_response(
            "Saarthi host activation response returned a different project ID."
        )
    if (
        identity.name != expected_project.name
        or identity.folder != expected_project.folder
    ):
        raise _invalid_project_response(
            "Saarthi host activation response did not match the confirmed project."
        )
    workspace = payload.get("workspace")
    if not isinstance(workspace, dict):
        raise _invalid_project_response(
            "Saarthi host activation response is missing workspace status."
        )
    open_value = workspace.get("open")
    if not isinstance(open_value, bool):
        raise _invalid_project_response(
            "Saarthi host activation response has an invalid workspace.open value."
        )
    if open_value is False:
        server_message = workspace.get("message", "")
        if not isinstance(server_message, str):
            raise _invalid_project_response(
                "Saarthi host activation response has an invalid workspace message."
            )
        message = (
            "Saarthi reported that the workspace did not open. "
            "Workspace activation was not successful."
        )
        safe_message = redact_token(server_message, token)
        if safe_message:
            message = f"{message} {safe_message}"
        raise SaarthiWorkspaceActivationError(
            redact_token(message, token), status=200
        )
    workspace_name = workspace.get("name")
    workspace_path = workspace.get("path")
    if (
        not isinstance(workspace_name, str)
        or not workspace_name.strip()
        or not isinstance(workspace_path, str)
        or not workspace_path.strip()
    ):
        raise _invalid_project_response(
            "Saarthi host activation response is missing workspace details."
        )
    return WorkspaceActivationResult(
        project=identity,
        workspace_name=workspace_name,
        workspace_path=workspace_path,
    )


def _clean_task_description(value) -> str:
    if not isinstance(value, str):
        raise SaarthiValidationError("Task description must be text.")
    if any(
        (ord(char) < 32 and char not in "\t\n\r") or ord(char) == 127
        for char in value
    ):
        raise SaarthiValidationError(
            "Task description contains invalid control characters."
        )
    description = value.strip()
    if not description:
        raise SaarthiValidationError("A development task description is required.")
    if len(description) > MAX_TASK_DESCRIPTION_LENGTH:
        raise SaarthiValidationError(
            "Task description must be at most "
            f"{MAX_TASK_DESCRIPTION_LENGTH} characters."
        )
    return description


def _parse_run_id(value) -> str:
    if not isinstance(value, str):
        raise SaarthiInvalidResponseError(
            "Saarthi host returned an invalid run ID.", reason="invalid_run_id"
        )
    if not _RUN_ID_PATTERN.fullmatch(value):
        raise SaarthiInvalidResponseError(
            "Saarthi host returned an invalid run ID.", reason="invalid_run_id"
        )
    return value


def _validate_run_status(value) -> str:
    if not isinstance(value, str) or value not in RUN_STATUSES:
        raise _invalid_project_response(
            "Saarthi host returned an unknown run status."
        )
    return value


def _validate_queue_position(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _invalid_project_response(
            "Saarthi host returned an invalid queue position."
        )
    return value


def _validate_task_project_context(listed, project_id, expected=None):
    project = None
    for candidate in listed.projects:
        if candidate.id == project_id:
            project = candidate
            break
    if project is None:
        raise SaarthiNotFoundError(
            "No Saarthi project was found with the requested ID."
        )
    if expected is not None and (
        project.id != expected.id
        or project.name != expected.name
        or project.folder != expected.folder
    ):
        raise SaarthiProjectContextError(
            "The selected Saarthi project changed. Prepare a new task "
            "submission confirmation."
        )
    if project.archived:
        raise SaarthiProjectContextError(
            "The selected Saarthi project is archived. Choose an active project "
            "before submitting a task."
        )
    if listed.active_project_id != project.id:
        raise SaarthiProjectContextError(
            "The selected Saarthi project is not the active project. Activate "
            "it explicitly before submitting a task."
        )
    if not (project.folder.strip() or project.folder_path.strip()):
        raise SaarthiWorkspaceNotOpenError(
            "The selected Saarthi project has no workspace folder open. Open or "
            "activate its workspace before submitting a task."
        )
    return project


def _task_submission_prompt(project, task_description, permissions, token):
    safe_name = redact_long_text(project.name, token, 300)
    safe_folder = redact_long_text(
        project.folder_path or project.folder or "No workspace folder",
        token,
        1000,
    )
    safe_description = redact_long_text(task_description, token, 6500)
    return (
        "Submit this development task to Saarthi Studio?\n"
        f"Project: {safe_name}\n"
        f"Project ID: {project.id}\n"
        f"Workspace folder: {safe_folder}\n"
        "Task description:\n"
        f"{safe_description}\n"
        "Permissions for the agent run:\n"
        f"allowWrites: {str(permissions.allow_writes).lower()}\n"
        f"allowCommands: {str(permissions.allow_commands).lower()}\n"
        f"autoApprove: {str(permissions.auto_approve).lower()}\n"
        f"allowMcp: {str(permissions.allow_mcp).lower()}\n"
        "Submitting creates a development agent run in Saarthi Studio. "
        "It does not grant permission to write files or run commands. "
        "Saarthi Studio keeps its approval mechanism; a run may pause and "
        "wait for your approval."
    )


def _parse_run_start(payload, project_id):
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise _invalid_project_response(
            "Saarthi host run submission response is not ok."
        )
    run = payload.get("run")
    if not isinstance(run, dict):
        raise _invalid_project_response(
            "Saarthi host run submission response is missing run."
        )
    run_id = _parse_run_id(run.get("id"))
    status = _validate_run_status(run.get("status"))
    if "queuePosition" not in run:
        raise _invalid_project_response(
            "Saarthi host run submission response is missing queuePosition."
        )
    queue_position = _validate_queue_position(run.get("queuePosition"))
    if "projectId" in run:
        if not isinstance(run.get("projectId"), str):
            raise _invalid_project_response(
                "Saarthi host run submission response has an invalid projectId."
            )
        if run.get("projectId") != project_id:
            raise _invalid_project_response(
                "Saarthi host run submission response returned a different project."
            )
    return run_id, status, queue_position


def _parse_run_record(raw):
    if not isinstance(raw, dict):
        raise _invalid_project_response(
            "Saarthi host returned an invalid run entry."
        )
    run_id = _parse_run_id(raw.get("id"))
    project_id = raw.get("projectId")
    goal = raw.get("goal")
    if not isinstance(project_id, str) or not isinstance(goal, str):
        raise _invalid_project_response(
            "Saarthi host run entry is missing projectId or goal."
        )
    status = _validate_run_status(raw.get("status"))
    created_at = raw.get("createdAt")
    if not _is_json_number(created_at):
        raise _invalid_project_response(
            "Saarthi host run entry has an invalid createdAt."
        )
    flags = {
        "allowWrites": raw.get("allowWrites"),
        "allowCommands": raw.get("allowCommands"),
        "autoApprove": raw.get("autoApprove"),
        "allowMcp": raw.get("allowMcp"),
    }
    if any(not isinstance(value, bool) for value in flags.values()):
        raise _invalid_project_response(
            "Saarthi host run entry has invalid permission flags."
        )
    queue_position = _validate_queue_position(raw.get("queuePosition"))
    return RunRecord(
        id=run_id,
        project_id=project_id,
        goal=goal,
        status=status,
        created_at=float(created_at),
        allow_writes=flags["allowWrites"],
        allow_commands=flags["allowCommands"],
        auto_approve=flags["autoApprove"],
        allow_mcp=flags["allowMcp"],
        queue_position=queue_position,
    )


def _parse_run_list(payload):
    if not isinstance(payload, dict):
        raise _invalid_project_response(
            "Saarthi host run list response is invalid."
        )
    raw_runs = payload.get("runs")
    if not isinstance(raw_runs, list):
        raise _invalid_project_response(
            "Saarthi host run list response is missing runs."
        )
    runs = tuple(_parse_run_record(item) for item in raw_runs)
    ids = [run.id for run in runs]
    if len(set(ids)) != len(ids):
        raise _invalid_project_response(
            "Saarthi host run list response contains duplicate run IDs."
        )
    return RunList(runs=runs)


def validate_run_id(value) -> str:
    """Return a canonical UUID v4 run ID or raise SaarthiValidationError."""

    try:
        return _parse_run_id(value)
    except SaarthiInvalidResponseError:
        raise SaarthiValidationError(
            "A valid Saarthi run ID is required."
        ) from None


def _parse_pending_action(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _invalid_project_response(
            "Saarthi host run detail has an invalid pendingAction."
        )
    tag = value.get("tag")
    summary = value.get("summary")
    if not isinstance(tag, str) or not tag.strip():
        raise _invalid_project_response(
            "Saarthi host run detail has an invalid pending action tag."
        )
    if not isinstance(summary, str):
        raise _invalid_project_response(
            "Saarthi host run detail has an invalid pending action summary."
        )
    return PendingAction(tag=tag.strip(), summary=summary)


def _parse_run_step(raw):
    if not isinstance(raw, dict):
        raise _invalid_project_response(
            "Saarthi host run detail contains an invalid step."
        )
    seq = raw.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        raise _invalid_project_response(
            "Saarthi host run detail contains a step with an invalid seq."
        )
    action = raw.get("action")
    if not isinstance(action, str) or not action.strip():
        raise _invalid_project_response(
            "Saarthi host run detail contains a step with an invalid action."
        )
    summary = raw.get("summary")
    if not isinstance(summary, str):
        raise _invalid_project_response(
            "Saarthi host run detail contains a step with an invalid summary."
        )
    output = raw.get("output")
    if output is not None and not isinstance(output, str):
        raise _invalid_project_response(
            "Saarthi host run detail contains a step with an invalid output."
        )
    at = raw.get("at")
    if not _is_json_number(at):
        raise _invalid_project_response(
            "Saarthi host run detail contains a step with an invalid timestamp."
        )
    has_checkpoint = raw.get("hasCheckpoint")
    if not isinstance(has_checkpoint, bool):
        raise _invalid_project_response(
            "Saarthi host run detail contains a step with an invalid checkpoint flag."
        )
    status = raw.get("status")
    if not isinstance(status, str) or status not in ("", "running"):
        raise _invalid_project_response(
            "Saarthi host run detail contains a step with an unknown status."
        )
    return RunStep(
        seq=seq,
        action=action.strip(),
        summary=summary,
        output=output,
        at=float(at),
        has_checkpoint=has_checkpoint,
        status=status,
    )


def _parse_run_detail(payload, expected_run_id):
    if not isinstance(payload, dict):
        raise _invalid_project_response(
            "Saarthi host run detail response is invalid."
        )
    run_id = _parse_run_id(payload.get("id"))
    if run_id != expected_run_id:
        raise _invalid_project_response(
            "Saarthi host run detail response returned a different run ID."
        )
    project_id = payload.get("projectId")
    if not isinstance(project_id, str) or not project_id.strip():
        raise _invalid_project_response(
            "Saarthi host run detail response has an invalid projectId."
        )
    goal = payload.get("goal")
    if not isinstance(goal, str):
        raise _invalid_project_response(
            "Saarthi host run detail response has an invalid goal."
        )
    status = payload.get("status")
    if not isinstance(status, str) or status not in RUN_STATUSES:
        raise SaarthiInvalidResponseError(
            "Saarthi host run detail response has an unknown run status.",
            reason="unknown_run_status",
        )
    flags = {
        "allowWrites": payload.get("allowWrites"),
        "allowCommands": payload.get("allowCommands"),
        "autoApprove": payload.get("autoApprove"),
        "allowMcp": payload.get("allowMcp"),
    }
    if any(not isinstance(value, bool) for value in flags.values()):
        raise _invalid_project_response(
            "Saarthi host run detail response has invalid permission flags."
        )
    created_at = payload.get("createdAt")
    updated_at = payload.get("updatedAt")
    if not _is_json_number(created_at) or not _is_json_number(updated_at):
        raise _invalid_project_response(
            "Saarthi host run detail response has invalid timestamps."
        )
    steps_count = payload.get("steps")
    if (
        isinstance(steps_count, bool)
        or not isinstance(steps_count, int)
        or steps_count < 0
    ):
        raise _invalid_project_response(
            "Saarthi host run detail response has an invalid step count."
        )
    raw_steps = payload.get("stepList")
    if not isinstance(raw_steps, list):
        raise _invalid_project_response(
            "Saarthi host run detail response is missing stepList."
        )
    steps = tuple(_parse_run_step(item) for item in raw_steps)
    seqs = [step.seq for step in steps]
    if len(set(seqs)) != len(seqs):
        raise _invalid_project_response(
            "Saarthi host run detail response contains duplicate step numbers."
        )
    steps = tuple(sorted(steps, key=lambda step: step.seq))
    if steps_count != len(steps):
        raise _invalid_project_response(
            "Saarthi host run detail response has an inconsistent step count."
        )
    if "pendingAction" not in payload:
        raise _invalid_project_response(
            "Saarthi host run detail response is missing pendingAction."
        )
    pending_action = _parse_pending_action(payload.get("pendingAction"))
    error_value = payload.get("error", "")
    if error_value is None:
        error_value = ""
    if not isinstance(error_value, str):
        raise _invalid_project_response(
            "Saarthi host run detail response has an invalid error field."
        )
    queue_position = payload.get("queuePosition")
    if queue_position is not None:
        if (
            isinstance(queue_position, bool)
            or not isinstance(queue_position, int)
            or queue_position < 0
        ):
            raise _invalid_project_response(
                "Saarthi host run detail response has an invalid queuePosition."
            )
    started_at = payload.get("startedAt")
    if started_at is not None and not _is_json_number(started_at):
        raise _invalid_project_response(
            "Saarthi host run detail response has an invalid startedAt."
        )
    worktree = payload.get("worktree")
    if worktree is not None and not isinstance(worktree, str):
        raise _invalid_project_response(
            "Saarthi host run detail response has an invalid worktree."
        )
    return RunDetail(
        id=run_id,
        project_id=project_id.strip(),
        goal=goal,
        status=status,
        created_at=float(created_at),
        updated_at=float(updated_at),
        allow_writes=flags["allowWrites"],
        allow_commands=flags["allowCommands"],
        auto_approve=flags["autoApprove"],
        allow_mcp=flags["allowMcp"],
        steps_count=steps_count,
        queue_position=queue_position,
        started_at=float(started_at) if started_at is not None else None,
        pending_action=pending_action,
        error=error_value if error_value else None,
        steps=steps,
        worktree=worktree,
    )


def _run_matches_submission(
    run, *, goal, project_id, submitted_at, inspected_at
):
    return (
        run.project_id == project_id
        and run.goal == goal
        and run.allow_writes is False
        and run.allow_commands is False
        and run.auto_approve is False
        and run.allow_mcp is False
        and submitted_at - RUN_MATCH_CLOCK_SKEW_SECONDS
        <= run.created_at
        <= inspected_at + RUN_MATCH_CLOCK_SKEW_SECONDS
    )


class SaarthiClient:
    """Synchronous client. Call from a background worker, not the Qt UI thread."""

    def __init__(self, config: SaarthiConfig, session=None):
        if not isinstance(config, SaarthiConfig):
            raise SaarthiConfigurationError("A SaarthiConfig instance is required.")
        if config.verify_tls is not True:
            raise SaarthiConfigurationError(
                "TLS certificate verification cannot be disabled."
            )
        self.config = config
        self._session = session
        self._owns_session = False
        self._closed = False
        self._operation_lock = threading.Lock()
        self._active_operation = None
        self._used_confirmations = set()

    def close(self):
        self._closed = True
        if self._owns_session and self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None
            self._owns_session = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def _ensure_enabled(self):
        if not self.config.enabled:
            raise SaarthiConfigurationError(
                "Saarthi integration is disabled."
            )
        if self.config.verify_tls is not True:
            raise SaarthiConfigurationError(
                "TLS certificate verification cannot be disabled."
            )
        if self._closed:
            raise SaarthiConfigurationError("Saarthi client is closed.")

    def _get_session(self):
        if self._session is None:
            self._session = requests.Session()
            self._owns_session = True
        return self._session

    @contextmanager
    def _operation_guard(self, operation_key):
        """Allow only one JARVIS-initiated mutation at a time on this client."""

        with self._operation_lock:
            if self._active_operation is not None:
                raise SaarthiOperationInProgressError(
                    "Another Saarthi operation is already in progress."
                )
            self._active_operation = operation_key
        try:
            yield
        finally:
            with self._operation_lock:
                if self._active_operation == operation_key:
                    self._active_operation = None

    @staticmethod
    def _raise_transport_error(error):
        if isinstance(error, (requests.exceptions.SSLError, ssl.SSLError)):
            raise SaarthiTLSError(
                "TLS certificate verification failed for Saarthi host."
            ) from None
        if isinstance(error, (requests.exceptions.Timeout, TimeoutError)):
            raise SaarthiTimeoutError(
                "Saarthi host request timed out."
            ) from None
        if isinstance(error, ConnectionRefusedError):
            raise SaarthiConnectionError(
                "Could not connect to Saarthi host."
            ) from None
        if isinstance(
            error, (requests.exceptions.ConnectionError, requests.exceptions.RequestException)
        ):
            raise SaarthiConnectionError(
                "Could not connect to Saarthi host."
            ) from None
        raise SaarthiConnectionError(
            "Could not connect to Saarthi host."
        ) from None

    def _request_json(self, path: str, *, method: str = "GET", json_body=None) -> dict:
        self._ensure_enabled()
        if method not in ("GET", "POST"):
            raise SaarthiConfigurationError("Unsupported Saarthi request method.")
        url = f"{self.config.base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self.config.host_token}",
            "Accept": "application/json",
        }
        verify = (
            str(self.config.ca_cert_path)
            if self.config.ca_cert_path is not None
            else True
        )
        timeout = (self.config.connection_timeout, self.config.read_timeout)
        session = self._get_session()
        try:
            if method == "GET":
                response = session.get(
                    url,
                    headers=headers,
                    timeout=timeout,
                    verify=verify,
                    allow_redirects=False,
                )
            else:
                headers["Content-Type"] = "application/json"
                response = session.post(
                    url,
                    headers=headers,
                    json=json_body,
                    timeout=timeout,
                    verify=verify,
                    allow_redirects=False,
                )
        except Exception as error:
            self._raise_transport_error(error)

        status = getattr(response, "status_code", None)
        if not isinstance(status, int) or status < 100 or status > 599:
            raise SaarthiInvalidResponseError(
                "Saarthi host returned an invalid HTTP status.",
                reason="invalid_payload",
            )

        if not 200 <= status < 300:
            parsed = _parse_error_response(response, self.config.host_token)
            retry_after = _parse_retry_after(response)
            code_part = f" ({parsed.code})" if parsed.code else ""
            server_part = redact_token(parsed.message, self.config.host_token)
            message = f"Saarthi host returned HTTP {status}{code_part}."
            if server_part:
                message = f"{message} {server_part}"
            message = redact_token(message, self.config.host_token)
            kwargs = {
                "status": status,
                "code": parsed.code,
                "request_id": parsed.request_id,
                "retry_after": retry_after,
                "shape": parsed.shape,
            }
            if status == 401:
                raise SaarthiAuthenticationError(message, **kwargs)
            if status == 403:
                raise SaarthiForbiddenError(message, **kwargs)
            if status == 404:
                raise SaarthiNotFoundError(message, **kwargs)
            if status == 429:
                raise SaarthiRateLimitError(message, **kwargs)
            if 500 <= status <= 599:
                raise SaarthiServerError(message, **kwargs)
            raise SaarthiHttpError(message, **kwargs)

        method = getattr(response, "json", None)
        if not callable(method):
            raise SaarthiInvalidResponseError(
                "Saarthi host returned malformed JSON.",
                reason="malformed_json",
            )
        try:
            payload = method()
        except Exception:
            raise SaarthiInvalidResponseError(
                "Saarthi host returned malformed JSON.",
                reason="malformed_json",
            ) from None
        if not isinstance(payload, dict):
            raise SaarthiInvalidResponseError(
                "Saarthi host returned an invalid API response.",
                reason="invalid_payload",
            )
        return payload

    def health(self) -> HealthInfo:
        payload = self._request_json(HEALTH_PATH)
        api_version = payload.get("api_version")
        host_id = payload.get("host_id")
        product = payload.get("product", "")
        if payload.get("ok") is not True:
            raise SaarthiInvalidResponseError(
                "Saarthi host health response is not ok.",
                reason="invalid_payload",
            )
        if not isinstance(api_version, str) or not api_version.strip():
            raise SaarthiInvalidResponseError(
                "Saarthi host health response is missing api_version.",
                reason="invalid_payload",
            )
        if not isinstance(host_id, str) or not host_id.strip():
            raise SaarthiInvalidResponseError(
                "Saarthi host health response is missing host_id.",
                reason="invalid_payload",
            )
        if not isinstance(product, str):
            raise SaarthiInvalidResponseError(
                "Saarthi host health response has an invalid product field.",
                reason="invalid_payload",
            )
        return HealthInfo(
            ok=True,
            product=product.strip(),
            api_version=api_version.strip(),
            host_id=host_id.strip(),
        )

    def get_health(self) -> HealthInfo:
        return self.health()

    def capabilities(self) -> CapabilitiesInfo:
        payload = self._request_json(CAPABILITIES_PATH)
        api_version = payload.get("api_version")
        if not isinstance(api_version, str) or not api_version.strip():
            raise SaarthiInvalidResponseError(
                "Saarthi host capabilities response is missing api_version.",
                reason="invalid_payload",
            )
        raw_features = payload.get("features")
        if not isinstance(raw_features, dict):
            raise SaarthiInvalidResponseError(
                "Saarthi host capabilities response has invalid features.",
                reason="invalid_payload",
            )
        features = {}
        for key, value in raw_features.items():
            if not isinstance(key, str) or not isinstance(value, bool):
                raise SaarthiInvalidResponseError(
                    "Saarthi host capabilities response has invalid features.",
                    reason="invalid_payload",
                )
            features[key] = value
        model_policy = payload.get("model_policy", "")
        if not isinstance(model_policy, str):
            raise SaarthiInvalidResponseError(
                "Saarthi host capabilities response has invalid model_policy.",
                reason="invalid_payload",
            )
        raw_limits = payload.get("limits", {})
        if not isinstance(raw_limits, dict):
            raise SaarthiInvalidResponseError(
                "Saarthi host capabilities response has invalid limits.",
                reason="invalid_payload",
            )
        return CapabilitiesInfo(
            api_version=api_version.strip(),
            model_policy=model_policy,
            features=features,
            limits=dict(raw_limits),
        )

    def get_capabilities(self) -> CapabilitiesInfo:
        return self.capabilities()

    def list_projects(self) -> ProjectList:
        """List projects from GET /api/host/v1/projects."""

        self._ensure_enabled()
        payload = self._request_json(PROJECTS_PATH)
        return _parse_project_list(payload)

    def create_project(self, name, folder="") -> ProjectIdentity:
        """Create a project with POST /api/host/v1/projects.

        The request is made once. A timeout is not retried. This method never
        activates the created project.
        """

        self._ensure_enabled()
        clean_name = _clean_project_name(name)
        clean_folder = _clean_project_folder(folder)
        with self._operation_guard(f"create:{clean_name}:{clean_folder}"):
            payload = self._request_json(
                PROJECTS_PATH,
                method="POST",
                json_body={"name": clean_name, "folder": clean_folder},
            )
            return _parse_created_project(payload, clean_name, clean_folder)

    def prepare_workspace_activation(self, project_id) -> WorkspaceActivationProposal:
        """Resolve the exact project and build an explicit confirmation prompt.

        This method performs only a GET request. It never sends an activation
        request. The returned proposal must be confirmed by the user before
        activate_project() can send anything.
        """

        self._ensure_enabled()
        clean_id = _validate_project_id(project_id)
        listed = self.list_projects()
        for project in listed.projects:
            if project.id == clean_id:
                return WorkspaceActivationProposal(
                    confirmation_id=secrets.token_urlsafe(24),
                    project=project,
                    prompt=_activation_prompt(project, self.config.host_token),
                )
        raise SaarthiNotFoundError(
            "No Saarthi project was found with the requested ID."
        )

    def activate_project(
        self, project_id, *, confirmation=None
    ) -> WorkspaceActivationResult:
        """Activate one exact project after explicit user confirmation.

        The request is sent once, only after confirmation.approved is true and
        the confirmation matches the requested project. A timeout is never
        retried automatically.
        """

        self._ensure_enabled()
        clean_id = _validate_project_id(project_id)
        if not isinstance(confirmation, WorkspaceActivationConfirmation):
            raise SaarthiConfirmationRequiredError(
                "Explicit user confirmation is required before activating a Saarthi workspace."
            )
        if confirmation.approved is not True:
            raise SaarthiConfirmationRequiredError(
                "Saarthi workspace activation was not confirmed by the user."
            )
        if confirmation.project.id != clean_id:
            raise SaarthiConfirmationRequiredError(
                "The activation confirmation does not match the requested project."
            )
        with self._operation_guard(f"activate:{clean_id}"):
            with self._operation_lock:
                if confirmation.confirmation_id in self._used_confirmations:
                    raise SaarthiConfirmationRequiredError(
                        "This activation confirmation has already been used."
                    )
                # Consume before sending so an ambiguous timeout cannot be
                # followed by an accidental duplicate POST with the same answer.
                self._used_confirmations.add(confirmation.confirmation_id)
            path = f"{PROJECTS_PATH}/{quote(clean_id, safe='')}/activate"
            payload = self._request_json(path, method="POST", json_body={})
            return _parse_activation_response(
                payload,
                project_id=clean_id,
                expected_project=confirmation.project,
                token=self.config.host_token,
            )

    def list_recent_runs(self) -> RunList:
        """List recent runs from GET /api/host/v1/runs."""

        self._ensure_enabled()
        payload = self._request_json(RUNS_PATH)
        return _parse_run_list(payload)

    def get_run(self, run_id) -> RunDetail:
        """Read one run and its ordered step list from GET /runs/{id}."""

        self._ensure_enabled()
        clean_id = validate_run_id(run_id)
        path = f"{RUNS_PATH}/{quote(clean_id, safe='')}"
        payload = self._request_json(path)
        return _parse_run_detail(payload, clean_id)

    def prepare_task_submission(
        self, project_id, task_description
    ) -> TaskSubmissionProposal:
        """Resolve the explicit project/workspace and build a confirmation prompt.

        This method performs only a GET request. It never sends a task POST and
        never activates or changes a workspace.
        """

        self._ensure_enabled()
        clean_id = _validate_project_id(project_id)
        description = _clean_task_description(task_description)
        listed = self.list_projects()
        project = _validate_task_project_context(listed, clean_id)
        return TaskSubmissionProposal(
            confirmation_id=secrets.token_urlsafe(24),
            project=project,
            task_description=description,
            permissions=TASK_PERMISSIONS,
            prompt=_task_submission_prompt(
                project, description, TASK_PERMISSIONS, self.config.host_token
            ),
        )

    @staticmethod
    def _is_ambiguous_run_error(error):
        if isinstance(
            error,
            (
                SaarthiTimeoutError,
                SaarthiConnectionError,
                SaarthiInvalidResponseError,
            ),
        ):
            return True
        if isinstance(error, SaarthiServerError) and error.status != 503:
            return True
        return False

    def _reconcile_ambiguous_submission(
        self,
        *,
        project,
        task_description,
        submitted_at,
        original_error,
    ):
        original_category = getattr(original_error, "category", "invalid_response")
        original_reason = getattr(original_error, "reason", None)
        try:
            inspected = self.list_recent_runs()
        except Exception:
            raise SaarthiSubmissionOutcomeUnknownError(
                "Task submission status is unknown because Saarthi Studio could "
                "not be inspected after an unclear response. Inspect Saarthi "
                "Studio before trying again.",
                reason="inspection_failed",
                original_category=original_category,
                original_reason=original_reason,
                matching_runs=0,
            ) from None
        inspected_at = time.time()
        matches = [
            run
            for run in inspected.runs
            if _run_matches_submission(
                run,
                goal=task_description,
                project_id=project.id,
                submitted_at=submitted_at,
                inspected_at=inspected_at,
            )
        ]
        if len(matches) == 1:
            run = matches[0]
            return TaskSubmissionResult(
                run_id=run.id,
                status=run.status,
                queue_position=run.queue_position,
                project=ProjectIdentity(
                    id=project.id,
                    name=project.name,
                    folder=project.folder,
                    folder_path=project.folder_path,
                ),
                task_description=task_description,
                permissions=TASK_PERMISSIONS,
                adopted_existing=True,
                confirmed_by="recent_runs",
            )
        if not matches:
            raise SaarthiSubmissionOutcomeUnknownError(
                "Task submission status is unknown. No matching recent Saarthi "
                "run was found. Inspect Saarthi Studio before trying again.",
                reason="no_match",
                original_category=original_category,
                original_reason=original_reason,
                matching_runs=0,
            )
        raise SaarthiSubmissionOutcomeUnknownError(
            "Task submission status is unknown. "
            f"{len(matches)} possible matching Saarthi runs were found. "
            "Inspect Saarthi Studio before trying again.",
            reason="multiple_matches",
            original_category=original_category,
            original_reason=original_reason,
            matching_runs=len(matches),
        )

    def submit_development_task(
        self, project_id, task_description, *, confirmation=None
    ) -> TaskSubmissionResult:
        """Submit one development task after explicit user confirmation.

        The request is sent once with all permission flags fixed to false. An
        ambiguous outcome is inspected through GET /api/host/v1/runs and never
        followed by a duplicate POST.
        """

        self._ensure_enabled()
        clean_id = _validate_project_id(project_id)
        description = _clean_task_description(task_description)
        if not isinstance(confirmation, TaskSubmissionConfirmation):
            raise SaarthiConfirmationRequiredError(
                "Explicit user confirmation is required before submitting a "
                "Saarthi development task."
            )
        if confirmation.approved is not True:
            raise SaarthiConfirmationRequiredError(
                "Saarthi development task submission was not confirmed by the user."
            )
        if confirmation.project.id != clean_id:
            raise SaarthiConfirmationRequiredError(
                "The task submission confirmation does not match the requested project."
            )
        if confirmation.task_description != description:
            raise SaarthiConfirmationRequiredError(
                "The task description does not match the confirmed description."
            )
        if confirmation.permissions != TASK_PERMISSIONS:
            raise SaarthiConfirmationRequiredError(
                "The task permission settings do not match the required safe defaults."
            )
        with self._operation_guard(f"submit_task:{clean_id}"):
            with self._operation_lock:
                if confirmation.confirmation_id in self._used_confirmations:
                    raise SaarthiConfirmationRequiredError(
                        "This task submission confirmation has already been used."
                    )
                # Consume before sending so an ambiguous outcome cannot lead to
                # an accidental duplicate POST with the same answer.
                self._used_confirmations.add(confirmation.confirmation_id)
            listed = self.list_projects()
            project = _validate_task_project_context(
                listed, clean_id, expected=confirmation.project
            )
            request_body = {
                "goal": description,
                "allowWrites": False,
                "allowCommands": False,
                "autoApprove": False,
                "allowMcp": False,
            }
            submitted_at = time.time()
            try:
                payload = self._request_json(
                    RUNS_PATH, method="POST", json_body=request_body
                )
            except SaarthiError as error:
                if self._is_ambiguous_run_error(error):
                    return self._reconcile_ambiguous_submission(
                        project=project,
                        task_description=description,
                        submitted_at=submitted_at,
                        original_error=error,
                    )
                if (
                    isinstance(error, SaarthiHttpError)
                    and error.status in (400, 409, 422)
                    and not isinstance(
                        error,
                        (
                            SaarthiAuthenticationError,
                            SaarthiForbiddenError,
                            SaarthiRateLimitError,
                            SaarthiNotFoundError,
                        ),
                    )
                ):
                    raise SaarthiSubmissionRejectedError(
                        str(error),
                        status=error.status,
                        code=error.code,
                        request_id=error.request_id,
                        retry_after=error.retry_after,
                        shape=error.shape,
                    ) from None
                raise
            try:
                run_id, status, queue_position = _parse_run_start(
                    payload, clean_id
                )
            except SaarthiInvalidResponseError as error:
                return self._reconcile_ambiguous_submission(
                    project=project,
                    task_description=description,
                    submitted_at=submitted_at,
                    original_error=error,
                )
            return TaskSubmissionResult(
                run_id=run_id,
                status=status,
                queue_position=queue_position,
                project=ProjectIdentity(
                    id=project.id,
                    name=project.name,
                    folder=project.folder,
                    folder_path=project.folder_path,
                ),
                task_description=description,
                permissions=TASK_PERMISSIONS,
                adopted_existing=False,
                confirmed_by="post_response",
            )

    def prepare_run_approval(self, run_id) -> RunApprovalProposal:
        """Read one run and require a real pending approval request.

        Performs only GET. Never approves, rejects, or changes permissions.
        """

        self._ensure_enabled()
        clean_id = validate_run_id(run_id)
        detail = self.get_run(clean_id)
        if detail.status != "awaiting_approval" or detail.pending_action is None:
            raise SaarthiValidationError(
                "This run is not waiting for an approval decision."
            )
        action = detail.pending_action
        permissions = (
            f"File writes: {'allowed' if detail.allow_writes else 'not allowed'}\n"
            f"Commands: {'allowed' if detail.allow_commands else 'not allowed'}\n"
            f"Automatic approval: {'on' if detail.auto_approve else 'off'}\n"
            f"MCP: {'allowed' if detail.allow_mcp else 'not allowed'}"
        )
        prompt = redact_token(
            "Approve this requested operation in Saarthi Studio?\n\n"
            f"Run: {clean_id}\n"
            f"Task: {detail.goal}\n"
            f"Operation: {action.summary or action.tag}\n"
            f"Action type: {action.tag}\n"
            f"{permissions}",
            self.config.host_token,
        )
        return RunApprovalProposal(
            confirmation_id=secrets.token_urlsafe(24),
            run_id=clean_id,
            project_id=detail.project_id,
            goal=detail.goal,
            status=detail.status,
            pending_action=action,
            allow_writes=detail.allow_writes,
            allow_commands=detail.allow_commands,
            auto_approve=detail.auto_approve,
            allow_mcp=detail.allow_mcp,
            prompt=prompt,
        )

    def decide_run_approval(
        self, run_id, *, confirmation=None
    ) -> RunControlResult:
        """Send one confirmed approve/reject POST to Saarthi Studio."""

        self._ensure_enabled()
        clean_id = validate_run_id(run_id)
        if not isinstance(confirmation, RunControlConfirmation):
            raise SaarthiConfirmationRequiredError(
                "Explicit user confirmation is required before approving or rejecting."
            )
        if confirmation.kind != "approve" or confirmation.run_id != clean_id:
            raise SaarthiConfirmationRequiredError(
                "The approval confirmation does not match the requested run."
            )
        if self._closed:
            raise SaarthiConfigurationError("Saarthi client is closed.")
        with self._operation_guard(f"approve:{clean_id}"):
            with self._operation_lock:
                if confirmation.confirmation_id in self._used_confirmations:
                    raise SaarthiConfirmationRequiredError(
                        "This approval confirmation was already used."
                    )
                self._used_confirmations.add(confirmation.confirmation_id)
            path = f"{RUNS_PATH}/{quote(clean_id, safe='')}/approve"
            payload = self._request_json(
                path,
                method="POST",
                json_body={"approve": bool(confirmation.approved)},
            )
        if payload.get("ok") is not True:
            raise SaarthiInvalidResponseError(
                "Saarthi host did not confirm the approval decision."
            )
        status = _validate_run_status(payload.get("status"))
        if confirmation.approved is False and status != "failed":
            raise SaarthiInvalidResponseError(
                "Saarthi host returned an unexpected status for a rejected action."
            )
        return RunControlResult(
            run_id=clean_id,
            action="approve" if confirmation.approved else "reject",
            status=status,
            approved=confirmation.approved,
        )

    def prepare_run_cancellation(self, run_id) -> RunCancellationProposal:
        """Read one non-terminal run before asking the user about cancellation."""

        self._ensure_enabled()
        clean_id = validate_run_id(run_id)
        detail = self.get_run(clean_id)
        if detail.status not in (
            "queued",
            "running",
            "awaiting_approval",
            "paused",
        ):
            raise SaarthiValidationError(
                "This run has already finished and cannot be cancelled."
            )
        prompt = redact_token(
            "Cancel this Saarthi run? Cancellation may interrupt the current "
            "execution step.\n\n"
            f"Run: {clean_id}\n"
            f"Task: {detail.goal}\n"
            f"Current status: {detail.status}",
            self.config.host_token,
        )
        return RunCancellationProposal(
            confirmation_id=secrets.token_urlsafe(24),
            run_id=clean_id,
            project_id=detail.project_id,
            goal=detail.goal,
            status=detail.status,
            prompt=prompt,
        )

    def cancel_run(
        self, run_id, *, confirmation=None
    ) -> RunControlResult:
        """Send one confirmed cancel POST to Saarthi Studio.

        A run is reported as cancelled only when Saarthi answers with
        ok: true and status: cancelled.
        """

        self._ensure_enabled()
        clean_id = validate_run_id(run_id)
        if not isinstance(confirmation, RunControlConfirmation):
            raise SaarthiConfirmationRequiredError(
                "Explicit user confirmation is required before cancelling a run."
            )
        if confirmation.kind != "cancel" or confirmation.run_id != clean_id:
            raise SaarthiConfirmationRequiredError(
                "The cancellation confirmation does not match the requested run."
            )
        if self._closed:
            raise SaarthiConfigurationError("Saarthi client is closed.")
        with self._operation_guard(f"cancel:{clean_id}"):
            with self._operation_lock:
                if confirmation.confirmation_id in self._used_confirmations:
                    raise SaarthiConfirmationRequiredError(
                        "This cancellation confirmation was already used."
                    )
                self._used_confirmations.add(confirmation.confirmation_id)
            path = f"{RUNS_PATH}/{quote(clean_id, safe='')}/cancel"
            payload = self._request_json(path, method="POST", json_body={})
        if payload.get("ok") is not True:
            raise SaarthiInvalidResponseError(
                "Saarthi host did not confirm the cancellation."
            )
        status = _validate_run_status(payload.get("status"))
        if status != "cancelled":
            raise SaarthiInvalidResponseError(
                "Saarthi host did not confirm that the run was cancelled."
            )
        return RunControlResult(
            run_id=clean_id, action="cancel", status=status
        )

    def is_reachable(self) -> bool:
        """Return True when the host answered over verified TLS/HTTPS.

        Authentication and payload validity are reported separately; this
        method never treats an HTTP error as proof of integration readiness.
        """

        if not self.config.enabled:
            return False
        try:
            self.health()
            return True
        except SaarthiError as error:
            return error.category in {
                "authentication",
                "forbidden",
                "rate_limit",
                "server",
                "http",
                "invalid_response",
            }
        except Exception:
            return False

    def development_tasks_available(self) -> bool:
        """True only when capabilities report features.agent_runs == true."""

        return self.capabilities().development_tasks_available

    def check_connection(self) -> ConnectionStatus:
        """Run health and capabilities checks without raising.

        HTTP 200 alone is not readiness: a valid health response is required
        first, then valid capabilities with API version 1 and agent_runs=true.
        """

        if not self.config.enabled:
            return ConnectionStatus(
                error_category="configuration",
                error_message="Saarthi integration is disabled.",
            )
        try:
            health = self.health()
        except SaarthiError as error:
            status = ConnectionStatus.from_error(error)
            return replace(
                status,
                error_message=redact_token(status.error_message, self.config.host_token),
            )
        except Exception:
            return ConnectionStatus(
                reachable=True,
                authenticated=False,
                error_category="invalid_response",
                error_message="Saarthi host returned an unrecognized response.",
            )

        try:
            capabilities = self.capabilities()
        except SaarthiError as error:
            status = ConnectionStatus.from_error(error)
            return replace(
                status,
                reachable=True,
                authenticated=True,
                api_version=health.api_version,
                host_id=health.host_id,
                product=health.product,
                error_message=redact_token(status.error_message, self.config.host_token),
            )
        except Exception:
            return ConnectionStatus(
                reachable=True,
                authenticated=True,
                api_version=health.api_version,
                host_id=health.host_id,
                product=health.product,
                error_category="invalid_response",
                error_message="Saarthi host returned an unrecognized capabilities response.",
            )

        error_category = None
        error_message = None
        development_available = False
        if health.api_version != capabilities.api_version:
            error_category = "invalid_response"
            error_message = "Saarthi host reported inconsistent API versions."
        elif health.api_version != SUPPORTED_API_VERSION:
            error_category = "unsupported_version"
            error_message = "Saarthi host API version is not supported."
        else:
            development_available = capabilities.development_tasks_available

        return ConnectionStatus(
            reachable=True,
            authenticated=True,
            api_version=health.api_version,
            host_id=health.host_id,
            product=health.product,
            capabilities=capabilities,
            development_tasks_available=development_available,
            error_category=error_category,
            error_message=error_message,
        )

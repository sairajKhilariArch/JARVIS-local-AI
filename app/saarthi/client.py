"""HTTPS client for the verified Phase 2 Saarthi Studio Host API endpoints.

Phase 3.1 exposes health and capabilities. Phase 3.2 adds project listing,
project creation, and explicit-confirmation workspace activation. No
conversation, chat, file-write, command or task-submission endpoints are
exposed.
"""

import json
import math
import re
import secrets
import ssl
import threading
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
SUPPORTED_API_VERSION = "1"
MAX_PROJECT_NAME_LENGTH = 64
MAX_PROJECT_FOLDER_LENGTH = 4000

_CODE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_PROJECT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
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


class SaarthiWorkspaceActivationError(SaarthiError):
    category = "workspace_not_open"

    def __init__(self, message, *, reason="workspace_not_open", **kwargs):
        super().__init__(message, **kwargs)
        self.reason = reason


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

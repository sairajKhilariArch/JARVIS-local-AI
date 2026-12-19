"""HTTPS client for the verified Phase 2 Saarthi Studio Host API endpoints.

Only GET /api/host/v1/health and GET /api/host/v1/capabilities are exposed.
No project, workspace, conversation, chat or task-submission endpoints are
implemented in this phase.
"""

import json
import re
import ssl
from dataclasses import dataclass, replace
from typing import Any, Optional

import requests

from app.saarthi.config import (
    SaarthiConfig,
    SaarthiConfigError,
)


HEALTH_PATH = "/api/host/v1/health"
CAPABILITIES_PATH = "/api/host/v1/capabilities"
SUPPORTED_API_VERSION = "1"

_CODE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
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

    def _request_json(self, path: str) -> dict:
        self._ensure_enabled()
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
        session = self._get_session()
        try:
            response = session.get(
                url,
                headers=headers,
                timeout=(self.config.connection_timeout, self.config.read_timeout),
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

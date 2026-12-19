"""Saarthi Studio connection foundation (Phase 3.1).

This package provides strict configuration, an HTTPS client limited to the
verified health and capabilities endpoints, and a background worker that uses
JARVIS's existing queue-based event mechanism.
"""

from app.saarthi.client import (
    CAPABILITIES_PATH,
    HEALTH_PATH,
    SUPPORTED_API_VERSION,
    CapabilitiesInfo,
    ConnectionStatus,
    HealthInfo,
    SaarthiAuthenticationError,
    SaarthiClient,
    SaarthiConfigurationError,
    SaarthiConnectionError,
    SaarthiError,
    SaarthiForbiddenError,
    SaarthiHttpError,
    SaarthiInvalidResponseError,
    SaarthiRateLimitError,
    SaarthiServerError,
    SaarthiTLSError,
    SaarthiTimeoutError,
    redact_token,
)
from app.saarthi.config import (
    SaarthiConfig,
    SaarthiConfigError,
    clamp_poll_interval,
    normalize_base_url,
)
from app.saarthi.worker import SaarthiConnectionWorker

__all__ = [
    "CAPABILITIES_PATH",
    "HEALTH_PATH",
    "SUPPORTED_API_VERSION",
    "CapabilitiesInfo",
    "ConnectionStatus",
    "HealthInfo",
    "SaarthiAuthenticationError",
    "SaarthiClient",
    "SaarthiConfig",
    "SaarthiConfigError",
    "SaarthiConfigurationError",
    "SaarthiConnectionError",
    "SaarthiConnectionWorker",
    "SaarthiError",
    "SaarthiForbiddenError",
    "SaarthiHttpError",
    "SaarthiInvalidResponseError",
    "SaarthiRateLimitError",
    "SaarthiServerError",
    "SaarthiTLSError",
    "SaarthiTimeoutError",
    "clamp_poll_interval",
    "normalize_base_url",
    "redact_token",
]

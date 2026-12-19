"""Strict configuration for the JARVIS <-> Saarthi Studio connection.

The bearer token is read only from the SAARTHI_HOST_TOKEN environment
variable. It is never stored in configuration files, UI preferences, logs,
exception messages or environment dumps.
"""

import ipaddress
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import urlsplit

from config.settings import Settings


DEFAULT_HOST_API_URL = getattr(
    Settings, "SAARTHI_HOST_API_URL", "https://127.0.0.1:8766"
)
DEFAULT_CONNECTION_TIMEOUT = 2.0
DEFAULT_READ_TIMEOUT = 10.0
DEFAULT_POLL_INTERVAL = 2.0
MIN_POLL_INTERVAL = 1.0
MAX_POLL_INTERVAL = 10.0


class SaarthiConfigError(ValueError):
    """Malformed or unsafe Saarthi configuration. Never contains the token."""


def _parse_bool(raw, name):
    if isinstance(raw, bool):
        return raw
    if not isinstance(raw, str):
        raise SaarthiConfigError(f"{name} must be true or false.")
    value = raw.strip().lower()
    if value == "true":
        return True
    if value == "false":
        return False
    raise SaarthiConfigError(f"{name} must be true or false.")


def normalize_base_url(raw) -> str:
    """Return a normalized HTTPS loopback origin, or raise SaarthiConfigError."""

    if not isinstance(raw, str):
        raise SaarthiConfigError("SAARTHI_HOST_API_URL must be a URL string.")
    value = raw.strip()
    if not value:
        raise SaarthiConfigError("SAARTHI_HOST_API_URL must not be empty.")

    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise SaarthiConfigError(
            "SAARTHI_HOST_API_URL is not a valid URL."
        ) from None

    if parts.scheme.lower() != "https":
        raise SaarthiConfigError("SAARTHI_HOST_API_URL must use https://.")
    if parts.username is not None or parts.password is not None:
        raise SaarthiConfigError(
            "SAARTHI_HOST_API_URL must not contain a username or password."
        )
    if parts.query or parts.fragment:
        raise SaarthiConfigError(
            "SAARTHI_HOST_API_URL must be an origin with no query or fragment."
        )
    if parts.path not in ("", "/"):
        raise SaarthiConfigError(
            "SAARTHI_HOST_API_URL must be an origin with no path."
        )

    host = parts.hostname
    if not host:
        raise SaarthiConfigError("SAARTHI_HOST_API_URL must include a host.")

    normalized_host = host.lower().rstrip(".")
    if normalized_host != "localhost":
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            raise SaarthiConfigError(
                "SAARTHI_HOST_API_URL must use a loopback IP address or localhost."
            ) from None
        if not address.is_loopback:
            raise SaarthiConfigError(
                "SAARTHI_HOST_API_URL must use a loopback address only."
            )

    if port is not None and not (1 <= port <= 65535):
        raise SaarthiConfigError(
            "SAARTHI_HOST_API_URL has an invalid port."
        )

    netloc = f"[{normalized_host}]" if ":" in normalized_host else normalized_host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return f"https://{netloc}"


def clamp_poll_interval(value) -> float:
    if isinstance(value, bool):
        raise SaarthiConfigError(
            "SAARTHI_POLL_INTERVAL must be a number of seconds."
        )
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise SaarthiConfigError(
            "SAARTHI_POLL_INTERVAL must be a number of seconds."
        ) from None
    if not math.isfinite(number):
        raise SaarthiConfigError(
            "SAARTHI_POLL_INTERVAL must be a finite number of seconds."
        )
    return max(MIN_POLL_INTERVAL, min(MAX_POLL_INTERVAL, number))


def _parse_timeout(value, name) -> float:
    if isinstance(value, bool):
        raise SaarthiConfigError(f"{name} must be a positive number of seconds.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise SaarthiConfigError(
            f"{name} must be a positive number of seconds."
        ) from None
    if not math.isfinite(number) or number <= 0:
        raise SaarthiConfigError(
            f"{name} must be a positive number of seconds."
        )
    return number


def validate_token(token) -> str:
    """Validate without ever echoing the value."""

    if token is None:
        return ""
    if not isinstance(token, str):
        raise SaarthiConfigError("SAARTHI_HOST_TOKEN must be text.")
    if token == "":
        return ""
    if token != token.strip():
        raise SaarthiConfigError(
            "SAARTHI_HOST_TOKEN must not contain leading or trailing whitespace."
        )
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in token):
        raise SaarthiConfigError(
            "SAARTHI_HOST_TOKEN contains invalid characters."
        )
    if len(token) > 4096:
        raise SaarthiConfigError("SAARTHI_HOST_TOKEN is too long.")
    return token


def _normalize_ca_path(raw) -> Optional[Path]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    path = Path(text).expanduser()
    try:
        if not path.is_file():
            raise SaarthiConfigError(
                "SAARTHI_CA_CERT_PATH must point to an existing file."
            )
    except OSError:
        raise SaarthiConfigError(
            "SAARTHI_CA_CERT_PATH could not be read."
        ) from None
    return path


@dataclass(frozen=True)
class SaarthiConfig:
    """Validated Saarthi connection settings.

    The token field is excluded from repr/str output.
    """

    enabled: bool = False
    base_url: str = DEFAULT_HOST_API_URL
    host_token: str = field(default="", repr=False)
    verify_tls: bool = True
    ca_cert_path: Optional[Path] = None
    connection_timeout: float = DEFAULT_CONNECTION_TIMEOUT
    read_timeout: float = DEFAULT_READ_TIMEOUT
    poll_interval: float = DEFAULT_POLL_INTERVAL

    def __post_init__(self):
        if not isinstance(self.enabled, bool):
            raise SaarthiConfigError("SAARTHI_ENABLED must be true or false.")
        object.__setattr__(self, "base_url", normalize_base_url(self.base_url))
        if self.verify_tls is not True:
            raise SaarthiConfigError(
                "SAARTHI_VERIFY_TLS must be true; TLS verification cannot be disabled."
            )
        token = validate_token(self.host_token)
        if self.enabled and not token:
            raise SaarthiConfigError(
                "SAARTHI_HOST_TOKEN is required when Saarthi integration is enabled."
            )
        object.__setattr__(self, "host_token", token)
        object.__setattr__(
            self, "ca_cert_path", _normalize_ca_path(self.ca_cert_path)
        )
        object.__setattr__(
            self,
            "connection_timeout",
            _parse_timeout(self.connection_timeout, "SAARTHI_CONNECT_TIMEOUT"),
        )
        object.__setattr__(
            self,
            "read_timeout",
            _parse_timeout(self.read_timeout, "SAARTHI_READ_TIMEOUT"),
        )
        object.__setattr__(
            self, "poll_interval", clamp_poll_interval(self.poll_interval)
        )

    @property
    def host_api_url(self) -> str:
        return self.base_url

    @property
    def connect_timeout(self) -> float:
        return self.connection_timeout

    @property
    def timeout(self):
        return (self.connection_timeout, self.read_timeout)

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None):
        env = os.environ if environ is None else environ

        def get(name, default):
            return env[name] if name in env else default

        enabled = _parse_bool(
            get("SAARTHI_ENABLED", str(getattr(Settings, "SAARTHI_ENABLED", False))),
            "SAARTHI_ENABLED",
        )
        base_url = get(
            "SAARTHI_HOST_API_URL",
            getattr(Settings, "SAARTHI_HOST_API_URL", DEFAULT_HOST_API_URL),
        )
        verify_raw = get(
            "SAARTHI_VERIFY_TLS",
            "true" if getattr(Settings, "SAARTHI_VERIFY_TLS", True) else "false",
        )
        verify_tls = _parse_bool(verify_raw, "SAARTHI_VERIFY_TLS")
        if verify_tls is not True:
            raise SaarthiConfigError(
                "SAARTHI_VERIFY_TLS must be true; TLS verification cannot be disabled."
            )
        ca_cert_path = get(
            "SAARTHI_CA_CERT_PATH",
            getattr(Settings, "SAARTHI_CA_CERT_PATH", ""),
        )
        host_token = env.get("SAARTHI_HOST_TOKEN", "")
        connection_timeout = get(
            "SAARTHI_CONNECT_TIMEOUT",
            getattr(Settings, "SAARTHI_CONNECT_TIMEOUT", DEFAULT_CONNECTION_TIMEOUT),
        )
        read_timeout = get(
            "SAARTHI_READ_TIMEOUT",
            getattr(Settings, "SAARTHI_READ_TIMEOUT", DEFAULT_READ_TIMEOUT),
        )
        poll_interval = get(
            "SAARTHI_POLL_INTERVAL",
            getattr(Settings, "SAARTHI_POLL_INTERVAL", DEFAULT_POLL_INTERVAL),
        )

        return cls(
            enabled=enabled,
            base_url=base_url,
            host_token=host_token,
            verify_tls=verify_tls,
            ca_cert_path=ca_cert_path,
            connection_timeout=connection_timeout,
            read_timeout=read_timeout,
            poll_interval=poll_interval,
        )

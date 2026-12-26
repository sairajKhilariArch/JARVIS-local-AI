"""Strict configuration for the JARVIS-side WTJSE local bridge.

The bridge is opt-in. The bearer token is read only from the
``WTJSE_BRIDGE_TOKEN`` environment variable. It is never stored in
configuration files, preferences, logs or exception messages.
"""

import os
from dataclasses import dataclass, field
from typing import Mapping, Optional

from config.settings import Settings


LOOPBACK_HOST = "127.0.0.1"
# 8765 is used by the Maya engine service and Saarthi Studio's desktop UI,
# and 8766 by the Saarthi Host API. Keep the bridge on its own free port.
DEFAULT_BRIDGE_PORT = 8767
MIN_PORT = 0
MAX_PORT = 65535
MAX_TOKEN_CHARS = 4096


class BridgeConfigError(ValueError):
    """Malformed or unsafe bridge configuration. Never contains the token."""


def _parse_bool(raw, name):
    if isinstance(raw, bool):
        return raw
    if not isinstance(raw, str):
        raise BridgeConfigError(f"{name} must be true or false.")
    value = raw.strip().lower()
    if value == "true":
        return True
    if value == "false":
        return False
    raise BridgeConfigError(f"{name} must be true or false.")


def _parse_port(raw):
    if isinstance(raw, bool):
        raise BridgeConfigError("WTJSE_BRIDGE_PORT must be a port number.")
    if isinstance(raw, int):
        port = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        port = int(raw.strip())
    else:
        raise BridgeConfigError("WTJSE_BRIDGE_PORT must be a port number.")
    if not (MIN_PORT <= port <= MAX_PORT):
        raise BridgeConfigError(
            f"WTJSE_BRIDGE_PORT must be between {MIN_PORT} and {MAX_PORT}."
        )
    return port


def validate_token(token) -> str:
    """Validate a bridge token without ever echoing the value."""

    if token is None:
        return ""
    if not isinstance(token, str):
        raise BridgeConfigError("WTJSE_BRIDGE_TOKEN must be text.")
    if token == "":
        return ""
    if len(token) > MAX_TOKEN_CHARS:
        raise BridgeConfigError("WTJSE_BRIDGE_TOKEN is too long.")
    if any(not (0x21 <= ord(char) <= 0x7E) for char in token):
        raise BridgeConfigError(
            "WTJSE_BRIDGE_TOKEN must use printable ASCII characters without spaces."
        )
    return token


@dataclass(frozen=True)
class BridgeConfig:
    """Validated bridge settings. The token is hidden from repr and str."""

    enabled: bool = False
    port: int = DEFAULT_BRIDGE_PORT
    token: str = field(default="", repr=False)

    def __post_init__(self):
        if not isinstance(self.enabled, bool):
            raise BridgeConfigError("WTJSE_BRIDGE_ENABLED must be true or false.")
        object.__setattr__(self, "port", _parse_port(self.port))
        checked_token = validate_token(self.token)
        if self.enabled and not checked_token:
            raise BridgeConfigError(
                "WTJSE_BRIDGE_TOKEN is required when the WTJSE bridge is enabled."
            )
        object.__setattr__(self, "token", checked_token)

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None):
        env = os.environ if environ is None else environ

        def get(name, default):
            return env[name] if name in env else default

        enabled = _parse_bool(
            get(
                "WTJSE_BRIDGE_ENABLED",
                str(getattr(Settings, "WTJSE_BRIDGE_ENABLED", False)),
            ),
            "WTJSE_BRIDGE_ENABLED",
        )
        port = _parse_port(
            get(
                "WTJSE_BRIDGE_PORT",
                getattr(Settings, "WTJSE_BRIDGE_PORT", DEFAULT_BRIDGE_PORT),
            )
        )
        token = env.get("WTJSE_BRIDGE_TOKEN", "")
        return cls(enabled=enabled, port=port, token=token)

"""Local HTTP bridge for the WTJSE browser extension.

The bridge is disabled by default. When enabled with ``WTJSE_BRIDGE_ENABLED``
and ``WTJSE_BRIDGE_TOKEN``, JARVIS listens only on ``127.0.0.1`` and serves
the proposed WTJSE -> JARVIS contract v1 documented in the WT repository:

    GET  /api/wt/v1/health
    POST /api/wt/v1/chat
    POST /api/wt/v1/research
    POST /api/wt/v1/saarthi-handoff

All network calls from WTJSE stay between the extension and local JARVIS.
JARVIS keeps ownership of the model provider, Saarthi credentials, projects,
confirmation and Saarthi calls. The bridge never submits a Saarthi task.
"""

from app.wt_bridge.config import (
    BridgeConfig,
    BridgeConfigError,
    DEFAULT_BRIDGE_PORT,
    LOOPBACK_HOST,
)
from app.wt_bridge.handoff import BridgeHandoffCoordinator
from app.wt_bridge.server import BridgeServer, BridgeServerError
from app.wt_bridge.service import BridgeError, BridgeService

__all__ = [
    "BridgeConfig",
    "BridgeConfigError",
    "BridgeError",
    "BridgeHandoffCoordinator",
    "BridgeServer",
    "BridgeServerError",
    "BridgeService",
    "DEFAULT_BRIDGE_PORT",
    "LOOPBACK_HOST",
]

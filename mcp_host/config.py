"""MCP server configuration.

Servers are local programs. Only a command, arguments and environment are
accepted. There is no shell. The default file is config/mcp_servers.json.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "mcp_servers.json"


def _text(value, limit=2000):
    text = str(value or "").strip()
    return text[:limit]


@dataclass(frozen=True)
class McpServerConfig:
    """One local MCP server."""

    name: str
    command: str
    args: tuple = field(default_factory=tuple)
    env: dict = field(default_factory=dict)
    cwd: str = ""
    enabled: bool = True
    startup_timeout: float = 60.0
    call_timeout: float = 120.0

    def __post_init__(self):
        if not self.name or not self.command:
            raise ValueError("An MCP server needs a name and a command.")

        object.__setattr__(self, "args", tuple(str(item) for item in self.args))
        object.__setattr__(
            self,
            "env",
            {str(key): str(value) for key, value in dict(self.env).items()},
        )

    def as_dict(self):
        return {
            "name": self.name,
            "command": self.command,
            "args": list(self.args),
            "env": dict(self.env),
            "cwd": self.cwd,
            "enabled": self.enabled,
        }


def _server_from_dict(item, defaults):
    if not isinstance(item, dict):
        raise ValueError("Each MCP server must be a JSON object.")

    name = _text(item.get("name"), 40).lower()
    command = _text(item.get("command"), 260)

    if not name or not command:
        raise ValueError("Each MCP server needs a name and a command.")

    args = item.get("args") or []

    if not isinstance(args, (list, tuple)):
        raise ValueError(f"The args for '{name}' must be a list.")

    env = item.get("env") or {}

    if not isinstance(env, dict):
        raise ValueError(f"The env for '{name}' must be an object.")

    return McpServerConfig(
        name=name,
        command=command,
        args=args,
        env=env,
        cwd=_text(item.get("cwd"), 260),
        enabled=bool(item.get("enabled", True)),
        startup_timeout=float(
            item.get("startup_timeout", defaults["startup_timeout"])
        ),
        call_timeout=float(item.get("call_timeout", defaults["call_timeout"])),
    )


def load_mcp_servers(
    path=None,
    raw=None,
    startup_timeout=60.0,
    call_timeout=120.0,
):
    """Server configurations from JSON, an environment value, or a file.

    The environment variable JARVIS_MCP_SERVERS holds a JSON object with a
    "servers" list, or a list of servers. It wins over the file.
    """

    defaults = {
        "startup_timeout": float(startup_timeout),
        "call_timeout": float(call_timeout),
    }

    source = raw if raw is not None else os.environ.get("JARVIS_MCP_SERVERS", "")

    if source:
        data = json.loads(source) if isinstance(source, str) else source
    else:
        config_path = Path(path) if path is not None else DEFAULT_CONFIG

        if not config_path.exists():
            return ()

        data = json.loads(config_path.read_text(encoding="utf-8"))

    items = data.get("servers") if isinstance(data, dict) else data

    if not isinstance(items, list):
        raise ValueError("The MCP configuration needs a servers list.")

    servers = []

    for item in items:
        server = _server_from_dict(item, defaults)

        if server.enabled:
            servers.append(server)

    return tuple(servers)

"""Turn MCP tools into normal JARVIS registry tools."""

import re

from tools.errors import ToolFailed
from tools.registry import Tool, ToolRegistry


NAME_LIMIT = 40


def _slug(text):
    value = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return value or "tool"


def _tool_name(server, tool, used):
    base = f"mcp_{_slug(server)}_{_slug(tool)}"

    if len(base) > NAME_LIMIT:
        base = base[:NAME_LIMIT].rstrip("_")

    if base not in used:
        return base

    number = 2

    while True:
        suffix = f"_{number}"
        candidate = base[: NAME_LIMIT - len(suffix)].rstrip("_") + suffix

        if candidate not in used:
            return candidate

        number += 1


def _confirm_check(spec):
    """Only a risky mode of a broad MCP tool needs confirmation."""

    name = spec.name.lower()

    if name == "filesystem":
        return lambda arguments: str(
            arguments.get("mode", "")
        ).lower() in {"write", "delete", "move", "copy"}

    if name == "app":
        return lambda arguments: str(
            arguments.get("mode", "")
        ).lower() == "launch_executable"

    return None


def build_mcp_registry(registry, host, confirm_all=None):
    """Add every MCP tool to the registry. Returns the registry."""

    registry = registry if registry is not None else ToolRegistry()
    used = set(registry.names())
    confirm_all = bool(confirm_all) if confirm_all is not None else True

    for spec in getattr(host, "tools", ()):
        name = _tool_name(spec.server, spec.name, used)
        used.add(name)

        def handler(_server=spec.server, _tool=spec.name, **arguments):
            try:
                return host.call(_server, _tool, arguments)
            except Exception as error:  # noqa: BLE001 - executor reports it safely
                raise ToolFailed(str(error)) from None

        registry.register(Tool(
            name=name,
            description=(
                f"{spec.description or 'MCP tool'} "
                f"(MCP server: {spec.server}; tool: {spec.name})."
            )[:1200],
            handler=handler,
            parameters=(),
            input_schema=spec.input_schema or {
                "type": "object",
                "properties": {},
                "additionalProperties": True,
            },
            permissions=("read_only",) if spec.read_only else ("computer",),
            destructive=(
                (not spec.read_only)
                if confirm_all
                else (spec.destructive or spec.name.lower() == "app")
            ),
            confirm_if=_confirm_check(spec),
            confirm_message=(
                f"The MCP tool '{spec.name}' may change something. "
                "Say confirm to run it."
            ),
            category="mcp",
        ))

    return registry

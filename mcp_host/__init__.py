"""MCP host for JARVIS.

MCP (Model Context Protocol) servers provide the hands. This package starts
local stdio servers, lists their tools, and turns each tool into a normal
checked JARVIS tool.
"""

from mcp_host.config import McpServerConfig, load_mcp_servers
from mcp_host.host import McpHost, McpToolSpec
from mcp_host.toolset import build_mcp_registry

__all__ = (
    "McpHost",
    "McpServerConfig",
    "McpToolSpec",
    "build_mcp_registry",
    "load_mcp_servers",
)

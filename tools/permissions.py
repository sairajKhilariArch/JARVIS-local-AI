"""
Permission checks for tools.

A tool may say which scopes it needs, such as "read_only" or "computer".
The policy says which scopes this JARVIS session grants, and which tool
names are blocked. A tool with no scope needs no grant, but a blocked name
is always refused.
"""

from dataclasses import dataclass

from tools.errors import PermissionDenied
from tools.registry import Tool


@dataclass(frozen=True)
class PermissionPolicy:
    """The scopes and tool names this session allows."""

    granted: frozenset = frozenset()
    blocked_tools: frozenset = frozenset()

    def allows(self, tool: Tool):
        try:
            self.check(tool)
        except PermissionDenied:
            return False

        return True

    def check(self, tool: Tool):
        """None when the tool may run, or PermissionDenied."""

        if not isinstance(tool, Tool):
            raise PermissionDenied("That is not a registered tool.")

        if tool.name in self.blocked_tools:
            raise PermissionDenied(
                f"The tool '{tool.name}' is turned off in the settings."
            )

        missing = sorted(
            scope for scope in tool.permissions if scope not in self.granted
        )

        if missing:
            raise PermissionDenied(
                f"The tool '{tool.name}' needs the "
                f"{', '.join(missing)} permission, which is not granted."
            )

        return None

"""
Errors for the unified tool system.

A tool error has a short code, a message that is safe to speak, and an
optional detail that goes to the audit log only. A traceback or a secret is
never part of the message.
"""


class ToolSystemError(Exception):
    """Base error for the tool system."""

    code = "tool_error"


class UnknownTool(ToolSystemError):
    """The requested tool is not registered."""

    code = "unknown_tool"


class DuplicateTool(ToolSystemError):
    """A tool with the same name is already registered."""

    code = "duplicate_tool"


class InvalidToolDefinition(ToolSystemError):
    """A tool is not well formed, so it is refused at registration."""

    code = "invalid_tool"


class InvalidArguments(ToolSystemError):
    """The tool exists, but its arguments do not match the schema."""

    code = "invalid_arguments"


class PermissionDenied(ToolSystemError):
    """The tool exists, but the current permission policy denies it."""

    code = "permission_denied"


class ToolFailed(ToolSystemError):
    """The tool started and did not finish."""

    code = "failed"

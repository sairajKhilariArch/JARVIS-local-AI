"""
The tool executor.

One door for every tool call. It checks the name, the arguments and the
permissions, asks for a confirmation when a tool is destructive, runs the
registered function, and returns one structured result. Nothing else can
run: there is no eval, no shell and no code from the model.

Every call and every error also goes to the audit log.
"""

import time
from dataclasses import dataclass, field

from config.settings import Settings
from tools.audit import ToolAuditLog
from tools.errors import (
    InvalidArguments,
    PermissionDenied,
    ToolFailed,
    ToolSystemError,
    UnknownTool,
)
from tools.permissions import PermissionPolicy
from tools.registry import ToolRegistry


OK = "ok"
ERROR = "error"
CONFIRMATION = "confirmation_required"


@dataclass(frozen=True)
class ToolResult:
    """The structured answer of one tool call."""

    tool: str
    status: str
    code: str = ""
    message: str = ""
    data: dict = field(default_factory=dict)

    @property
    def ok(self):
        return self.status == OK

    @property
    def needs_confirmation(self):
        return self.status == CONFIRMATION

    def as_dict(self):
        return {
            "tool": self.tool,
            "status": self.status,
            "code": self.code,
            "message": self.message,
            "data": dict(self.data),
        }

    def execution(self, turn_id="", capability="", operation=""):
        """The lifecycle ExecutionResult for this tool call."""

        from tools.lifecycle import result_from_tool_result

        return result_from_tool_result(
            self,
            turn_id=turn_id,
            capability=capability,
            operation=operation,
        )


GENERIC_FAILURE = "The tool '{name}' could not finish."
DEFAULT_CONFIRM = "The tool '{name}' may change something. Say confirm to run it."


def _normalize_result(name, result):
    """A handler result as (message, data)."""

    if isinstance(result, dict):
        data = result.get("data")

        if isinstance(data, dict):
            message = str(result.get("message") or "Done.")
        else:
            data = result
            message = str(result.get("message") or "Done.")

        return message, data

    if isinstance(result, str):
        return result, {}

    if result is None:
        return "Done.", {}

    return str(result), {}


class ToolExecutor:
    """Checks and runs registered tools only."""

    def __init__(
        self,
        registry,
        policy=None,
        audit=None,
        confirm_destructive=None,
    ):

        if not isinstance(registry, ToolRegistry):
            raise ToolSystemError("The executor needs a ToolRegistry.")

        self.registry = registry
        self.policy = (
            policy if policy is not None else PermissionPolicy()
        )
        self.audit = audit if audit is not None else ToolAuditLog()
        self.confirm_destructive = (
            confirm_destructive
            if confirm_destructive is not None
            else Settings.TOOL_CONFIRM_DESTRUCTIVE
        )

    # ------------------------------------------------------------------

    def execute(self, name, arguments=None, confirmed=False):
        """Run one tool call and return a ToolResult. Never raises."""

        tool_name = str(name or "").strip()
        start = time.perf_counter()

        try:
            tool = self.registry.get(tool_name)
        except UnknownTool as error:
            return self._error(tool_name, error, arguments, start)

        try:
            checked = tool.validate_arguments(arguments)
        except InvalidArguments as error:
            return self._error(tool_name, error, arguments, start)

        try:
            self.policy.check(tool)
        except PermissionDenied as error:
            return self._error(tool_name, error, arguments, start)

        if self._needs_confirmation(tool, checked, confirmed):
            message = tool.confirm_message or DEFAULT_CONFIRM.format(
                name=tool.name
            )

            self.audit.record(
                tool.name,
                CONFIRMATION,
                code=CONFIRMATION,
                arguments=checked,
                message=message,
                duration=time.perf_counter() - start,
            )

            return ToolResult(
                tool=tool.name,
                status=CONFIRMATION,
                code=CONFIRMATION,
                message=message,
                data={},
            )

        try:
            raw = tool.handler(**checked)
        except ToolSystemError as error:
            return self._error(tool_name, error, checked, start)
        except Exception as error:
            failed = ToolFailed(GENERIC_FAILURE.format(name=tool.name))

            self.audit.record(
                tool.name,
                ERROR,
                code=failed.code,
                arguments=checked,
                message=f"{failed} ({type(error).__name__})",
                duration=time.perf_counter() - start,
            )

            return ToolResult(
                tool=tool.name,
                status=ERROR,
                code=failed.code,
                message=str(failed),
                data={},
            )

        message, data = _normalize_result(tool.name, raw)

        self.audit.record(
            tool.name,
            OK,
            code="",
            arguments=checked,
            message=message,
            duration=time.perf_counter() - start,
        )

        return ToolResult(
            tool=tool.name,
            status=OK,
            code="",
            message=message,
            data=data,
        )

    # ------------------------------------------------------------------

    def _needs_confirmation(self, tool, arguments, confirmed):
        """True when this call must wait for the word 'confirm'.

        A destructive tool can check the arguments too: a safe shortcut
        needs no confirmation, a risky one does.
        """

        if confirmed or not self.confirm_destructive or not tool.destructive:
            return False

        if tool.confirm_if is None:
            return True

        try:
            return bool(tool.confirm_if(arguments))
        except Exception:
            # When the check cannot answer, the safe choice is to ask.
            return True

    # ------------------------------------------------------------------

    def _error(self, name, error, arguments, start):
        message = str(error)

        self.audit.record(
            name,
            ERROR,
            code=getattr(error, "code", ERROR),
            arguments=arguments,
            message=message,
            duration=time.perf_counter() - start,
        )

        return ToolResult(
            tool=name,
            status=ERROR,
            code=getattr(error, "code", ERROR),
            message=message,
            data={},
        )

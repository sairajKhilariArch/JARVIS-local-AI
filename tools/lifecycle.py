"""One user turn, one execution lifecycle, one final response.

A TurnTracker follows one user turn through the lifecycle:

    received -> classifying -> awaiting_permission -> executing
    -> succeeded / failed / cancelled / timed_out -> responded

Progress events (activity lines, stream chunks) are not terminal states.
A turn accepts one terminal result and one final reply. A duplicate
callback or a second handler therefore cannot answer the same turn twice.
"""

import threading
import time
import uuid
from dataclasses import dataclass, field

RECEIVED = "received"
CLASSIFYING = "classifying"
AWAITING_PERMISSION = "awaiting_permission"
EXECUTING = "executing"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"
TIMED_OUT = "timed_out"
RESPONDED = "responded"

TERMINAL_STATUSES = frozenset((SUCCEEDED, FAILED, CANCELLED, TIMED_OUT))

# A repeated voice callback for the same recording or words is ignored
# inside this window.
DUPLICATE_WINDOW_SECONDS = 10.0


def new_turn_id(prefix="turn"):
    """A short unique id for one user turn."""

    return f"{prefix}-{uuid.uuid4().hex[:12]}"


@dataclass(frozen=True)
class ExecutionResult:
    """The structured, user-safe result of one capability execution."""

    turn_id: str = ""
    capability: str = ""
    operation: str = ""
    status: str = SUCCEEDED
    message: str = ""
    data: dict = field(default_factory=dict)
    error_category: str = ""
    retryable: bool = False
    cleanup_status: str = ""

    @property
    def ok(self):
        return self.status == SUCCEEDED

    @property
    def terminal(self):
        return self.status in TERMINAL_STATUSES

    def to_dict(self, include_data=False):
        result = {
            "turn_id": self.turn_id,
            "capability": self.capability,
            "operation": self.operation,
            "status": self.status,
            "message": self.message,
            "error_category": self.error_category,
            "retryable": bool(self.retryable),
            "cleanup_status": self.cleanup_status,
        }
        if include_data:
            result["data"] = dict(self.data or {})
        return result


def result_from_tool_result(
    tool_result,
    turn_id="",
    capability="",
    operation="",
):
    """Map the existing ToolResult into the lifecycle result shape."""

    status_name = getattr(tool_result, "status", "")
    code = str(getattr(tool_result, "code", "") or "")
    data = dict(getattr(tool_result, "data", {}) or {})

    if status_name == "ok":
        status = SUCCEEDED
    elif status_name == "confirmation_required":
        status = AWAITING_PERMISSION
    else:
        status = FAILED

    cleanup = str(data.get("cleanup") or "")
    retryable = status == FAILED and code in ("", "failed", "timeout")

    return ExecutionResult(
        turn_id=str(turn_id or ""),
        capability=str(capability or getattr(tool_result, "tool", "") or ""),
        operation=str(operation or getattr(tool_result, "tool", "") or ""),
        status=status,
        message=str(getattr(tool_result, "message", "") or ""),
        data=data,
        error_category=code if status == FAILED else "",
        retryable=retryable,
        cleanup_status=cleanup,
    )


class TurnTracker:
    """Tracks one user turn and guards its single terminal result."""

    def __init__(self, turn_id=None, message="", clock=None):
        self.turn_id = str(turn_id or new_turn_id())
        self.message = str(message or "")[:200]
        self._clock = clock if clock is not None else time.monotonic
        self._lock = threading.RLock()
        self._state = RECEIVED
        self._terminal = None
        self._responded = False
        self._history = [(RECEIVED, self._clock())]
        self.execution = None

    @property
    def state(self):
        with self._lock:
            return self._state

    @property
    def is_terminal(self):
        with self._lock:
            return self._terminal is not None

    @property
    def responded(self):
        with self._lock:
            return self._responded

    @property
    def history(self):
        with self._lock:
            return [name for name, _at in self._history]

    def transition(self, state):
        """Move to a progress state. False after a terminal result."""

        with self._lock:
            if self._terminal is not None or self._responded:
                return False
            if state not in (
                RECEIVED,
                CLASSIFYING,
                AWAITING_PERMISSION,
                EXECUTING,
            ):
                raise ValueError(f"Unknown progress state: {state}")
            self._state = state
            self._history.append((state, self._clock()))
            return True

    def finish(
        self,
        status,
        message="",
        capability="",
        operation="",
        data=None,
        error_category="",
        retryable=False,
        cleanup_status="",
    ):
        """Store the one terminal result. Returns None on a duplicate."""

        if status not in TERMINAL_STATUSES:
            raise ValueError(f"Unknown terminal status: {status}")

        with self._lock:
            if self._terminal is not None or self._responded:
                return None
            self._terminal = status
            self._state = status
            self.execution = ExecutionResult(
                turn_id=self.turn_id,
                capability=str(capability or ""),
                operation=str(operation or ""),
                status=status,
                message=str(message or "")[:500],
                data=dict(data or {}),
                error_category=str(error_category or ""),
                retryable=bool(retryable),
                cleanup_status=str(cleanup_status or ""),
            )
            self._history.append((status, self._clock()))
            return self.execution

    def mark_responded(self):
        """Allow one final reply. False when a reply was already sent."""

        with self._lock:
            if self._responded:
                return False
            if self._terminal is None:
                self.finish(SUCCEEDED)
            self._responded = True
            self._state = RESPONDED
            self._history.append((RESPONDED, self._clock()))
            return True

    def snapshot(self):
        with self._lock:
            return {
                "turn_id": self.turn_id,
                "state": self._state,
                "terminal": self._terminal,
                "responded": self._responded,
                "history": [name for name, _at in self._history],
                "execution": (
                    self.execution.to_dict() if self.execution else None
                ),
            }


class DuplicateGuard:
    """Ignore the same key twice inside a short time window."""

    def __init__(self, seconds=DUPLICATE_WINDOW_SECONDS, clock=None):
        self.seconds = float(seconds)
        self._clock = clock if clock is not None else time.monotonic
        self._seen = {}

    def accept(self, key):
        """True for a fresh key. False for a repeated key in the window."""

        key = str(key or "").strip()
        if not key:
            return True
        now = self._clock()
        self._seen = {
            name: seen_at
            for name, seen_at in self._seen.items()
            if now - seen_at < self.seconds
        }
        if key in self._seen:
            return False
        self._seen[key] = now
        return True

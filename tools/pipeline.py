"""
The tool pipeline.

One shared path for typed and spoken messages:

1. The message arrives.
2. The model may ask for one registered tool.
3. The executor checks the name, the arguments and the permissions.
4. The tool runs, or a confirmation is asked first.
5. The result goes back to the model.
6. The model answers in natural language.

A message can cause at most `TOOL_MAX_STEPS` tool calls, so a model can
never loop for ever. When the registry is empty, the pipeline does nothing
and the normal assistant answer runs as before.
"""

import json
import time

from computer_control.file_commands import AFFIRMATIVE, NEGATIVE
from config.settings import Settings
from tools.audit import ToolAuditLog
from tools.executor import ToolExecutor
from tools.permissions import PermissionPolicy
from tools.registry import ToolRegistry
from tools.selection import ToolSelector


CANCELLED = "Okay, I cancelled that."

LIMIT_REPLY = (
    "I stopped after {steps} tool calls, because that is my limit for one "
    "request. The last result was: {message}"
)

# A model reply with these phrases contradicts a successful screen tool.
DENIAL_PHRASES = (
    "did not capture",
    "didn't capture",
    "no capture",
    "was not captured",
    "wasn't captured",
    "no screenshot",
    "did not take a screenshot",
    "didn't take a screenshot",
    "could not capture",
    "cannot see your screen",
    "can't see your screen",
    "cannot see the screen",
    "can't see the screen",
    "unable to see your screen",
)


def grounded_screen_answer(result):
    """A deterministic reply for a successful screen tool, or None.

    The reply comes from the real tool result. It never says that the
    capture was skipped, and it keeps capture, OCR and vision separate.
    """

    if not result.ok:
        return None

    data = result.data or {}

    if result.tool == "extract_screen_text":
        header = (
            "Screen capture and OCR succeeded. I read "
            f"{data.get('characters', 0)} characters of visible text. "
        )

        if data.get("cleanup") == "failed":
            header += "I could not delete the picture file in the temp folder. "
        else:
            header += "The picture was deleted. "

        header += "No vision model analysed the picture."

        text = str(data.get("text") or "").strip()

        if not text:
            return header

        limit = int(getattr(Settings, "CONTROL_SCREEN_SPOKEN_CHARS", 900))

        if len(text) > limit:
            text = text[:limit].rstrip() + "..."

        return header + "\n\nScreen text (OCR):\n" + text

    if result.tool in (
        "describe_screen", "capture_screen_region", "capture_screen",
        "capture_active_window", "get_screen_information",
        "list_screen_windows", "extract_text_from_image",
    ):
        return result.message

    return None


def contradicts_screen_result(answer):
    """True when a model reply denies a screen action that already ran."""

    lowered = str(answer or "").lower()

    return any(phrase in lowered for phrase in DENIAL_PHRASES)

ANSWER_SYSTEM = (
    "You are JARVIS, a helpful assistant on the user's Windows computer. "
    "The tool calls below already ran. Tell the user what happened in one "
    "or two short sentences, in the language of the request. Use only the "
    "tool results. Do not say that you cannot do it. Never write code or "
    "shell commands."
)


class ToolPipeline:
    """Asks for tools and runs them through the executor."""

    def __init__(
        self,
        llm,
        registry=None,
        executor=None,
        selector=None,
        audit=None,
        policy=None,
        max_steps=None,
        enabled=None,
        gate=None,
    ):

        self.llm = llm
        self.registry = (
            registry if registry is not None else ToolRegistry()
        )
        self.audit = audit if audit is not None else ToolAuditLog()
        self.policy = (
            policy
            if policy is not None
            else PermissionPolicy(
                granted=frozenset(Settings.TOOL_PERMISSIONS),
                blocked_tools=frozenset(Settings.TOOL_BLOCKED_TOOLS),
            )
        )
        self.executor = (
            executor
            if executor is not None
            else ToolExecutor(self.registry, self.policy, self.audit)
        )
        self.selector = (
            selector if selector is not None else ToolSelector(llm)
        )
        self.max_steps = (
            int(max_steps)
            if max_steps is not None
            else int(Settings.TOOL_MAX_STEPS)
        )
        self.enabled = (
            bool(Settings.TOOL_SYSTEM_ENABLED)
            if enabled is None
            else bool(enabled)
        )

        # Optional cheap check before the model is asked. It saves a model
        # call for a message that cannot need one of the current tools.
        self.gate = gate

        # A destructive call that waits for "confirm".
        self.pending = None
        # The last structured execution result for this pipeline.
        self.last_execution = None
        self.current_turn_id = ""

    # ------------------------------------------------------------------

    def _pending_expired(self):
        pending = self.pending

        if pending is None:
            return False

        timeout = float(
            getattr(Settings, "TOOL_PENDING_TIMEOUT_SECONDS", 120) or 0
        )

        if timeout <= 0:
            return False

        started = float(pending.get("at") or 0.0)

        if started <= 0:
            # A pending record without a time stamp is treated as fresh.
            return False

        return (time.monotonic() - started) > timeout

    def _cancelled_execution(self, pending):
        """A cancelled execution record for a dropped confirmation."""

        from tools.lifecycle import CANCELLED as CANCELLED_STATUS, ExecutionResult

        request = pending.get("request") if isinstance(pending, dict) else None
        name = str(getattr(request, "name", "") or "")
        return ExecutionResult(
            turn_id=str(pending.get("turn_id") or ""),
            capability=name,
            operation=name,
            status=CANCELLED_STATUS,
            message=CANCELLED,
            error_category="cancelled",
        )

    def handle(self, message, history=None, turn_id=""):
        """A reply, or None when no tool is used for this message."""

        turn_id = str(
            turn_id or getattr(self, "current_turn_id", "") or ""
        )
        self.last_execution = None

        if not self.enabled or len(self.registry) == 0:
            return None

        text = " ".join(str(message or "").split())

        if not text:
            return None

        if self.pending is not None:
            if self._pending_expired():
                # An old confirmation must not authorize a new request.
                self.last_execution = self._cancelled_execution(self.pending)
                self.pending = None
            else:
                return self._confirmation(text)

        if self.gate is not None and not self.gate(text):
            return None

        request = self.selector.choose(text, self.registry, history)

        if request is None:
            return None

        return self._run(text, history, request, turn_id=turn_id)

    # ------------------------------------------------------------------

    @staticmethod
    def _call_key(request):
        return request.name + "|" + json.dumps(
            request.arguments, sort_keys=True, ensure_ascii=False
        )

    def _run(self, message, history, request, turn_id=""):

        results = []
        seen = set()

        for _step in range(self.max_steps):

            key = self._call_key(request)

            if key in seen:
                # The model asked for the same call again. Stop here and
                # answer from the real results instead of repeating it.
                return self._answer(message, history, results)

            seen.add(key)

            result = self.executor.execute(
                request.name, request.arguments
            )
            results.append(result)
            self.last_execution = result.execution(
                turn_id=turn_id,
                capability=request.name,
                operation=request.name,
            )

            if result.needs_confirmation:
                self.pending = {
                    "request": request,
                    "message": message,
                    "history": history,
                    "turn_id": turn_id,
                    "at": time.monotonic(),
                }

                return result.message

            if not result.ok:
                return result.message

            grounded = grounded_screen_answer(result)

            if grounded is not None:
                return grounded

            request = self.selector.choose(
                message, self.registry, history, tool_results=results
            )

            if request is None:
                return self._answer(message, history, results)

        last = results[-1].message if results else ""

        return LIMIT_REPLY.format(steps=self.max_steps, message=last)

    def _confirmation(self, message):
        pending = self.pending
        self.pending = None

        normalized = " ".join(
            "".join(
                character if character.isalnum() else " "
                for character in message.lower()
            ).split()
        )

        if normalized in AFFIRMATIVE:
            request = pending["request"]
            result = self.executor.execute(
                request.name, request.arguments, confirmed=True
            )
            self.last_execution = result.execution(
                turn_id=pending.get("turn_id", ""),
                capability=request.name,
                operation=request.name,
            )

            if not result.ok:
                return result.message

            grounded = grounded_screen_answer(result)

            if grounded is not None:
                return grounded

            return self._answer(pending["message"], pending["history"], [result])

        if normalized in NEGATIVE:
            self.last_execution = self._cancelled_execution(pending)
            return CANCELLED

        # Anything else cancels the waiting action, so a later "yes" cannot
        # run an old action by accident.
        self.last_execution = self._cancelled_execution(pending)
        return None

    # ------------------------------------------------------------------

    def _answer(self, message, history, results):

        if not results:
            return None

        lines = []

        for result in results:
            line = f"- {result.tool}: {result.status}: {result.message}"
            data = result.data or {}

            if data:
                text = json.dumps(data, ensure_ascii=False)

                if len(text) > Settings.TOOL_RESULT_MAX_CHARS:
                    text = (
                        text[: Settings.TOOL_RESULT_MAX_CHARS].rstrip()
                        + "..."
                    )

                line += f"\n  data: {text}"

            lines.append(line)

        messages = [{"role": "system", "content": ANSWER_SYSTEM}]

        for item in list(history or [])[-6:]:
            if not isinstance(item, dict):
                continue

            role = item.get("role")
            content = item.get("content")

            if role in {"user", "assistant"} and isinstance(content, str):
                messages.append({"role": role, "content": content[:2000]})

        messages.append({
            "role": "user",
            "content": (
                f"Request: {message}\n\nTool results:\n"
                + "\n".join(lines)
            ),
        })

        try:
            answer = self.llm.generate(messages, temperature=0.3)
        except Exception:
            # The action happened, so the tool message is still the truth.
            return results[-1].message

        answer = str(answer or "").strip()

        if contradicts_screen_result(answer):
            for result in reversed(results):
                grounded = grounded_screen_answer(result)

                if grounded is not None:
                    return grounded

        return answer or results[-1].message

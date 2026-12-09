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

    # ------------------------------------------------------------------

    def handle(self, message, history=None):
        """A reply, or None when no tool is used for this message."""

        if not self.enabled or len(self.registry) == 0:
            return None

        text = " ".join(str(message or "").split())

        if not text:
            return None

        if self.pending is not None:
            return self._confirmation(text)

        if self.gate is not None and not self.gate(text):
            return None

        request = self.selector.choose(text, self.registry, history)

        if request is None:
            return None

        return self._run(text, history, request)

    # ------------------------------------------------------------------

    @staticmethod
    def _call_key(request):
        return request.name + "|" + json.dumps(
            request.arguments, sort_keys=True, ensure_ascii=False
        )

    def _run(self, message, history, request):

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

            if result.needs_confirmation:
                self.pending = {
                    "request": request,
                    "message": message,
                    "history": history,
                }

                return result.message

            if not result.ok:
                return result.message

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

            if not result.ok:
                return result.message

            return self._answer(pending["message"], pending["history"], [result])

        if normalized in NEGATIVE:
            return CANCELLED

        # Anything else cancels the waiting action, so a later "yes" cannot
        # run an old action by accident.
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

        return answer or results[-1].message

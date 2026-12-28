"""
Tool selection with the local LM Studio model.

Two ways to ask for a tool:

1. Native function calling. The model gets the OpenAI tool list and answers
   with `tool_calls`. The Granite model in this project supports it.
2. Strict JSON. The model gets the same schema as text and must answer with
   `{"tool": "name", "arguments": {...}}` and nothing else.

The model only ever asks. The executor validates and runs. A malformed
answer is refused; it never becomes a call.
"""

import json
import re

from config.settings import Settings
from tools.registry import Tool


NATIVE = "native"
JSON = "json"
AUTO = "auto"
MODES = (AUTO, NATIVE, JSON)


class ToolSelectionError(Exception):
    """The model answer cannot be used as a tool request."""


class ToolRequest:
    """One tool request from the model, before any validation."""

    def __init__(self, name, arguments=None, source=JSON):

        self.name = str(name or "").strip()
        self.arguments = arguments if isinstance(arguments, dict) else {}
        self.source = source

    def __repr__(self):  # pragma: no cover - debugging only
        return f"ToolRequest({self.name!r}, {self.arguments!r}, {self.source!r})"


def clean_json(text):
    """The JSON object inside a model answer, or None."""

    value = str(text or "").strip()

    if value.startswith("```"):
        value = re.sub(r"^```[a-zA-Z]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value)

    start = value.find("{")
    end = value.rfind("}")

    if start == -1 or end == -1 or end < start:
        return None

    try:
        data = json.loads(value[start:end + 1])
    except (ValueError, TypeError):
        return None

    return data if isinstance(data, dict) else None


def request_from_data(data, source=JSON):
    """A ToolRequest from parsed JSON, or None when it is malformed."""

    if not isinstance(data, dict):
        return None

    if "tool" not in data:
        return None

    name = data.get("tool")

    if name is None:
        return None

    if not isinstance(name, str) or not name.strip():
        return None

    arguments = data.get("arguments")

    if arguments is None:
        arguments = {}

    if not isinstance(arguments, dict):
        return None

    return ToolRequest(name=name, arguments=arguments, source=source)


def request_from_tool_calls(tool_calls):
    """A ToolRequest from an OpenAI tool_calls list, or None."""

    if not isinstance(tool_calls, (list, tuple)) or not tool_calls:
        return None

    first = tool_calls[0]

    if not isinstance(first, dict):
        return None

    function = first.get("function")

    if not isinstance(function, dict):
        return None

    name = function.get("name")

    if not isinstance(name, str) or not name.strip():
        return None

    arguments = function.get("arguments")

    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return None

    if arguments is None:
        arguments = {}

    if not isinstance(arguments, dict):
        return None

    return ToolRequest(name=name, arguments=arguments, source=NATIVE)


class ToolSelector:
    """Asks the model which tool, if any, fits the message."""

    def __init__(self, llm, mode=None, history_messages=None):

        self.llm = llm
        self.mode = str(
            mode if mode is not None else Settings.TOOL_CALLING_MODE
        ).lower()

        if self.mode not in MODES:
            self.mode = AUTO

        self.history_messages = (
            int(history_messages)
            if history_messages is not None
            else int(Settings.TOOL_HISTORY_MESSAGES)
        )
        self._native_unavailable = False

    # ------------------------------------------------------------------

    def choose(self, message, registry, history=None, tool_results=None):
        """A ToolRequest, or None when no tool is needed or usable."""

        if len(registry) == 0:
            return None

        message = str(message or "").strip()

        if not message:
            return None

        messages = self._messages(registry, message, history, tool_results)

        if self.mode in (AUTO, NATIVE):
            self._native_unavailable = False
            request = self._native(messages, registry)

            if request is not None:
                return request

            # Native calling worked and the model chose no tool. Do not
            # ask a second time in JSON mode for a normal conversation.
            if self.mode == NATIVE or not self._native_unavailable:
                return None

        return self._json(messages)

    # ------------------------------------------------------------------

    def _native(self, messages, registry):
        chat = getattr(self.llm, "chat", None)

        if chat is None:
            self._native_unavailable = True
            return None

        try:
            answer = chat(
                messages,
                temperature=0.0,
                tools=registry.openai_tools(),
            )
        except Exception:
            self._native_unavailable = True
            return None

        if not isinstance(answer, dict):
            return None

        request = request_from_tool_calls(answer.get("tool_calls"))

        if request is not None:
            return request

        # Some models put the JSON request in the text instead.
        return request_from_data(clean_json(answer.get("content")))

    def _json(self, messages):
        try:
            answer = self.llm.generate(messages, temperature=0.0)
        except Exception:
            return None

        return request_from_data(clean_json(answer))

    # ------------------------------------------------------------------

    def _messages(self, registry, message, history, tool_results):
        system = (
            "You are JARVIS, a thinking agent on the user's Windows "
            "computer. The tools are your hands: they run exactly what "
            "you pass, so all understanding and planning is your job. "
            "Understand the user's goal in any language or mixed wording. "
            "A compound request may need several tool calls; choose only "
            "the best next call now. Use your own knowledge when you build "
            "an argument, for example a YouTube search address. When the "
            "user asks for a real computer action, call a tool instead of "
            "explaining. For normal chat, questions or small talk, call no "
            "tool. Never write code, shell commands or PowerShell. "
            "Never pick a tool just because it can hold the text. "
            "Reply with JSON only: "
            '{"tool": "tool_name", "arguments": {"name": value}} '
            'or {"tool": null} when no tool fits.\n\nTools:\n'
            + json.dumps(
                registry.json_schemas(), ensure_ascii=False, indent=1
            )
        )

        messages = [{"role": "system", "content": system}]

        for item in self._recent_history(history):
            messages.append(item)

        messages.append({"role": "user", "content": message})

        if tool_results:
            lines = [
                f"- {result.tool}: {result.status}: {result.message}"
                for result in tool_results
            ]

            messages.append({
                "role": "user",
                "content": (
                    "Tool results so far:\n"
                    + "\n".join(lines)
                    + "\n\nChoose one more tool only if the task needs it. "
                    "Otherwise reply {\"tool\": null}."
                ),
            })

        return messages

    def _recent_history(self, history):
        items = []

        for message in list(history or [])[-self.history_messages:]:
            if not isinstance(message, dict):
                continue

            role = message.get("role")
            content = message.get("content")

            if role not in {"user", "assistant"}:
                continue

            if not isinstance(content, str) or not content.strip():
                continue

            items.append({"role": role, "content": content[:2000]})

        return items


def describe_tool_schemas(tools):
    """Compact text form of tool schemas, for a prompt or a report."""

    return "\n".join(
        f"- {tool.usage()}: {tool.description}"
        for tool in tools
        if isinstance(tool, Tool)
    )


def validate_request(registry, request):
    """Checked arguments for a request, or raises ToolSystemError."""

    if not isinstance(request, ToolRequest):
        raise ToolSelectionError("That is not a tool request.")

    tool = registry.get(request.name)

    return tool.validate_arguments(request.arguments)

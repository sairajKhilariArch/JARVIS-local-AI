"""
The tool registry.

A tool is a fixed name, a description, an input schema and one Python
function. Only a registered tool can be listed, described or run. A name
can be registered once; a second registration is refused.
"""

import re
from dataclasses import dataclass, field
from typing import Callable

from tools.errors import (
    DuplicateTool,
    InvalidToolDefinition,
    UnknownTool,
)
from tools.schema import Parameter, check_arguments


NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,40}$")


@dataclass(frozen=True)
class Tool:
    """One registered tool."""

    name: str
    description: str
    handler: Callable
    parameters: tuple = field(default_factory=tuple)
    permissions: tuple = field(default_factory=tuple)
    destructive: bool = False
    confirm_message: str = ""
    confirm_if: Callable = None
    category: str = "general"
    # An MCP tool supplies a full JSON schema. The simple parameters above
    # remain for local tools.
    input_schema: dict = None

    def __post_init__(self):

        if not isinstance(self.name, str) or not NAME_PATTERN.match(self.name):
            raise InvalidToolDefinition(
                "A tool name uses lower-case letters, digits and "
                "underscores, and starts with a letter."
            )

        if not str(self.description or "").strip():
            raise InvalidToolDefinition(
                f"The tool '{self.name}' needs a description."
            )

        if not callable(self.handler):
            raise InvalidToolDefinition(
                f"The tool '{self.name}' needs a function to run."
            )

        parameters = tuple(self.parameters)

        for parameter in parameters:
            if not isinstance(parameter, Parameter):
                raise InvalidToolDefinition(
                    f"The tool '{self.name}' has a bad parameter."
                )

        names = [parameter.name for parameter in parameters]

        if len(names) != len(set(names)):
            raise InvalidToolDefinition(
                f"The tool '{self.name}' has two parameters with one name."
            )

        if self.destructive and not str(self.confirm_message or "").strip():
            raise InvalidToolDefinition(
                f"The tool '{self.name}' is destructive, so it needs a "
                "confirm message."
            )

        if self.confirm_if is not None and not callable(self.confirm_if):
            raise InvalidToolDefinition(
                f"The tool '{self.name}' has a confirm check that is not a "
                "function."
            )

        if self.input_schema is not None:
            if not isinstance(self.input_schema, dict):
                raise InvalidToolDefinition(
                    f"The tool '{self.name}' has a bad input schema."
                )

            if self.parameters:
                raise InvalidToolDefinition(
                    f"The tool '{self.name}' uses either parameters or an "
                    "input schema, not both."
                )

        object.__setattr__(self, "parameters", parameters)
        object.__setattr__(self, "permissions", tuple(self.permissions))

    # ------------------------------------------------------------------

    def schema(self):
        """The input schema as JSON schema."""

        if self.input_schema is not None:
            return dict(self.input_schema)

        return {
            "type": "object",
            "properties": {
                parameter.name: parameter.json_schema()
                for parameter in self.parameters
            },
            "required": [
                parameter.name
                for parameter in self.parameters
                if parameter.required
            ],
            "additionalProperties": False,
        }

    def openai_schema(self):
        """This tool in the OpenAI function-calling form."""

        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.schema(),
            },
        }

    def validate_arguments(self, arguments):
        """Checked arguments, or InvalidArguments."""

        if self.input_schema is not None:
            from tools.schema import check_json_arguments

            return check_json_arguments(self.input_schema, arguments)

        return check_arguments(self.parameters, arguments)

    def usage(self):
        if self.input_schema is not None:
            return f"{self.name}(JSON arguments)"

        parts = []

        for parameter in self.parameters:
            suffix = "" if parameter.required else "?"

            parts.append(f"{parameter.name}:{parameter.kind}{suffix}")

        return f"{self.name}({', '.join(parts)})"


class ToolRegistry:
    """Registered tools only."""

    def __init__(self):
        self._tools = {}

    # ------------------------------------------------------------------

    def register(self, tool):
        """Add one tool. A duplicate name is refused."""

        if not isinstance(tool, Tool):
            raise InvalidToolDefinition(
                "Register a Tool, not another object."
            )

        if tool.name in self._tools:
            raise DuplicateTool(
                f"A tool called '{tool.name}' is already registered."
            )

        self._tools[tool.name] = tool

        return tool

    def register_many(self, tools):
        for tool in tools:
            self.register(tool)

        return self

    def unregister(self, name):
        if name not in self._tools:
            raise UnknownTool(f"I do not have a tool called '{name}'.")

        return self._tools.pop(name)

    # ------------------------------------------------------------------

    def get(self, name):
        tool = self._tools.get(str(name or "").strip())

        if tool is None:
            raise UnknownTool(f"I do not have a tool called '{name}'.")

        return tool

    def has(self, name):
        return str(name or "").strip() in self._tools

    def names(self):
        return tuple(sorted(self._tools))

    def tools(self):
        return tuple(self._tools[name] for name in self.names())

    def categories(self):
        return tuple(sorted({tool.category for tool in self._tools.values()}))

    def __len__(self):
        return len(self._tools)

    def __contains__(self, name):
        return self.has(name)

    def clear(self):
        self._tools.clear()

    # ------------------------------------------------------------------

    def describe(self, category=None):
        """Readable list: one tool per line with its arguments."""

        lines = []

        for tool in self.tools():
            if category is not None and tool.category != category:
                continue

            note = " (needs confirmation)" if tool.destructive else ""
            lines.append(f"- {tool.usage()}: {tool.description}{note}")

        return "\n".join(lines)

    def openai_tools(self, category=None):
        """The tool list for the model, in OpenAI function-calling form."""

        return [
            tool.openai_schema()
            for tool in self.tools()
            if category is None or tool.category == category
        ]

    def json_schemas(self, category=None):
        """The tool list as plain data, for a JSON prompt."""

        return [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.schema(),
            }
            for tool in self.tools()
            if category is None or tool.category == category
        ]

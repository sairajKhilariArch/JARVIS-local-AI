"""
Input schemas for tools.

Every tool argument is a `Parameter`: a name, a kind, a description and its
limits. A value is converted and checked before the tool function runs. A
schema can also become an OpenAI-compatible JSON schema, so the model sees
exactly the same rules.
"""

import math
from dataclasses import dataclass
from typing import Any

from tools.errors import InvalidArguments


KINDS = (
    "string",
    "integer",
    "number",
    "boolean",
    "enum",
    "string_list",
)

JSON_TYPES = {
    "string": "string",
    "integer": "integer",
    "number": "number",
    "boolean": "boolean",
    "enum": "string",
    "string_list": "array",
}


@dataclass(frozen=True)
class Parameter:
    """One checked tool argument."""

    name: str
    kind: str = "string"
    description: str = ""
    required: bool = True
    default: Any = None
    choices: tuple = ()
    minimum: float = None
    maximum: float = None
    min_length: int = None
    max_length: int = None

    def __post_init__(self):

        if not isinstance(self.name, str) or not self.name.isidentifier():
            raise InvalidArguments(
                "A tool argument needs a name with letters, digits and "
                "underscores."
            )

        if self.kind not in KINDS:
            raise InvalidArguments(
                f"The argument '{self.name}' has an unknown kind "
                f"'{self.kind}'."
            )

        if self.kind == "enum" and not self.choices:
            raise InvalidArguments(
                f"The argument '{self.name}' is an enum, so it needs "
                "choices."
            )

    # ------------------------------------------------------------------

    def json_schema(self):
        """This argument as a JSON schema property."""

        schema = {
            "type": JSON_TYPES[self.kind],
            "description": self.description,
        }

        if self.kind == "enum":
            schema["enum"] = list(self.choices)

        if self.kind == "string_list":
            schema["items"] = {"type": "string"}

        if self.minimum is not None:
            schema["minimum"] = self.minimum

        if self.maximum is not None:
            schema["maximum"] = self.maximum

        if self.min_length is not None:
            schema["minLength"] = self.min_length

        if self.max_length is not None:
            schema["maxLength"] = self.max_length

        if not self.required and self.default is not None:
            schema["default"] = self.default

        return schema

    # ------------------------------------------------------------------
    # checking
    # ------------------------------------------------------------------

    def check(self, value):
        """A checked value for this argument, or InvalidArguments."""

        if value is None:
            if self.required:
                raise InvalidArguments(self.missing_message())

            return self.default

        checker = getattr(self, f"_check_{self.kind}")

        return checker(value)

    def missing_message(self):
        label = self.description or self.name

        return f"Please give a value for '{label}'."

    def wrong_message(self, expected):
        label = self.description or self.name

        return f"'{label}' must be {expected}."

    # ------------------------------------------------------------------

    def _check_string(self, value):

        if not isinstance(value, str):
            raise InvalidArguments(self.wrong_message("text"))

        text = value.strip()

        if self.min_length is not None and len(text) < self.min_length:
            raise InvalidArguments(
                self.wrong_message(
                    f"at least {self.min_length} characters long"
                )
            )

        if self.max_length is not None and len(text) > self.max_length:
            raise InvalidArguments(
                self.wrong_message(
                    f"at most {self.max_length} characters long"
                )
            )

        return text

    def _check_integer(self, value):

        if isinstance(value, bool):
            raise InvalidArguments(self.wrong_message("a whole number"))

        if isinstance(value, int):
            number = value
        elif isinstance(value, float) and value.is_integer():
            number = int(value)
        elif isinstance(value, str) and value.strip().lstrip("-").isdigit():
            number = int(value.strip())
        else:
            raise InvalidArguments(self.wrong_message("a whole number"))

        return self._check_range(number)

    def _check_number(self, value):

        if isinstance(value, bool):
            raise InvalidArguments(self.wrong_message("a number"))

        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str):
            try:
                number = float(value.strip())
            except ValueError:
                raise InvalidArguments(self.wrong_message("a number")) from None
        else:
            raise InvalidArguments(self.wrong_message("a number"))

        if math.isnan(number) or math.isinf(number):
            raise InvalidArguments(self.wrong_message("a normal number"))

        return self._check_range(number)

    def _check_boolean(self, value):

        if isinstance(value, bool):
            return value

        if isinstance(value, str):
            text = value.strip().lower()

            if text in {"true", "yes", "1"}:
                return True

            if text in {"false", "no", "0"}:
                return False

        raise InvalidArguments(self.wrong_message("true or false"))

    def _check_enum(self, value):

        text = self._check_string(value)

        if text not in self.choices:
            options = ", ".join(str(choice) for choice in self.choices)

            raise InvalidArguments(
                f"'{self.description or self.name}' must be one of: "
                f"{options}."
            )

        return text

    def _check_string_list(self, value):

        if isinstance(value, str):
            values = [part.strip() for part in value.split(",") if part.strip()]
        elif isinstance(value, (list, tuple)):
            values = []
            for item in value:
                if not isinstance(item, str):
                    raise InvalidArguments(
                        self.wrong_message("a list of text values")
                    )
                if item.strip():
                    values.append(item.strip())
        else:
            raise InvalidArguments(self.wrong_message("a list of text values"))

        if self.min_length is not None and len(values) < self.min_length:
            raise InvalidArguments(
                self.wrong_message(f"a list with at least {self.min_length} items")
            )

        if self.max_length is not None and len(values) > self.max_length:
            raise InvalidArguments(
                self.wrong_message(f"a list with at most {self.max_length} items")
            )

        return values

    def _check_range(self, number):

        if self.minimum is not None and number < self.minimum:
            raise InvalidArguments(
                self.wrong_message(f"at least {self.minimum}")
            )

        if self.maximum is not None and number > self.maximum:
            raise InvalidArguments(
                self.wrong_message(f"at most {self.maximum}")
            )

        return number


def check_json_arguments(schema, arguments):
    """Arguments checked against a full JSON schema, or InvalidArguments.

    MCP servers publish a JSON schema for each tool. The model gets the same
    schema, and the executor checks it before the server sees the call.
    """

    if arguments is None:
        arguments = {}

    if not isinstance(arguments, dict):
        raise InvalidArguments("The tool arguments must be a JSON object.")

    try:
        import jsonschema
    except Exception:
        raise InvalidArguments(
            "The tool arguments cannot be checked on this computer."
        ) from None

    try:
        jsonschema.validate(instance=arguments, schema=schema)
    except jsonschema.ValidationError as error:
        path = ".".join(str(part) for part in error.absolute_path)
        where = f" for '{path}'" if path else ""
        raise InvalidArguments(
            f"The tool arguments are not valid{where}: {error.message}"
        ) from None
    except jsonschema.SchemaError:
        raise InvalidArguments(
            "This tool has a schema that cannot be checked."
        ) from None

    return arguments


def check_arguments(parameters, arguments):
    """Checked arguments for all parameters, or InvalidArguments.

    Unknown argument names are refused, so a model cannot add an argument
    that the tool does not declare.
    """

    if arguments is None:
        arguments = {}

    if not isinstance(arguments, dict):
        raise InvalidArguments("The tool arguments must be a JSON object.")

    by_name = {parameter.name: parameter for parameter in parameters}

    for name in arguments:
        if name not in by_name:
            raise InvalidArguments(
                f"This tool has no argument called '{name}'."
            )

    checked = {}

    for parameter in parameters:
        value = arguments.get(parameter.name)

        if value is None and parameter.name not in arguments:
            if parameter.required:
                raise InvalidArguments(parameter.missing_message())

            if parameter.default is not None:
                checked[parameter.name] = parameter.default

            continue

        checked[parameter.name] = parameter.check(value)

    return checked

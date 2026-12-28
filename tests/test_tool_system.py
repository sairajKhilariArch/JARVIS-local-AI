"""
Unified tool system tests.

Every tool here is a mock. No test moves the mouse, types on the computer,
touches the screen or changes a user file. The model is faked too, so no LM
Studio request is made.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.voice_assistant as voice_assistant
from app.assistant import JARVIS
from config.settings import Settings
from tools.audit import ToolAuditLog, clean_arguments
from tools.errors import (
    DuplicateTool,
    InvalidArguments,
    InvalidToolDefinition,
    ToolFailed,
    UnknownTool,
)
from tools.executor import ToolExecutor, ToolResult
from tools.permissions import PermissionPolicy
from tools.pipeline import LIMIT_REPLY, ToolPipeline
from tools.registry import Tool, ToolRegistry
from tools.schema import Parameter
from tools.selection import (
    ToolRequest,
    ToolSelector,
    clean_json,
    request_from_data,
    request_from_tool_calls,
)


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------


class FakeLLM:
    """A scripted model. It never runs anything."""

    def __init__(self, replies=None, chat_reply=None, error=None):
        if isinstance(replies, str):
            replies = [replies]

        self.replies = list(replies) if replies else ["A normal answer."]
        self.chat_reply = chat_reply
        self.error = error
        self.calls = []
        self.chat_calls = []

    def generate(self, messages, temperature=None):
        self.calls.append([dict(message) for message in messages])

        if self.error is not None:
            raise self.error

        if len(self.replies) > 1:
            return self.replies.pop(0)

        return self.replies[0]

    def chat(self, messages, temperature=None, tools=None):
        self.chat_calls.append(
            {
                "messages": [dict(message) for message in messages],
                "tools": tools,
            }
        )

        if self.error is not None:
            raise self.error

        if self.chat_reply is None:
            return {"role": "assistant", "content": "No tool needed."}

        return self.chat_reply


class NoChatLLM(FakeLLM):
    """A model client without native function calling."""

    chat = None


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, **arguments):
        self.calls.append(arguments)

        return {
            "message": "Echo: " + arguments.get("text", ""),
            "data": {"text": arguments.get("text", "")},
        }


class Broken:
    def __init__(self, error=None):
        self.calls = 0
        self.error = error or RuntimeError("internal detail 42")

    def __call__(self, **arguments):
        self.calls += 1
        raise self.error


def echo_tool(recorder=None, permissions=()):
    recorder = recorder if recorder is not None else Recorder()

    return Tool(
        name="echo_text",
        description="Return the same text.",
        handler=recorder,
        parameters=(
            Parameter("text", "string", "The text", max_length=50),
        ),
        permissions=permissions,
        category="demo",
    ), recorder


def destructive_tool(recorder=None):
    recorder = recorder if recorder is not None else Recorder()

    return Tool(
        name="delete_note",
        description="Delete one note.",
        handler=recorder,
        parameters=(Parameter("note", "string", "The note name"),),
        destructive=True,
        confirm_message="Deleting the note cannot be undone. Say confirm.",
        category="demo",
    ), recorder


def make_registry(*tools):
    registry = ToolRegistry()

    for tool in tools:
        registry.register(tool)

    return registry


def make_executor(tools=None, policy=None, audit=None, confirm=None):
    registry = make_registry(*(tools or ()))
    executor = ToolExecutor(
        registry,
        policy=policy or PermissionPolicy(),
        audit=audit or ToolAuditLog(limit=50),
        confirm_destructive=confirm,
    )

    return registry, executor


class RequestingSelector:
    """Always asks for the same tool, like a looping model."""

    def __init__(self, name="echo_text", arguments=None):
        self.name = name
        self.arguments = arguments or {"text": "hello"}
        self.calls = 0

    def choose(self, message, registry, history=None, tool_results=None):
        self.calls += 1

        return ToolRequest(self.name, dict(self.arguments))


class ScriptedSelector:
    """Returns the scripted requests, then None."""

    def __init__(self, requests):
        self.requests = list(requests)
        self.calls = 0
        self.seen_results = []

    def choose(self, message, registry, history=None, tool_results=None):
        self.calls += 1
        self.seen_results.append(list(tool_results or []))

        if self.requests:
            return self.requests.pop(0)

        return None


# ----------------------------------------------------------------------
# 1. registry and schemas
# ----------------------------------------------------------------------


class RegistryTests(unittest.TestCase):

    def test_register_and_list(self):
        registry = make_registry(echo_tool()[0])

        self.assertEqual(registry.names(), ("echo_text",))
        self.assertEqual(len(registry), 1)
        self.assertIn("echo_text", registry)
        self.assertTrue(registry.has("echo_text"))

    def test_duplicate_name_is_refused(self):
        registry = make_registry(echo_tool()[0])

        with self.assertRaises(DuplicateTool):
            registry.register(echo_tool()[0])

        self.assertEqual(len(registry), 1)

    def test_tool_needs_a_good_name(self):
        for name in ("Echo", "1echo", "ec", "echo text", "echo-text"):
            with self.assertRaises(InvalidToolDefinition, msg=name):
                Tool(name=name, description="x", handler=lambda: "ok")

    def test_tool_needs_a_description(self):
        with self.assertRaises(InvalidToolDefinition):
            Tool(name="quiet_tool", description="  ", handler=lambda: "ok")

    def test_tool_needs_a_function(self):
        with self.assertRaises(InvalidToolDefinition):
            Tool(name="no_handler", description="x", handler="not callable")

    def test_two_parameters_with_one_name(self):
        with self.assertRaises(InvalidToolDefinition):
            Tool(
                name="double_param",
                description="x",
                handler=lambda a: "ok",
                parameters=(
                    Parameter("a", "string"),
                    Parameter("a", "integer"),
                ),
            )

    def test_destructive_tool_needs_a_confirm_message(self):
        with self.assertRaises(InvalidToolDefinition):
            Tool(
                name="risky_tool",
                description="x",
                handler=lambda: "ok",
                destructive=True,
            )

    def test_unknown_tool(self):
        registry = make_registry(echo_tool()[0])

        with self.assertRaises(UnknownTool):
            registry.get("open_everything")

    def test_unregister(self):
        registry = make_registry(echo_tool()[0])
        registry.unregister("echo_text")

        self.assertEqual(registry.names(), ())

        with self.assertRaises(UnknownTool):
            registry.unregister("echo_text")

    def test_input_schema(self):
        tool, _ = echo_tool()

        schema = tool.schema()

        self.assertEqual(schema["type"], "object")
        self.assertEqual(schema["required"], ["text"])
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(
            schema["properties"]["text"]["type"], "string"
        )
        self.assertEqual(schema["properties"]["text"]["maxLength"], 50)

    def test_openai_schema(self):
        tool, _ = echo_tool()

        data = tool.openai_schema()

        self.assertEqual(data["type"], "function")
        self.assertEqual(data["function"]["name"], "echo_text")
        self.assertEqual(
            data["function"]["parameters"]["required"], ["text"]
        )

    def test_tool_lists(self):
        registry = make_registry(echo_tool()[0], destructive_tool()[0])

        self.assertEqual(len(registry.openai_tools()), 2)
        self.assertEqual(len(registry.json_schemas()), 2)
        self.assertIn("echo_text(text:string)", registry.describe())
        self.assertIn("needs confirmation", registry.describe())
        self.assertEqual(registry.categories(), ("demo",))

    def test_empty_registry_lists_nothing(self):
        registry = ToolRegistry()

        self.assertEqual(registry.names(), ())
        self.assertEqual(registry.describe(), "")
        self.assertEqual(registry.openai_tools(), [])


class ArgumentTests(unittest.TestCase):

    def setUp(self):
        self.tool = Tool(
            name="numbers",
            description="A number test tool.",
            handler=lambda count: "ok",
            parameters=(
                Parameter("count", "integer", "The count", minimum=1, maximum=10),
            ),
        )

    def test_integer_accepts_text_and_float(self):
        self.assertEqual(
            self.tool.validate_arguments({"count": "5"}), {"count": 5}
        )
        self.assertEqual(
            self.tool.validate_arguments({"count": 5.0}), {"count": 5}
        )

    def test_integer_rejects_bad_values(self):
        for value in (True, "five", 5.5, [], {}):
            with self.assertRaises(InvalidArguments, msg=repr(value)):
                self.tool.validate_arguments({"count": value})

    def test_range(self):
        with self.assertRaises(InvalidArguments):
            self.tool.validate_arguments({"count": 0})

        with self.assertRaises(InvalidArguments):
            self.tool.validate_arguments({"count": 11})

    def test_missing_required(self):
        with self.assertRaises(InvalidArguments):
            self.tool.validate_arguments({})

    def test_unknown_argument(self):
        with self.assertRaises(InvalidArguments):
            self.tool.validate_arguments({"count": 2, "command": "dir"})

    def test_arguments_must_be_an_object(self):
        with self.assertRaises(InvalidArguments):
            self.tool.validate_arguments(["count"])

    def test_string_limits(self):
        tool, _ = echo_tool()

        with self.assertRaises(InvalidArguments):
            tool.validate_arguments({"text": "x" * 51})

        self.assertEqual(
            tool.validate_arguments({"text": "  hi  "}), {"text": "hi"}
        )

    def test_enum_choices(self):
        tool = Tool(
            name="pick_side",
            description="Pick a side.",
            handler=lambda side: "ok",
            parameters=(
                Parameter("side", "enum", "The side", choices=("left", "right")),
            ),
        )

        self.assertEqual(
            tool.validate_arguments({"side": "left"}), {"side": "left"}
        )

        with self.assertRaises(InvalidArguments):
            tool.validate_arguments({"side": "up"})

    def test_boolean_values(self):
        tool = Tool(
            name="set_flag",
            description="Set a flag.",
            handler=lambda flag: "ok",
            parameters=(Parameter("flag", "boolean", "The flag"),),
        )

        self.assertTrue(tool.validate_arguments({"flag": "yes"})["flag"])
        self.assertFalse(tool.validate_arguments({"flag": "0"})["flag"])

        with self.assertRaises(InvalidArguments):
            tool.validate_arguments({"flag": "maybe"})

    def test_string_list(self):
        tool = Tool(
            name="list_names",
            description="List names.",
            handler=lambda names: "ok",
            parameters=(Parameter("names", "string_list", "The names"),),
        )

        self.assertEqual(
            tool.validate_arguments({"names": "a, b"}),
            {"names": ["a", "b"]},
        )

        with self.assertRaises(InvalidArguments):
            tool.validate_arguments({"names": [1, 2]})

    def test_optional_parameter_with_default(self):
        tool = Tool(
            name="small_task",
            description="A task with an option.",
            handler=lambda count=1: "ok",
            parameters=(
                Parameter("count", "integer", "How many", required=False, default=1),
            ),
        )

        self.assertEqual(tool.validate_arguments({}), {"count": 1})


# ----------------------------------------------------------------------
# 2. executor
# ----------------------------------------------------------------------


class ExecutorTests(unittest.TestCase):

    def test_successful_execution(self):
        tool, recorder = echo_tool()
        registry, executor = make_executor([tool])

        result = executor.execute("echo_text", {"text": "hello"})

        self.assertTrue(result.ok)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.message, "Echo: hello")
        self.assertEqual(result.data, {"text": "hello"})
        self.assertEqual(recorder.calls, [{"text": "hello"}])

    def test_unknown_tool_rejected(self):
        tool, recorder = echo_tool()
        registry, executor = make_executor([tool])

        result = executor.execute("run_shell", {"command": "dir"})

        self.assertFalse(result.ok)
        self.assertEqual(result.code, "unknown_tool")
        self.assertEqual(recorder.calls, [])

    def test_invalid_arguments_rejected(self):
        tool, recorder = echo_tool()
        registry, executor = make_executor([tool])

        result = executor.execute("echo_text", {"wrong": "value"})

        self.assertFalse(result.ok)
        self.assertEqual(result.code, "invalid_arguments")
        self.assertEqual(recorder.calls, [])

    def test_permission_denied(self):
        tool, recorder = echo_tool(permissions=("write",))
        registry, executor = make_executor(
            [tool], policy=PermissionPolicy(granted=frozenset())
        )

        result = executor.execute("echo_text", {"text": "hello"})

        self.assertFalse(result.ok)
        self.assertEqual(result.code, "permission_denied")
        self.assertEqual(recorder.calls, [])

    def test_permission_granted(self):
        tool, recorder = echo_tool(permissions=("write",))
        registry, executor = make_executor(
            [tool], policy=PermissionPolicy(granted=frozenset({"write"}))
        )

        self.assertTrue(executor.execute("echo_text", {"text": "ok"}).ok)

    def test_blocked_tool(self):
        tool, recorder = echo_tool()
        registry, executor = make_executor(
            [tool],
            policy=PermissionPolicy(blocked_tools=frozenset({"echo_text"})),
        )

        result = executor.execute("echo_text", {"text": "hello"})

        self.assertEqual(result.code, "permission_denied")
        self.assertEqual(recorder.calls, [])

    def test_tool_failure_is_safe(self):
        tool = Tool(
            name="broken_tool",
            description="Always fails.",
            handler=Broken(),
            parameters=(Parameter("text", "string", "Text"),),
        )
        registry, executor = make_executor([tool])

        result = executor.execute("broken_tool", {"text": "x"})

        self.assertFalse(result.ok)
        self.assertEqual(result.code, "failed")
        self.assertIn("could not finish", result.message)
        self.assertNotIn("internal detail", result.message)
        self.assertNotIn("Traceback", result.message)

    def test_tool_error_class_keeps_its_code(self):
        def handler(text):
            raise InvalidArguments("Please give shorter text.")

        tool = Tool(
            name="picky_tool",
            description="Checks its own input.",
            handler=handler,
            parameters=(Parameter("text", "string", "Text"),),
        )
        registry, executor = make_executor([tool])

        result = executor.execute("picky_tool", {"text": "x"})

        self.assertEqual(result.code, "invalid_arguments")
        self.assertEqual(result.message, "Please give shorter text.")

    def test_destructive_tool_asks_first(self):
        tool, recorder = destructive_tool()
        registry, executor = make_executor([tool])

        result = executor.execute("delete_note", {"note": "diary"})

        self.assertEqual(result.status, "confirmation_required")
        self.assertIn("confirm", result.message.lower())
        self.assertEqual(recorder.calls, [])

    def test_confirmed_destructive_tool_runs(self):
        tool, recorder = destructive_tool()
        registry, executor = make_executor([tool])

        result = executor.execute(
            "delete_note", {"note": "diary"}, confirmed=True
        )

        self.assertTrue(result.ok)
        self.assertEqual(recorder.calls, [{"note": "diary"}])

    def test_confirmation_can_be_turned_off(self):
        tool, recorder = destructive_tool()
        registry, executor = make_executor([tool], confirm=False)

        result = executor.execute("delete_note", {"note": "diary"})

        self.assertTrue(result.ok)
        self.assertEqual(len(recorder.calls), 1)

    def test_string_result_from_handler(self):
        tool = Tool(
            name="say_hello",
            description="Say hello.",
            handler=lambda: "Hello.",
        )
        registry, executor = make_executor([tool])

        result = executor.execute("say_hello")

        self.assertEqual(result.message, "Hello.")
        self.assertEqual(result.data, {})

    def test_result_as_dict(self):
        tool, _ = echo_tool()
        registry, executor = make_executor([tool])

        data = executor.execute("echo_text", {"text": "x"}).as_dict()

        self.assertEqual(data["tool"], "echo_text")
        self.assertEqual(data["status"], "ok")
        self.assertIn("message", data)
        self.assertIn("data", data)

    def test_executor_needs_a_registry(self):
        from tools.errors import ToolSystemError

        with self.assertRaises(ToolSystemError):
            ToolExecutor("not a registry")


# ----------------------------------------------------------------------
# 3. audit log
# ----------------------------------------------------------------------


class AuditTests(unittest.TestCase):

    def test_success_is_logged(self):
        tool, _ = echo_tool()
        audit = ToolAuditLog(limit=10)
        registry, executor = make_executor([tool], audit=audit)

        executor.execute("echo_text", {"text": "hello"})

        record = audit.last()
        self.assertEqual(record.tool, "echo_text")
        self.assertEqual(record.status, "ok")
        self.assertEqual(record.arguments, {"text": "hello"})

    def test_error_is_logged(self):
        audit = ToolAuditLog(limit=10)
        registry, executor = make_executor([], audit=audit)

        executor.execute("ghost_tool", {"x": 1})

        self.assertEqual(audit.last().status, "error")
        self.assertEqual(audit.last().code, "unknown_tool")
        self.assertEqual(len(audit.by_status("error")), 1)

    def test_secrets_are_removed(self):
        cleaned = clean_arguments(
            {
                "password": "hunter2",
                "api_key": "abcdef",
                "text": "token sk-abcdef123456",
                "city": "Pune",
            }
        )

        self.assertEqual(cleaned["password"], "[removed]")
        self.assertEqual(cleaned["api_key"], "[removed]")
        self.assertEqual(cleaned["text"], "[removed]")
        self.assertEqual(cleaned["city"], "Pune")

    def test_long_values_are_cut(self):
        cleaned = clean_arguments({"text": "x" * 500})

        self.assertLess(len(cleaned["text"]), 140)
        self.assertTrue(cleaned["text"].endswith("..."))

    def test_log_limit_keeps_the_newest(self):
        tool, _ = echo_tool()
        audit = ToolAuditLog(limit=2)
        registry, executor = make_executor([tool], audit=audit)

        for number in range(5):
            executor.execute("echo_text", {"text": str(number)})

        self.assertEqual(len(audit.entries()), 2)
        self.assertEqual(audit.last().arguments["text"], "4")

    def test_log_file(self):
        directory = Path(tempfile.mkdtemp(prefix="jarvis-tool-log-"))
        path = directory / "tools.log"
        audit = ToolAuditLog(limit=5, path=path)
        tool, _ = echo_tool()
        registry, executor = make_executor([tool], audit=audit)

        executor.execute("echo_text", {"text": "hello"})
        audit.record(
            "echo_text",
            "error",
            arguments={"password": "hunter2", "text": "sk-abcdef123456"},
        )

        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("echo_text", lines[0])
        self.assertNotIn("hunter2", path.read_text(encoding="utf-8"))
        self.assertNotIn("sk-abcdef", path.read_text(encoding="utf-8"))

        self.assertEqual(
            json.loads(lines[1])["arguments"]["password"], "[removed]"
        )

        path.unlink()
        directory.rmdir()

    def test_log_file_error_does_not_stop_a_tool(self):
        audit = ToolAuditLog(limit=5, path=Path("Z:/missing/folder/tools.log"))
        tool, _ = echo_tool()
        registry, executor = make_executor([tool], audit=audit)

        self.assertTrue(executor.execute("echo_text", {"text": "x"}).ok)

    def test_clean_clear(self):
        audit = ToolAuditLog(limit=5)
        audit.record("echo_text", "ok", arguments={"text": "x"})

        self.assertEqual(len(audit.entries()), 1)
        audit.clear()
        self.assertIsNone(audit.last())


# ----------------------------------------------------------------------
# 4. selection
# ----------------------------------------------------------------------


class SelectionTests(unittest.TestCase):

    def setUp(self):
        self.tool, _ = echo_tool()
        self.registry = make_registry(self.tool)

    def test_native_tool_call(self):
        llm = FakeLLM(chat_reply={
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "type": "function",
                "function": {
                    "name": "echo_text",
                    "arguments": json.dumps({"text": "hi"}),
                },
            }],
        })
        selector = ToolSelector(llm, mode="native")

        request = selector.choose("echo hi", self.registry)

        self.assertIsNotNone(request)
        self.assertEqual(request.name, "echo_text")
        self.assertEqual(request.arguments, {"text": "hi"})
        self.assertEqual(request.source, "native")
        self.assertEqual(len(llm.chat_calls[0]["tools"]), 1)
        self.assertEqual(llm.calls, [])

    def test_native_content_json(self):
        llm = FakeLLM(chat_reply={
            "role": "assistant",
            "content": '{"tool": "echo_text", "arguments": {"text": "hi"}}',
        })
        selector = ToolSelector(llm, mode="native")

        request = selector.choose("echo hi", self.registry)

        self.assertEqual(request.name, "echo_text")

    def test_native_bad_arguments_json(self):
        llm = FakeLLM(chat_reply={
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "type": "function",
                "function": {"name": "echo_text", "arguments": "{bad json"},
            }],
        })
        selector = ToolSelector(llm, mode="native")

        self.assertIsNone(selector.choose("echo hi", self.registry))

    def test_json_mode(self):
        llm = FakeLLM(
            '```json\n{"tool": "echo_text", "arguments": {"text": "hi"}}\n```'
        )
        selector = ToolSelector(llm, mode="json")

        request = selector.choose("echo hi", self.registry)

        self.assertEqual(request.name, "echo_text")
        self.assertEqual(request.source, "json")

    def test_json_mode_no_tool(self):
        llm = FakeLLM('{"tool": null}')
        selector = ToolSelector(llm, mode="json")

        self.assertIsNone(selector.choose("tell me a joke", self.registry))

    def test_json_mode_malformed(self):
        for answer in (
            "I cannot help.",
            '{"arguments": {"text": "hi"}}',
            '{"tool": 5, "arguments": {}}',
            '{"tool": "echo_text", "arguments": ["hi"]}',
            '{"tool": "echo_text", "arguments": {"text": "hi"',
            "",
        ):
            llm = FakeLLM(answer)
            selector = ToolSelector(llm, mode="json")

            self.assertIsNone(
                selector.choose("echo hi", self.registry), answer
            )

    def test_auto_falls_back_to_json(self):
        llm = NoChatLLM('{"tool": "echo_text", "arguments": {"text": "hi"}}')
        selector = ToolSelector(llm, mode="auto")

        request = selector.choose("echo hi", self.registry)

        self.assertEqual(request.name, "echo_text")
        self.assertEqual(request.source, "json")

    def test_model_error_gives_no_request(self):
        llm = FakeLLM(error=RuntimeError("Cannot connect to LM Studio"))
        selector = ToolSelector(llm, mode="auto")

        self.assertIsNone(selector.choose("echo hi", self.registry))

    def test_empty_registry_does_not_call_the_model(self):
        llm = FakeLLM('{"tool": "echo_text", "arguments": {"text": "hi"}}')
        selector = ToolSelector(llm, mode="json")

        self.assertIsNone(selector.choose("echo hi", ToolRegistry()))
        self.assertEqual(llm.calls, [])

    def test_history_is_limited_and_clean(self):
        llm = FakeLLM('{"tool": null}')
        selector = ToolSelector(llm, mode="json", history_messages=2)
        history = [
            {"role": "system", "content": "system text"},
            {"role": "user", "content": "one"},
            {"role": "assistant", "content": "two"},
            {"role": "user", "content": "three"},
        ]

        selector.choose("next", self.registry, history=history)

        sent = llm.calls[0]
        self.assertEqual(sent[0]["role"], "system")
        self.assertEqual(len(sent), 4)
        self.assertEqual(sent[1]["content"], "two")
        self.assertEqual(sent[-1]["content"], "next")

    def test_tool_results_are_in_the_prompt(self):
        llm = FakeLLM('{"tool": null}')
        selector = ToolSelector(llm, mode="json")
        result = ToolResult(
            tool="echo_text", status="ok", message="Echo: hi"
        )

        selector.choose(
            "echo hi", self.registry, tool_results=[result]
        )

        prompt = llm.calls[0][-1]["content"]
        self.assertIn("Echo: hi", prompt)

    def test_request_helpers(self):
        self.assertIsNone(request_from_data("text"))
        self.assertEqual(
            request_from_data({"tool": "echo_text"}).arguments, {}
        )
        self.assertIsNone(
            request_from_data({"tool": "echo_text", "arguments": 5})
        )
        self.assertEqual(
            request_from_data({"tool": "echo_text", "arguments": {}}).name,
            "echo_text",
        )

        self.assertIsNone(request_from_tool_calls([]))
        self.assertIsNone(request_from_tool_calls([{"function": {}}]))

        request = request_from_tool_calls([{
            "function": {
                "name": "echo_text",
                "arguments": '{"text": "hi"}',
            },
        }])
        self.assertEqual(request.arguments, {"text": "hi"})

    def test_clean_json(self):
        self.assertEqual(clean_json('{"a": 1}'), {"a": 1})
        self.assertEqual(clean_json("```\n{\"a\": 1}\n```"), {"a": 1})
        self.assertIsNone(clean_json("no json here"))
        self.assertIsNone(clean_json("[1, 2]"))


# ----------------------------------------------------------------------
# 5. pipeline
# ----------------------------------------------------------------------


class PipelineTests(unittest.TestCase):

    def make_pipeline(self, tools=None, selector=None, llm=None, **kwargs):
        registry = make_registry(*(tools or ()))
        audit = ToolAuditLog(limit=20)
        pipeline = ToolPipeline(
            llm=llm if llm is not None else FakeLLM(),
            registry=registry,
            selector=selector,
            audit=audit,
            **kwargs,
        )

        return pipeline, registry, audit

    def test_empty_registry_does_nothing(self):
        llm = FakeLLM()
        pipeline = ToolPipeline(llm=llm)

        self.assertIsNone(pipeline.handle("hello"))
        self.assertEqual(llm.calls, [])

    def test_tool_then_answer(self):
        tool, recorder = echo_tool()
        selector = ScriptedSelector(
            [ToolRequest("echo_text", {"text": "hello"})]
        )
        llm = FakeLLM(["I echoed your text."])
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector, llm=llm
        )

        reply = pipeline.handle("echo hello")

        self.assertEqual(reply, "I echoed your text.")
        self.assertEqual(recorder.calls, [{"text": "hello"}])
        self.assertEqual(len(audit.entries()), 1)
        self.assertIn("Echo: hello", llm.calls[0][-1]["content"])

    def test_invalid_arguments_stop_the_call(self):
        tool, recorder = echo_tool()
        selector = ScriptedSelector(
            [ToolRequest("echo_text", {"text": "x" * 100})]
        )
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector
        )

        reply = pipeline.handle("echo this long text")

        self.assertIn("at most 50", reply)
        self.assertEqual(recorder.calls, [])

    def test_unknown_tool_stops_the_call(self):
        tool, recorder = echo_tool()
        selector = ScriptedSelector(
            [ToolRequest("run_shell", {"command": "dir"})]
        )
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector
        )

        reply = pipeline.handle("run dir")

        self.assertIn("I do not have a tool", reply)
        self.assertEqual(recorder.calls, [])
        self.assertEqual(audit.last().code, "unknown_tool")

    def test_tool_failure_is_reported(self):
        tool = Tool(
            name="broken_tool",
            description="Always fails.",
            handler=Broken(),
            parameters=(Parameter("text", "string", "Text"),),
        )
        selector = ScriptedSelector(
            [ToolRequest("broken_tool", {"text": "x"})]
        )
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector
        )

        reply = pipeline.handle("break it")

        self.assertIn("could not finish", reply)
        self.assertEqual(audit.last().status, "error")

    def test_duplicate_tool_call_is_not_repeated(self):
        tool, recorder = echo_tool()
        selector = RequestingSelector()
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector, max_steps=2
        )

        reply = pipeline.handle("echo hello")

        # The same call twice is a loop. It runs once, then the real result
        # is used for the answer.
        self.assertEqual(len(recorder.calls), 1)
        self.assertEqual(len(audit.entries()), 1)
        self.assertNotIn("stopped after", reply)
        self.assertEqual(selector.calls, 2)

    def test_loop_limit_one(self):
        tool, recorder = echo_tool()
        selector = RequestingSelector()
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector, max_steps=1
        )

        reply = pipeline.handle("echo hello")

        self.assertEqual(len(recorder.calls), 1)
        self.assertIn(LIMIT_REPLY.split("{")[0].strip(), reply)

    def test_confirmation_flow(self):
        tool, recorder = destructive_tool()
        selector = ScriptedSelector(
            [ToolRequest("delete_note", {"note": "diary"})]
        )
        llm = FakeLLM(["The note is gone."])
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector, llm=llm
        )

        question = pipeline.handle("delete the diary note")

        self.assertIn("confirm", question.lower())
        self.assertEqual(recorder.calls, [])

        reply = pipeline.handle("confirm")

        self.assertEqual(reply, "The note is gone.")
        self.assertEqual(recorder.calls, [{"note": "diary"}])

    def test_confirmation_no_cancels(self):
        tool, recorder = destructive_tool()
        selector = ScriptedSelector(
            [ToolRequest("delete_note", {"note": "diary"})]
        )
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector
        )

        pipeline.handle("delete the diary note")
        reply = pipeline.handle("no")

        self.assertIn("cancelled", reply)
        self.assertEqual(recorder.calls, [])
        self.assertIsNone(pipeline.pending)

    def test_other_message_cancels_the_waiting_action(self):
        tool, recorder = destructive_tool()
        selector = ScriptedSelector(
            [ToolRequest("delete_note", {"note": "diary"})]
        )
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector
        )

        pipeline.handle("delete the diary note")
        reply = pipeline.handle("what is the weather")

        self.assertIsNone(reply)
        self.assertIsNone(pipeline.pending)
        self.assertEqual(recorder.calls, [])

    def test_no_tool_for_a_normal_message(self):
        tool, recorder = echo_tool()
        selector = ScriptedSelector([])
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector
        )

        self.assertIsNone(pipeline.handle("tell me a joke"))
        self.assertEqual(recorder.calls, [])
        self.assertEqual(audit.entries(), ())

    def test_pipeline_can_be_turned_off(self):
        tool, recorder = echo_tool()
        selector = ScriptedSelector(
            [ToolRequest("echo_text", {"text": "hello"})]
        )
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector, enabled=False
        )

        self.assertIsNone(pipeline.handle("echo hello"))
        self.assertEqual(selector.calls, 0)
        self.assertEqual(recorder.calls, [])

    def test_answer_falls_back_to_the_tool_message(self):
        tool, recorder = echo_tool()
        selector = ScriptedSelector(
            [ToolRequest("echo_text", {"text": "hello"})]
        )
        llm = FakeLLM(error=RuntimeError("Cannot connect to LM Studio"))
        pipeline, registry, audit = self.make_pipeline(
            [tool], selector=selector, llm=llm
        )

        self.assertEqual(pipeline.handle("echo hello"), "Echo: hello")


# ----------------------------------------------------------------------
# 6. assistant and voice
# ----------------------------------------------------------------------


def make_jarvis(tool_system=None):
    jarvis = JARVIS(
        files=None,
        clipboard=None,
        windows=None,
        system=None,
        web=None,
        weather=None,
        news=None,
        monitoring=None,
        tasks=None,
        launch=None,
        projects=None,
        code=None,
        modifications=None,
        workflows=None,
        history=None,
        control=None,
        tools=tool_system,
    )

    return jarvis


class AssistantTests(unittest.TestCase):

    def test_default_registry_keeps_normal_answers(self):
        jarvis = make_jarvis()
        jarvis.llm = FakeLLM("A normal answer.")

        reply = jarvis.ask("What is a good name for a project?")

        self.assertEqual(reply, "A normal answer.")
        self.assertEqual(len(jarvis.llm.calls), 1)
        # The mouse and keyboard tools are registered, but a normal question
        # still costs one model call and gets a normal answer.
        self.assertIn("move_mouse", jarvis.tool_system.registry.names())

    def test_assistant_uses_the_tool_pipeline(self):
        tool, recorder = echo_tool()
        selector = ScriptedSelector(
            [ToolRequest("echo_text", {"text": "hello"})]
        )
        pipeline = ToolPipeline(
            llm=FakeLLM(["I echoed hello."]),
            registry=make_registry(tool),
            selector=selector,
        )
        jarvis = make_jarvis(tool_system=pipeline)
        jarvis.llm = pipeline.llm

        reply = jarvis.ask("echo hello")

        self.assertEqual(reply, "I echoed hello.")
        self.assertEqual(recorder.calls, [{"text": "hello"}])
        # The tool turn is part of the conversation, so a follow-up such as
        # "save that in a file" can use it.
        self.assertEqual(len(jarvis.conversation), 3)
        self.assertEqual(jarvis.conversation[1]["role"], "user")

    def test_human_task_reaches_the_tool_pipeline_first(self):
        tool, recorder = echo_tool()
        selector = ScriptedSelector(
            [ToolRequest("echo_text", {"text": "hello"})]
        )
        pipeline = ToolPipeline(
            llm=FakeLLM(["I echoed hello."]),
            registry=make_registry(tool),
            selector=selector,
        )

        class BadParser:
            def __init__(self):
                self.calls = []

            def handle(self, message):
                self.calls.append(message)

                return None

        bad_parser = BadParser()
        jarvis = JARVIS(
            files=None,
            clipboard=None,
            windows=None,
            system=None,
            web=None,
            weather=None,
            news=None,
            monitoring=None,
            tasks=None,
            launch=None,
            web_commands=bad_parser,
            projects=None,
            code=None,
            modifications=None,
            workflows=None,
            history=None,
            control=None,
            tools=pipeline,
        )
        jarvis.llm = pipeline.llm

        reply = jarvis.ask(
            "open youtube in brave and search for marathi songs"
        )

        self.assertEqual(reply, "I echoed hello.")
        self.assertEqual(
            bad_parser.calls,
            ["open youtube in brave and search for marathi songs"],
        )
        self.assertEqual(recorder.calls, [{"text": "hello"}])

    def test_assistant_keeps_local_commands_first(self):
        tool, recorder = echo_tool()
        selector = ScriptedSelector(
            [ToolRequest("echo_text", {"text": "hello"})]
        )
        pipeline = ToolPipeline(
            llm=FakeLLM(["I echoed hello."]),
            registry=make_registry(tool),
            selector=selector,
        )
        jarvis = make_jarvis(tool_system=pipeline)

        reply = jarvis.ask("what is my screen resolution")

        self.assertIn("screen is", reply.lower())
        self.assertEqual(selector.calls, 0)

    def test_text_chat_uses_the_same_pipeline(self):
        from app.text_chat import TextChat

        tool, recorder = echo_tool()
        selector = ScriptedSelector(
            [ToolRequest("echo_text", {"text": "hello"})]
        )
        pipeline = ToolPipeline(
            llm=FakeLLM(["I echoed hello."]),
            registry=make_registry(tool),
            selector=selector,
        )
        jarvis = make_jarvis(tool_system=pipeline)

        chat = TextChat(assistant=jarvis)

        self.assertEqual(chat.send("echo hello"), "I echoed hello.")
        self.assertEqual(len(recorder.calls), 1)

    def test_voice_uses_the_same_assistant(self):
        self.assertIs(voice_assistant.JARVIS, JARVIS)

        jarvis = make_jarvis()

        self.assertIsNotNone(jarvis.tool_system)

    def test_text_mode_still_works_without_tools(self):
        from app.text_chat import TextChat

        jarvis = make_jarvis()
        jarvis.llm = FakeLLM("Hello.")

        chat = TextChat(assistant=jarvis)

        self.assertEqual(chat.send("hi"), "Hello.")
        self.assertEqual(len(chat.messages), 2)


if __name__ == "__main__":
    unittest.main()

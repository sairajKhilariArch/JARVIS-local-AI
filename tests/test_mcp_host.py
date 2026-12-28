import unittest

from mcp_host.config import load_mcp_servers
from mcp_host.host import McpToolSpec
from mcp_host.toolset import build_mcp_registry
from tools.audit import ToolAuditLog
from tools.errors import InvalidArguments
from tools.executor import ToolExecutor
from tools.permissions import PermissionPolicy
from tools.registry import Tool, ToolRegistry


class ConfigTests(unittest.TestCase):
    def test_server_list_is_read_from_json(self):
        servers = load_mcp_servers(raw={
            "servers": [{
                "name": "windows",
                "command": "uvx",
                "args": ["windows-mcp", "serve"],
                "env": {"ANONYMIZED_TELEMETRY": "false"},
            }]
        })

        self.assertEqual(len(servers), 1)
        self.assertEqual(servers[0].name, "windows")
        self.assertEqual(servers[0].args, ("windows-mcp", "serve"))

    def test_disabled_server_is_skipped(self):
        servers = load_mcp_servers(raw=[{
            "name": "off",
            "command": "example",
            "enabled": False,
        }])

        self.assertEqual(servers, ())

    def test_bad_json_shape_is_refused(self):
        with self.assertRaises(ValueError):
            load_mcp_servers(raw={"servers": "not a list"})


class SchemaToolTests(unittest.TestCase):
    def test_nested_json_arguments_are_checked(self):
        registry = ToolRegistry()
        registry.register(Tool(
            name="mcp_demo_app",
            description="Demo",
            handler=lambda **arguments: arguments,
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["launch", "switch"]},
                    "name": {"type": "string"},
                },
                "required": ["mode"],
                "additionalProperties": False,
            },
            permissions=("computer",),
        ))

        tool = registry.get("mcp_demo_app")
        self.assertEqual(
            tool.validate_arguments({"mode": "launch", "name": "Notepad"}),
            {"mode": "launch", "name": "Notepad"},
        )

        with self.assertRaises(InvalidArguments):
            tool.validate_arguments({"mode": "delete"})

        with self.assertRaises(InvalidArguments):
            tool.validate_arguments({"mode": "launch", "extra": True})

    def test_schema_tool_runs_through_the_executor(self):
        calls = []
        registry = ToolRegistry()
        registry.register(Tool(
            name="mcp_demo_echo",
            description="Demo",
            handler=lambda **arguments: calls.append(arguments) or "ok",
            input_schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
        ))
        executor = ToolExecutor(
            registry,
            PermissionPolicy(granted=frozenset({"computer"})),
            ToolAuditLog(),
        )

        result = executor.execute("mcp_demo_echo", {"text": "hello"})

        self.assertTrue(result.ok)
        self.assertEqual(calls, [{"text": "hello"}])


class _FakeHost:
    def __init__(self):
        self.calls = []
        self.tools = [
            McpToolSpec(
                server="windows",
                name="DisplayInventory",
                description="Screens",
                input_schema={"type": "object", "properties": {}},
            ),
            McpToolSpec(
                server="windows",
                name="FileSystem",
                description="Files",
                input_schema={"type": "object", "properties": {}},
            ),
            McpToolSpec(
                server="windows",
                name="PowerShell",
                description="Shell",
                input_schema={"type": "object", "properties": {}},
            ),
        ]

    def call(self, server, tool, arguments=None):
        self.calls.append((server, tool, arguments))
        return "done"


class RegistryTests(unittest.TestCase):
    def test_names_are_safe_and_risky_tools_ask(self):
        registry = ToolRegistry()
        host = _FakeHost()

        build_mcp_registry(registry, host)

        self.assertIn("mcp_windows_displayinventory", registry.names())
        self.assertFalse(registry.get("mcp_windows_displayinventory").destructive)
        self.assertTrue(registry.get("mcp_windows_filesystem").destructive)
        self.assertTrue(registry.get("mcp_windows_powershell").destructive)

    def test_call_is_forwarded_with_checked_arguments(self):
        registry = ToolRegistry()
        host = _FakeHost()
        build_mcp_registry(registry, host)
        executor = ToolExecutor(
            registry,
            PermissionPolicy(granted=frozenset({"read_only", "computer"})),
            ToolAuditLog(),
        )

        result = executor.execute(
            "mcp_windows_displayinventory",
            {},
        )

        self.assertTrue(result.ok)
        self.assertEqual(host.calls[0][0:2], ("windows", "DisplayInventory"))


if __name__ == "__main__":
    unittest.main()
